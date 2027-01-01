"""General discovery must respect source scope, versions and exact search."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import WarpBeam
from warpbeam import evidence_search


class DiscoverySearch(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.w = WarpBeam(Path(home.name) / "lib")
        self.r = self.w.reader(self.w.grant("research", "kb")["token"])
        self.addCleanup(self.r.close)

    def put(self, doc, text, rev=1):
        self.w.ingest_text("kb", doc, rev, text)

    def test_split_and_cross_document_followup(self):
        self.put("start.md", "苗圃自动浇灌系统保养通知\n南区滴灌维护请参阅单据 PX-902。")
        self.put("log.txt", "派工一览\nPX-902 由周师傅受理，星期三上门。")
        self.put("noise", "PX-209 本周已结单。")
        result = self.r.search("南区滴灌维护由谁负责", mode="auto", limit=2)
        hits = result["results"]
        self.assertEqual([x["doc_id"] for x in hits], ["start.md", "log.txt"])
        self.assertEqual(hits[1]["related_by"], "px-902")
        self.assertEqual(hits[1]["focus_start"], len("派工一览\n"))
        self.assertIn("expanded_terms", result["warnings"])
        for x in hits:
            self.assertEqual(self.r.resolve(x["ref"])["text"], x["snippet"])
        self.assertFalse(self.r.search("南区滴灌维护由谁负责")["results"])

    def test_file_filter_and_grant_precede_expansion(self):
        self.put("menu", "夜班交通安排，登记号 MX-815")
        self.put("notes", "MX-815 负责单位甲。")
        self.w.ingest_text("other", "shadow", 1, "MX-815 负责单位乙。")
        token = self.w.grant("limited", "kb", documents=["menu"])["token"]
        with self.w.reader(token) as limited:
            rows = limited.search("夜班交通安排", mode="auto")["results"]
            self.assertEqual([v["doc_id"] for v in rows], ["menu"])
        for q, mode in (("path:menu 夜班交通安排", "auto"), ("夜班交通安排", "literal")):
            rows = self.r.search(q, mode=mode)["results"]
            self.assertEqual([v["doc_id"] for v in rows], ["menu"])
        self.assertEqual({v["doc_id"] for v in self.r.search("夜班交通安排", mode="auto")["results"]},
                         {"menu", "notes"})
        self.w.withdraw("kb", "notes", 2)
        self.assertEqual(len(self.r.search("夜班交通安排", mode="auto")["results"]), 1)

    def test_diverse_sources_before_repeated_passages(self):
        self.put("one", "\n\n".join(f"本期阅读空间通告 第{i}版 " + "甲" * 280 for i in range(6)))
        self.put("two", "阅读空间通告下期将更改预约时段。")
        hits = self.r.search("阅读空间通告", mode="auto", limit=2)["results"]
        self.assertEqual(len({x["doc_id"] for x in hits}), 2)

    def test_budget_and_no_recursive_expansion(self):
        self.put("first", "青鸟展览安排 见 DM-245")
        self.put("second", "DM-245 下一站 DM-208")
        self.put("third", "DM-208 不应自动追到这里")
        rows = self.r.search("青鸟展览安排", mode="auto")["results"]
        self.assertEqual([r["doc_id"] for r in rows], ["first", "second"])
        self.assertLessEqual(len(evidence_search.facets("一二三四五六七八九十" * 24)), 32)
        self.assertFalse(self.r.search('NO_SUCH_CONSTANT 青鸟展览安排', mode="auto")["results"])

    def test_ascii_quoted_label(self):
        self.put("alpha", 'Seed exchange dates follow the "Copper Plan" schedule.')
        self.put("beta", "The Copper Plan is approved for April.")
        result = self.r.search("Seed exchange", mode="auto")
        self.assertEqual([r["doc_id"] for r in result["results"]], ["alpha", "beta"])
        self.assertEqual(result["results"][1]["related_by"], "copper plan")
