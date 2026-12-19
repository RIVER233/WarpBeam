import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from warpbeam import access, benchmark
from warpbeam.contracts import SourceError
from warpbeam.service import Service
from warpbeam.store import SourceStore


class Access(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.ref = benchmark.demo(self.home)["ref"]
        self.service = Service(self.home)
        self.store = SourceStore(self.home)
        self.reader = access.grant(self.home, "user", "lab")
        self.manager = access.grant(self.home, "editor", "lab", "manager")
        self.create = dict(doc_id="NOTE", text="First note")

    def call(self, grant, name, status=200, **args):
        body, http, _ = self.service.agent_call(grant.get("token"), name, args)
        self.assertEqual(http, status, body)
        return body

    def test_closed_by_default_and_live_revoke(self):
        for grant in ({}, {"token": "invalid"}):
            self.call(grant, "describe", 401)
        self.call(self.reader, "create", 403, **self.create)
        self.call(self.reader, "search", 403, domain="private", query="note")
        self.call(self.reader, "read", 403, ref=self.ref.replace(":lab:", ":private:"))
        self.call(self.reader, "search", 422, role="manager", query="note")
        self.call(self.manager, "create", 422, path="file", **self.create)
        self.call(self.reader, "resolve", ref=self.ref)
        access.revoke(self.home, self.reader["id"])
        self.call(self.reader, "resolve", 401, ref=self.ref)
        with patch("warpbeam.access.time.time", return_value=self.manager["expires"]):
            self.call(self.manager, "create", 401, **self.create)

    def test_scope_excludes_foreign_scores_and_fingerprint(self):
        def probe():
            results = [self.call(self.reader, "resolve", ref=self.ref)]
            for mode in ("lexical", "h3", "semantic"):
                for query in ("EF-204", "secret"):
                    body = self.call(self.reader, "search", query=query, mode=mode)
                    for hit in body["results"]:
                        self.assertEqual(hit["domain"], "lab")
                        self.assertNotIn("secret", hit["snippet"])
                    results.append((body["snapshot_id"], body["results"]))
            return results
        before = probe()
        private = access.grant(self.home, "other", "private", "manager", ["create"])
        self.call(private, "create", doc_id="X", text="EF-204 secret")
        self.assertEqual(before, probe())
        foreign = self.call(private, "search", query="secret")["results"][0]
        for op in ("read", "resolve"):
            self.call(self.reader, op, 403, ref=foreign["ref"])
        self.call(self.manager, "create", 422, domain="private", **self.create)

    def test_limits_rejection_and_expiry(self):
        for role, direct in (("reader", ["create"]), ("manager", ["withdraw"])):
            with self.assertRaisesRegex(SourceError, "invalid_grant"):
                access.grant(self.home, "agent", "lab", role, direct)
        self.call(self.manager, "create", 422, doc_id="A", text="x"*32769)
        self.call(self.manager, "update", 422, expected_revision=True, **self.create)
        first = self.call(self.manager, "create", 202, **self.create)
        access.decide(self.home, first["id"], False)
        self.assertIsNone(access.inspect(self.home, first["id"])["text"])
        second = self.call(self.manager, "create", 202, **self.create)
        with patch("warpbeam.access.time.time", return_value=self.manager["expires"]):
            with self.assertRaisesRegex(SourceError, "denied"):
                access.decide(self.home, second["id"], True)
        self.assertFalse(self.store.search("note")["results"])

    def test_revoked_while_waiting_for_writer(self):
        writer = access.grant(self.home, "worker", "lab", "manager", ["create"])
        with self.store.connect() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        original = access.authorize
        validations = []

        def interleave(db, token):
            grant = original(db, token)
            validations.append(grant["id"])
            if len(validations) == 1:
                access.revoke(self.home, grant["id"])
            return grant

        with patch.object(access, "authorize", side_effect=interleave):
            self.call(writer, "create", 401, **self.create)
        self.assertEqual(validations, [writer["id"]])
        self.assertFalse(self.store.search("note")["results"])
        self.assertEqual(access.history(self.home), [])

    def test_atomic_review_failure(self):
        request = self.call(self.manager, "create", 202, **self.create)
        with patch("warpbeam.store.write_index", side_effect=SourceError("index_mismatch")):
            with self.assertRaises(SourceError):
                access.decide(self.home, request["id"], True)
        self.assertEqual(access.inspect(self.home, request["id"])["state"], "pending")
        with self.assertRaisesRegex(SourceError, "missing"):
            self.store.status("lab", "NOTE")
        access.decide(self.home, request["id"], True)
        self.assertEqual(self.store.status("lab", "NOTE")["revision"], 1)

    def test_review_replay_and_revocation(self):
        request = self.call(self.manager, "create", 202, **self.create)
        self.assertFalse(self.store.search("note")["results"])
        key = request["id"]
        self.assertEqual(access.inspect(self.home, key)["text"], self.create["text"])
        access.decide(self.home, key, True)
        with self.assertRaises(SourceError):
            access.decide(self.home, key, True)
        self.assertTrue(self.store.search("note")["results"])
        pending = self.call(self.manager, "update", 202, doc_id="NOTE", expected_revision=1,
                            text="Replaced")
        access.revoke(self.home, self.manager["id"])
        with self.assertRaises(SourceError):
            access.decide(self.home, pending["id"], True)
        self.assertTrue(self.store.search("note")["results"])
        self.assertNotIn(self.manager["token"], json.dumps(access.history(self.home)))

    def test_direct_and_conflicting_review(self):
        writer = access.grant(self.home, "direct", "lab", "manager", ["create", "update"])
        self.call(writer, "create", **self.create)
        self.call(writer, "create", 409, **self.create)
        old = self.store.search("note")["results"][0]["ref"]
        delete = self.call(writer, "withdraw", 202, doc_id="NOTE", expected_revision=1)
        self.call(writer, "update", doc_id="NOTE", expected_revision=1, text="Second")
        self.call(writer, "update", 409, doc_id="NOTE", expected_revision=1, text="Lost")
        self.assertEqual(self.store.resolve(old)["status"], "stale")
        with self.assertRaisesRegex(SourceError, "conflict"):
            access.decide(self.home, delete["id"], True)
        self.assertTrue(self.store.search("Second")["results"])
        new = self.call(writer, "withdraw", 202, doc_id="NOTE", expected_revision=2)
        access.decide(self.home, new["id"], True)
        self.assertFalse(self.store.search("Second")["results"])
        self.call(writer, "create", 409, **self.create)
        self.call(writer, "update", 409, doc_id="NOTE", expected_revision=3, text="Restored")
