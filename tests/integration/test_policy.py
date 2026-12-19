import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from warpbeam import access, benchmark
from warpbeam.contracts import SourceError
from warpbeam.service import Service
from warpbeam.store import SourceStore


class PolicyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.ref = benchmark.demo(self.home)["ref"]

    def request(self, grant, name, **args):
        return Service(self.home).agent_call(grant["token"], name, args)

    def test_scoped_reads_and_writes(self):
        with self.assertRaises(SourceError):
            access.grant(self.home, "empty", "lab", documents=[])
        grant = access.grant(self.home, "worker", "lab", "manager", ["create", "update"],
                             documents=["EF-204", "NEW"])
        def probe():
            return [self.request(grant, "search", query="EF-204", mode=mode)[0]
                    for mode in ("lexical", "semantic", "h3")]
        before = probe()
        for body in before:
            self.assertEqual([hit["doc_id"] for hit in body["results"]], ["EF-204"])
        other = access.grant(self.home, "writer", "lab", "manager", ["create"])
        self.request(other, "create", doc_id="PRIVATE", text="EF-204 confidential")
        self.assertEqual(probe(), before)
        hidden = SourceStore(self.home).search("confidential")["results"][0]["ref"]
        for name in ("read", "resolve"):
            for ref in (hidden, hidden.replace("PRIVATE", "UNKNOWN")):
                self.assertEqual(self.request(grant, name, ref=ref)[1], 403)
            result = self.request(grant, name, ref=self.ref)[0]
            self.assertEqual(result["snapshot_id"], before[0]["snapshot_id"])
        for action, args in (("create", {"text":"x"}), ("update", {"text":"y","expected_revision":1}),
                             ("withdraw", {"expected_revision":1})):
            self.assertEqual(self.request(grant, action, doc_id="PRIVATE", **args)[1], 403)
        self.assertEqual(self.request(grant, "create", doc_id="NEW", text="allowed")[1], 200)

    def test_competing_proposals(self):
        agents = [access.grant(self.home, name, "lab", "manager") for name in ("one", "two")]
        gate = Barrier(2, timeout=8)
        def propose(i):
            gate.wait()
            return self.request(agents[i], "update", doc_id="EF-204", expected_revision=1,
                                text=f"private-proposal-{i}")[0]["id"]
        def decide(key):
            gate.wait()
            try:
                return access.decide(self.home, key, True)["status"]
            except SourceError as exc:
                return str(exc)
        with ThreadPoolExecutor(2) as pool:
            keys = list(pool.map(propose, range(2)))
            self.assertEqual(keys, list(pool.map(propose, range(2))))
            self.assertEqual(len(access.pending(self.home)), 2)
            states = list(pool.map(decide, keys))
        self.assertCountEqual(states, ["approved", "conflict"])
        self.assertEqual(access.pending(self.home), [])
        for key, state in zip(keys, states):
            item = access.inspect(self.home, key)
            self.assertEqual(item["state"], state)
            self.assertIsNone(item["text"])
        self.assertEqual(SourceStore(self.home).status("lab", "EF-204")["revision"], 2)
        events = access.audit(self.home)
        self.assertCountEqual([e["event"] for e in events],
                              ["grant", "grant", "pending", "pending", "approved", "conflict"])
        for value in ("private-proposal", "EF-204", agents[0]["token"]):
            self.assertNotIn(value, json.dumps(events))

    def test_retention_and_missing_scope(self):
        grant = access.grant(self.home, "reader", "lab", documents=["EF-204"])
        with access.owner(self.home) as db:
            db.execute("DELETE FROM grant_documents WHERE grant_id=?", (grant["id"],))
            db.executemany("INSERT INTO grants VALUES(?,?,?,?,?,?,?,?)",
                           ((str(i), "x", "lab", "reader", "[]", 0, 0, str(i))
                            for i in range(1005)))
        self.assertEqual(self.request(grant, "search", query="EF-204")[1], 403)
        events = access.audit(self.home)
        self.assertEqual(len(events), 1000)
        self.assertEqual(events[0]["grant_id"], "1004")
        self.assertEqual(events[-1]["grant_id"], "5")

    def test_conflicts_are_scoped_and_expiry_clears_text(self):
        keys = []
        for domain in ("lab", "other"):
            grant = access.grant(self.home, "writer", domain, "manager")
            keys.append(self.request(grant, "create", doc_id="A", text="alpha")[0]["id"])
        access.decide(self.home, keys[0], True)
        self.assertEqual([item["id"] for item in access.pending(self.home)], keys[1:])
        with patch("warpbeam.access.time.time", return_value=grant["expires"]):
            self.assertFalse(access.pending(self.home))
        item = access.inspect(self.home, keys[1])
        self.assertEqual(item["state"], "expired")
        self.assertIsNone(item["text"])

    def test_audit_rollback(self):
        grant = access.grant(self.home, "worker", "lab", "manager")
        key = self.request(grant, "withdraw", doc_id="EF-204", expected_revision=1)[0]["id"]
        before = access.audit(self.home)
        with patch("warpbeam.store.clear_index", side_effect=SourceError("failed")):
            with self.assertRaises(SourceError):
                access.decide(self.home, key, True)
        self.assertEqual(access.audit(self.home), before)
        access.revoke(self.home, grant["id"])
        self.assertEqual(access.pending(self.home), [])
        self.assertIn("revoke", [e["event"] for e in access.audit(self.home)])
