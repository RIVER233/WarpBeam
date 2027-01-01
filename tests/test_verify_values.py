"""An occurrence check is scoped to the caller's exact citations."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import WarpBeam, StaleEvidenceError, UnauthorizedError, ValidationError, mcp
from warpbeam.service import Service


class VerifyValues(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = WarpBeam(Path(tmp.name) / "lib")
        self.w.ingest_text("kb", "old", 1, "旧表 apples 18箱，交接周五。")
        self.w.ingest_text("kb", "new", 1, "新表 apples 23箱，交接周一。")
        self.token = self.w.grant("audit", "kb")["token"]
        self.r = self.w.reader(self.token)
        self.addCleanup(self.r.close)
        page = self.r.search("apples")
        self.snapshot = page["snapshot_id"]
        refs = {x["doc_id"]: x["ref"] for x in page["results"]}
        self.old, self.new = refs["old"], refs["new"]

    def test_check_each_value_with_its_own_source(self):
        result = self.r.verify_values([self.old, self.new], [
            {"value": "18", "documents": ["new"]}, {"value": "23", "documents": ["new"]},
            {"value": "周五"}, {"value": "18", "documents": ["other"]},
            {"value": "23", "documents": ["old", "new"]}], snapshot_id=self.snapshot)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["snapshot_id"], self.snapshot)
        self.assertEqual(result["issues"], [])
        a, b, c, d, e = result["results"]
        self.assertEqual(a, {"status": "unmatched"})
        self.assertEqual(b, dict(status="found", index=1, start=10, end=12))
        self.assertEqual(c["index"], 0)
        self.assertEqual(d, {"status": "source_missing"})
        self.assertEqual(e, b)
        self.assertNotIn("apples", str(result))

    def test_only_within_hashed_span_and_anchor(self):
        span = self.r.resolve_evidence([dict(ref=self.old, quote="18箱")])["results"][0]["citation"]
        anchor = self.r.locate_evidence(self.new, quote="交接周一")["anchor"]
        row = self.r.verify_values([span, dict(anchor=anchor)], [
            {"value": "apples"}, {"value": "18"}, {"value": "周一"}, {"value": "23"}])
        self.assertEqual([r["status"] for r in row["results"]], ["unmatched", "found", "found", "unmatched"])
        self.assertEqual([r.get("start") for r in row["results"]], [None, 0, 2, None])
        bad = dict(anchor=anchor | {"quote_sha256": "0"*64})
        row = self.r.verify_values([bad, span | {"sha256": "0"*64}], [{"value": "18"}])
        self.assertEqual(row["results"], [{"status": "unavailable"}])
        self.assertEqual([x["status"] for x in row["issues"]], ["unresolved", "span_mismatch"])

    def test_revision_and_pin(self):
        self.w.ingest_text("kb", "old", 2, "18 unchanged")
        checks = [{"value": "18", "documents": ["old"]}, {"value": "23"}]
        with self.assertRaises(StaleEvidenceError):
            self.r.verify_values([self.old], checks, snapshot_id=self.snapshot)
        row = self.r.verify_values([self.old, self.new], checks)
        self.assertEqual(row["issues"], [{"index": 0, "status": "stale"}])
        self.assertEqual(row["status"], "needs_review")
        self.assertEqual(row["results"][0]["status"], "unavailable")
        self.assertEqual(row["results"][1]["status"], "found")

    def test_whole_manifest_authorization(self):
        token = self.w.grant("limited", "kb", documents=["new"])["token"]
        with self.w.reader(token) as limited:
            with self.assertRaises(UnauthorizedError):
                limited.verify_values([self.new, self.old], [{"value": "23", "documents": ["new"]}])
            def probe(doc):
                return limited.verify_values([self.new], [{"value": "23", "documents": [doc]}])
            self.assertEqual(probe("missing"), probe("old"))

    def test_literal_boundaries(self):
        self.w.ingest_text("kb", "edge", 1, "edge 1-20 0.45 -9 −81 1100 key_name €7.50 1,234 A+B 12人")
        ref = self.r.search("edge")["results"][0]["ref"]
        yes = ["20", "0.45", "-9", "−81", "1100", "key_name", "7.50", "1,234", "A+B", "12"]
        no = ["-20", "2", "45", "9", "81", "100", "name", "7", "234", "a+b", ".*"]
        row = self.r.verify_values([ref], [{"value": x} for x in yes + no])
        self.assertEqual([x["status"] for x in row["results"]], ["found"]*len(yes)+["unmatched"]*len(no))

    def test_arguments(self):
        for checks in ([], {}, "23", [True], [{}], [{"value": " "}], [{"value": 23}],
                       [{"value": "x"*257}], [{"value": "a"}]*65, [{"value": "a", "extra": False}],
                       *([{"value": "23", "documents": d}] for d in ([], "new", ["x/y"], ["a", "a"], [1]))):
            with self.assertRaises(ValidationError):
                self.r.verify_values([self.new], checks)
        with self.assertRaises(ValidationError):
            self.r.verify_values([], [{"value": "23"}])

    def test_mcp_reader_only(self):
        with Service(self.w.home) as service:
            for enabled in (False, True):
                session = mcp.Session(service, self.token, reader_profile=True, continuous=enabled)
                session.phase = "ready"
                def rpc(method, **params):
                    return session.dispatch(dict(id=1, jsonrpc="2.0", method=method, params=params))
                tools = rpc("tools/list")["result"]["tools"]
                self.assertEqual("verify_values" in [t["name"] for t in tools], enabled)
                checks = [{"value": "周一"}]
                args = dict(items=[{"ref": self.new}], checks=checks)
                reply = rpc("tools/call", name="verify_values", arguments=args)
                if enabled:
                    body = reply["result"]["structuredContent"]
                    self.assertEqual(body, self.r.verify_values([self.new], checks))
                    self.assertEqual(body["status"], "found")
                else:
                    self.assertIn("error", reply)

    def test_matched_value_does_not_clear_stale_citations(self):
        a = self.r.locate_evidence(self.old, quote="18箱")["anchor"]
        self.w.withdraw("kb", "old", 2)
        row = self.r.verify_values([dict(anchor=a), self.new], [{"value": "23"}])
        self.assertEqual(row["results"][0]["status"], "found")
        self.assertEqual(row["status"], "needs_review")
        self.assertEqual(row["issues"][0]["index"], 0)

    def test_compared_sources_with_swapped_numbers(self):
        checks = [{"value": "23", "documents": ["old"]}, {"value": "18", "documents": ["new"]}]
        row = self.r.verify_values([self.old, self.new], checks)
        self.assertEqual([r["status"] for r in row["results"]], ["unmatched", "unmatched"])
        unbound = [{"value": r["value"]} for r in checks]
        self.assertEqual(self.r.verify_values([self.old, self.new], unbound)["status"], "found")
