"""Coverage is limited to the authorized, returned page and never implies truth."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import WarpBeam, WarpBeamError, evidence_search, service


class EvidenceGaps(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.w = WarpBeam(Path(temp.name) / "lib")
        self.r = self.w.reader(self.w.grant("research", "kb")["token"])
        self.addCleanup(self.r.close)
        for doc in ["a.md", "b.md", "z.md"]:
            self.w.ingest_text("kb", doc, 1, "orchard apples winter")
        self.groups = [["a.md", "b.md"], ["z.md"]]

    def test_prefer_distinct_requested_sources_and_recompute_after_skipping(self):
        def page():
            return self.r.search("orchard", mode="auto", source_groups=self.groups, limit=2, incremental=True)
        p = page()
        self.assertEqual([x["doc_id"] for x in p["results"]], ["a.md", "z.md"])
        self.assertNotIn("coverage", p)
        p = page()
        self.assertEqual([x["doc_id"] for x in p["results"]], ["b.md"])
        self.assertEqual(p["coverage"], {"missing_groups": [2]})
        p = page()
        self.assertEqual(p["diagnostic"]["reason"], "no_new_evidence")
        self.assertEqual(p["coverage"]["missing_groups"], [1, 2])

    def test_no_grant_or_existence_leak(self):
        token = self.w.grant("limited", "kb", documents=["a.md"])["token"]
        with self.w.reader(token) as reader:
            def read(doc):
                return reader.search("orchard", mode="auto", source_groups=[["a.md"], [doc]])
            self.assertEqual(read("z.md"), read("missing.md"))
            self.assertEqual(read("z.md")["coverage"]["missing_groups"], [2])
            self.assertEqual(self.r.search("path:a.md orchard", mode="auto",
                                           source_groups=self.groups)["coverage"]["missing_groups"], [2])

    def test_page_limit_and_no_effect_on_history(self):
        p = self.r.search("orchard", mode="auto", limit=1, source_groups=self.groups)
        self.assertEqual(p["coverage"]["missing_groups"], [2])
        self.assertEqual(p["results"], self.r.search("orchard", mode="auto", limit=1, incremental=True)["results"])
        p = self.r.search("absent", mode="auto", source_groups=self.groups)
        self.assertEqual(p["coverage"]["missing_groups"], [1, 2])
        self.assertIn("diagnostic", p)

    def test_validate_groups_and_schema(self):
        for groups in ([], [[]], ["a"], [[1]], [["a"], ["a"]], [["x"]]*5, [["a/b"]], [[str(i) for i in range(257)]]):
            with self.assertRaises(WarpBeamError):
                self.r.search("orchard", mode="auto", source_groups=groups)
        with self.assertRaises(WarpBeamError):
            self.r.search("orchard", source_groups=self.groups)
        for enabled in (True, False):
            schema = service.tools(["search"], code_search=enabled)[0]["inputSchema"]
            self.assertEqual("source_groups" in schema["properties"], enabled)

    def test_literal_gap(self):
        p = self.r.search("orchard apples winter price", mode="auto", incremental=True)
        self.assertEqual(p["coverage"]["unseen_terms"], ["price"])
        self.assertNotIn("coverage", self.r.search("orchard", mode="literal", incremental=True))

    def test_conditional_expansion_and_generic_edition(self):
        for doc in ("edition-314.md", "edition-289.md"):
            self.w.ingest_text("kb", doc, 1, "果园收购价格每斤五元")
        rows = self.r.search("314版 果园收购价格", mode="auto")["results"]
        self.assertEqual(rows[0]["doc_id"], "edition-314.md")
        calls = []
        for count in (1, 2):
            r = dict(results=[dict(ref=str(i), snippet="果园收购", doc_id=str(i)) for i in range(count)])
            evidence_search.expand(r, "果园收购", 4, lambda expr, n: calls.append(n) or [])
        self.assertEqual(calls, [])
        self.assertFalse(evidence_search._hints("sample 43.87", ["sample"]))

    def test_secondary_source_cannot_suppress_an_unresolved_reference(self):
        self.w.ingest_text("kb", "dispatch", 1, "快件寄送地点见领取单 TX-381。")
        self.w.ingest_text("kb", "other", 1, "快件寄送统计表，归档专用。")
        self.w.ingest_text("kb", "ticket", 1, "TX-381 北门自提柜")
        rows = self.r.search("快件寄送地点 领取单 地址", mode="auto", limit=3)["results"]
        self.assertEqual(rows[1]["doc_id"], "ticket")
        self.assertEqual(rows[1]["related_by"], "tx-381")
