import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from warpbeam import access, mcp, report, report_demo as demo
from warpbeam.contracts import SourceError
from warpbeam.lab_demo import _publish
from warpbeam.service import Service


class Report(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.grant = demo.setup(self.home)
        self.data = dict(items=demo.anchors(self.home), claims=demo.CLAIMS)

    def check(self, **updates):
        return report.check(self.home, self.grant["token"], dict(self.data, **updates))

    def test_manifest_binding_and_order(self):
        current = self.check()
        self.assertEqual(current["review"], [])
        self.assertNotEqual(current["report_sha256"],
                            self.check(claims=list(reversed(demo.CLAIMS)))["report_sha256"])
        demo.withdraw(self.home, "north")
        demo.withdraw(self.home, "south")
        bad = self.check()
        self.assertEqual(bad["report_sha256"], current["report_sha256"])
        self.assertEqual(bad["review"], [dict(id="north", indexes=[0]), dict(id="south", indexes=[1]),
                                         dict(id="both", indexes=[0, 1])])
        self.assertNotIn("Canopy", str(bad))
        self.assertNotIn("wb1:", str(bad))

    def test_exact_span_and_invisible_change(self):
        before = self.check()
        _publish(self.home, "hidden", "Other text")
        self.assertEqual(before, self.check())
        self.data["items"][0]["sha256"] = "0"*64
        self.assertEqual(self.check()["issues"], [dict(index=0, status="span_mismatch")])
        self.assertEqual([r["id"] for r in self.check()["review"]], ["north", "both"])

    def test_invalid_claims(self):
        row = dict(id="a", requires=[0, 1, 2])
        for claims in [[], None, [row, row], [dict(row, extra=True)], [dict(row, id="a\n")],
                       [dict(row, id=1)], [dict(row, requires=[1])], [dict(row, requires=[0, 1, 2, 2])],
                       [dict(row, requires=[False, 1, 2])], [dict(row, requires=[0, 1, 2, 3])],
                       [dict(row, requires=[0, 1, 2, -1])], [dict(row, id=f"C{i}") for i in range(65)]]:
            with self.assertRaisesRegex(SourceError, "invalid_arguments"):
                self.check(claims=claims)

    def test_explanation_is_a_view(self):
        selector = {"claim": "north", "index": 0}
        result = self.check(explain=selector)
        self.assertEqual(result.pop("explanation"), dict(path=["north"], index=0, status="current"))
        self.assertEqual(result, self.check())
        for bad in [None, {}, [], dict(selector, index=True), dict(selector, extra=1),
                    dict(selector, index=1), dict(selector, claim="missing")]:
            with self.assertRaisesRegex(SourceError, "invalid_arguments"):
                self.check(explain=bad)

    def test_denied(self):
        demo.withdraw(self.home, "south")
        token = access.grant(self.home, "other", "lab", documents=["north", "south"])["token"]
        with self.assertRaisesRegex(SourceError, "denied"):
            report.check(self.home, token, self.data)

    def test_mcp(self):
        for flag in (False, True):
            sess = mcp.Session(Service(self.home), self.grant["token"], discovery=flag)
            sess.phase = "ready"
            reply = sess.dispatch(dict(jsonrpc="2.0", id=1, method="tools/call",
                                       params=dict(name="audit_report", arguments=self.data)))
            if flag:
                self.assertEqual(reply["result"]["structuredContent"], self.check())
            else:
                self.assertIn("error", reply)

    def test_cli(self):
        def cli(code):
            p = subprocess.run([sys.executable, "-B", "-m", "warpbeam.cli", "--home", self.home, "audit-report"],
                               env=dict(os.environ, WARPBEAM_TOKEN=self.grant["token"]),
                               input=json.dumps(self.data).encode(), capture_output=True, timeout=10)
            self.assertEqual(p.returncode, code, p.stderr)
            return json.loads(p.stdout)
        self.assertEqual(cli(0), self.check())
        demo.withdraw(self.home, "south")
        self.assertEqual(cli(5), self.check())
        access.revoke(self.home, self.grant["id"])
        self.assertEqual(cli(2), {"error": "unauthorized"})

    def test_replay(self):
        result = demo.run()
        self.assertEqual([s["review"] for s in result["steps"]], [[], ["south", "both"], ["south", "both"], []])
        self.assertTrue(result["revoked"])
