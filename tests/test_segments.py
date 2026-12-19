"""Cross-sentence and cross-passage evidence never changes the study count."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import access, discovery as d, graph, graph_view, intake_queue, lab_demo as demo
from warpbeam import publication, retrieval, segments
from warpbeam.contracts import SourceError
from warpbeam.contracts.evidence import Reference
from warpbeam.store import SourceStore

DEFINITION = demo.ALIGN.definition + "。"
RESULT = "标定报告显示 S1 增益在 20–40 °C 从 1.00 升至 1.05 V/V。"


class Segments(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.j = demo.seed(self.home, split=True, reviewed=False)

    def proposal(self, doc="calibration"):
        return self.j.suggest(doc, "observation")["proposal"]

    def approve(self):
        for c in self.j.window()["fresh"]["cards"]:
            self.j.assess(c["ticket"], "reader", "accepted", "Synthetic audit")
        pair = self.j.window()["fresh"]["pair"]
        self.j.append(0, "register", dict(demo.DRAFT, pin=pair["pin"]))
        return pair

    def test_cross_paragraph_review_and_measurement(self):
        p = self.proposal()
        self.assertNotEqual(p["source"], p["definition_source"])
        self.assertEqual((len(p["definition_anchors"]), len(p["anchors"])), (4, 5))
        self.assertEqual(self.j.read()["fresh"]["status"], "needs_review")
        pair = self.approve()
        self.assertEqual(pair["observation"]["definition_source"], p["definition_source"])
        demo.sample(self.j, 1)
        v, = self.j.window()["versions"]
        self.assertEqual(v["plan"]["observation"]["definition_source"], p["definition_source"])
        c, = v["candidates"]
        self.assertNotEqual(c["source"], c["definition_source"])
        self.j.append(1, "test", dict(candidate=c["candidate"], result="support", reviewer="reader", note="ok"))
        test, = self.j.window()["versions"][0]["tests"]
        self.assertEqual(test["live"]["definition_source"], c["definition_source"])

    def test_single_passage_disjoint_sentences_and_reverse_order(self):
        for doc, body in (("first", DEFINITION + " " + RESULT),
                          ("last", RESULT + "\n\n" + DEFINITION)):
            demo._publish(self.home, doc, body)
            proposal = self.proposal(doc)
            self.assertEqual(proposal["source"] == proposal["definition_source"], doc == "first")
            draft = segments.link(proposal, study=doc, proposer="curator")
            key = graph.propose(self.home, draft)
            self.assertEqual(graph.propose(self.home, draft), key)
            self.assertEqual(graph.inspect(self.home, key)["decision"], "pending")

    def test_ambiguity_missing_negative_and_exhaustion(self):
        for n, (doc, status) in enumerate([
            (DEFINITION, "missing"), (RESULT, "missing"),
            (DEFINITION + RESULT.replace("S1", "S10"), "missing"),
            (DEFINITION + RESULT.replace("V/V", "mV/V"), "insufficient"),
            (DEFINITION + RESULT.replace("20–40", "120–40"), "insufficient"),
            (DEFINITION + RESULT.replace("升至", "未观察到升至"), "insufficient"),
            (DEFINITION.replace("输出与输入", "输入与输出") + RESULT, "missing"),
            (DEFINITION + DEFINITION + RESULT, "ambiguous"),
            (DEFINITION + RESULT + RESULT, "ambiguous"),
            (DEFINITION + RESULT + "S1 增益另按其他定义计算。", "ambiguous"),
            ((DEFINITION + "\n\n") * 17 + RESULT, "exhausted"),
        ]):
            key = "case-" + str(n)
            demo._publish(self.home, key, doc)
            with self.subTest(key=key):
                suggestion = self.j.suggest(key, "observation")
                self.assertEqual(suggestion["status"], status)
                self.assertIsNone(suggestion["proposal"])

    def test_cross_document_or_revision_rejected_before_write(self):
        draft = segments.link(self.proposal(), study="test", proposer="curator")
        ref = Reference.parse(draft.target)
        for change in (dict(doc_id="method"), dict(revision=2), dict(sha256="1"*64)):
            with self.assertRaisesRegex(SourceError, "invalid_segments"):
                graph.propose(self.home, replace(draft, target=str(replace(ref, **change))))

    def test_scoped_suggestions_and_revocation(self):
        grant = access.grant(self.home, "reader", "lab", documents=["method"])
        graph_view.enable(self.home, grant["id"])
        d.enable(self.home, grant["id"], self.j.rule, self.j.read()["fresh"]["digest"])
        def read(doc):
            return d.suggest(self.home, grant["token"], self.j.rule, doc, "observation")
        self.assertEqual(read("calibration"), read("absent"))
        access.revoke(self.home, grant["id"])
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            read("calibration")

    def test_same_study_cannot_supply_independence(self):
        item = self.j.read()["fresh"]["cards"][1]["item"]
        graph.review(self.home, item["link"], "editor", "rejected", expected=1)
        key = graph.propose(self.home, segments.link(self.proposal(), study="method", proposer="fixture"))
        graph.review(self.home, key, "fixture", "accepted")
        d.index_claim(self.home, key, review=1, parents=())
        for c in self.j.read()["fresh"]["cards"]:
            self.j.assess(c["ticket"], "reader", "accepted", "Synthetic audit")
        self.assertEqual(self.j.read()["fresh"]["gaps"], ["independence"])

    def test_scoped_success_and_stale_semantic_ticket(self):
        grant = access.grant(self.home, "reader", "lab", documents=["calibration"])
        graph_view.enable(self.home, grant["id"])
        d.enable(self.home, grant["id"], self.j.rule, self.j.read()["fresh"]["digest"])
        proposal = d.suggest(self.home, grant["token"], self.j.rule, "calibration", "observation")
        self.assertEqual(proposal["proposal"], self.proposal())
        card, = d.check(self.home, grant["token"], self.j.rule)["cards"]
        graph.review(self.home, card["item"]["link"], "editor", "rejected", expected=1)
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.assess(card["ticket"], "reader", "accepted", "old")
        self.assertFalse(d.check(self.home, grant["token"], self.j.rule)["cards"])

    def test_both_refs_are_pinned_and_reverse_indexed(self):
        item = self.approve()["observation"]
        graph_view.register(self.home, "note", [item["link"]])
        refs = [item["definition_source"], item["source"]]
        for ref in refs:
            self.assertEqual(graph.reverse(self.home, ref)[0]["id"], item["link"])
            self.assertEqual(graph_view.impact(self.home, ref)["notes"]["note"]["status"], "current")
        entry = publication.withdraw(self.home, "lab", "calibration")
        intake_queue.decide(self.home, entry["id"], "approve", entry["plan"])
        publication.publish(self.home, entry["id"])
        self.assertEqual(self.j.window()["versions"][0]["dependency"], "needs_review")
        for ref in refs:
            self.assertEqual(graph_view.impact(self.home, ref)["notes"]["note"]["status"], "needs_review")
        self.assertNotIn("标定报告", str(self.j.window()))

    def test_stale_row_hints_fall_back_and_corrupt_definition_fails_closed(self):
        item = self.approve()["observation"]
        store = SourceStore(self.home)
        with store.connect() as db:
            db.execute("UPDATE graph_positions SET last_row=first_row")
        with patch.object(retrieval, "snapshot", side_effect=AssertionError("domain scan")):
            self.assertEqual(self.j.window()["versions"][0]["dependency"], "matched")
        with store.connect() as db:
            ref = Reference.parse(item["definition_source"])
            db.execute("UPDATE passages SET body='untrusted' WHERE chunk_id=?", (ref.chunk_id,))
        with self.assertRaisesRegex(SourceError, "unresolved"):
            self.j.window()

    def test_no_implicit_bridge_or_reuse_after_rule_revision(self):
        self.approve()
        for bridge in ("S1", "gain", "S2 增益", ""):
            with self.assertRaisesRegex(SourceError, "invalid_bridge"):
                d.publish(self.home, "lab", replace(demo.RULE, revision=2, bridge=bridge))
        d.publish(self.home, "lab", replace(demo.RULE, revision=2))
        page = self.j.window()
        self.assertEqual(page["versions"][0]["dependency"], "rule_changed")
        self.assertEqual(page["fresh"]["cards"][1]["gaps"], ["bridge"])
        with self.assertRaisesRegex(SourceError, "bridge_required"):
            self.proposal()
