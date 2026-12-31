import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from warpbeam import access, audit, lab_demo, mcp, publication, intake_queue, report
from warpbeam.contracts import SourceError
from warpbeam.service import Service
from warpbeam.store import SourceStore


class Audit(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        publication.manage(self.home, "lab")
        for k in ("one", "two", "hidden"):
            lab_demo._publish(self.home, k, "Trial " + k + " 🌊中文")
        self.refs = {h["doc_id"]: h["ref"] for h in SourceStore(self.home).search("Trial")["results"]}
        self.grant = access.grant(self.home, "audit", "lab", documents=["one", "two"])
        self.item = dict(ref=self.refs["one"], start=10, end=13,
                         sha256=hashlib.sha256("🌊中文".encode()).hexdigest())

    def check(self, *rows):
        return audit.check(self.home, self.grant["token"], dict(items=list(rows)))

    def test_spans_no_text_and_no_write(self):
        db = self.home / "sources.sqlite"
        before = db.read_bytes()
        out = self.check(self.item, dict(self.item, end=14), dict(self.item, start=11), self.item)
        self.assertEqual(out["issues"], [{"index": n, "status": "span_mismatch"} for n in (1, 2)])
        self.assertNotIn("Trial", json.dumps(out))
        self.assertNotIn("wb1", json.dumps(out))
        self.assertEqual(self.check(*[self.item]*64)["status"], "current")
        self.assertEqual(before, db.read_bytes())

    def test_scope_is_atomic(self):
        for ref in (self.refs["hidden"], self.refs["two"].replace(":lab:", ":other:")):
            with self.assertRaisesRegex(SourceError, "denied"):
                self.check(self.item, {"ref": ref})
        access.revoke(self.home, self.grant["id"])
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            self.check(self.item)

    def test_discovery_requires_complete_spans_for_both_tools(self):
        fields = ("start", "end", "sha256")
        for tool in (audit, report):
            schema = tool.SCHEMA["inputSchema"]["properties"]["items"]["items"]
            schema, anchor = schema["oneOf"]
            self.assertEqual(anchor["required"], ["anchor"])
            self.assertFalse(anchor["additionalProperties"])
            self.assertEqual(schema["required"], ["ref"])
            self.assertFalse(schema["additionalProperties"])
            for mask in range(8):
                row = {"ref": self.item["ref"]}
                row.update({k: self.item[k] for i, k in enumerate(fields) if mask & (1 << i)})
                with self.subTest(tool=tool.TOOL, keys=tuple(row)):
                    allowed = all(set(rest) <= row.keys()
                                  for k, rest in schema["dependentRequired"].items() if k in row)
                    self.assertEqual(allowed, mask in (0, 7))
                    self.assertEqual(allowed, bool(audit._valid(row)))

    def test_bound_and_types(self):
        for rows in ([], [self.item]*65, [dict(self.item, start=True)], [dict(self.item, end=10)],
                     [dict(ref=self.refs["one"], start=0)], [dict(self.item, quote="extra")]):
            with self.assertRaisesRegex(SourceError, "invalid_arguments"):
                self.check(*rows)

    def test_scoped_snapshot_and_restore(self):
        rows = [self.item, dict(ref=self.refs["two"])]
        old = self.check(*rows)
        lab_demo._publish(self.home, "hidden", "Updated")
        self.assertEqual(self.check(*rows), old)
        item = publication.withdraw(self.home, "lab", "two")
        intake_queue.decide(self.home, item["id"], "approve", item["plan"])
        publication.publish(self.home, item["id"])
        self.assertEqual(self.check(*rows)["issues"], [dict(index=1,status="stale")])
        lab_demo._publish(self.home, "two", "Trial two 🌊中文")
        new = self.check(*rows)
        self.assertEqual(new["issues"], [dict(index=1,status="stale")])
        self.assertNotEqual(old["snapshot_id"], new["snapshot_id"])
        self.assertEqual(old["manifest_sha256"], new["manifest_sha256"])

    def test_opt_in(self):
        for flag in (True, False):
            session = mcp.Session(Service(self.home), self.grant["token"], discovery=flag)
            session.phase = "ready"
            response = session.dispatch(dict(jsonrpc="2.0", id=2, method="tools/call",
                params=dict(name=audit.TOOL, arguments=dict(items=[self.item]))))
            if flag:
                self.assertEqual(response["result"]["structuredContent"]["status"], "current")
            else:
                self.assertIn("error", response)

    def test_demo(self):
        result = lab_demo.falsification()
        self.assertTrue(result["revoked"])
        self.assertEqual([s["outcome"] for s in result["steps"]],
                         ["none", "support", "mixed", "support", "support"])
        self.assertEqual(result["steps"][-1]["review_indexes"], [1])
