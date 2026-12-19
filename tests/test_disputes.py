"""H06: disagreement and errata do not rewrite history or grant access."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import access, discovery as d, disputes, graph, graph_view, lab_demo as demo
from warpbeam import intake_queue, publication, segments
from warpbeam.contracts import SourceError
from warpbeam.hypotheses import Journal
from warpbeam.store import SourceStore


class Disputes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.j = demo.seed(self.home, split=True)

    def fresh(self):
        return self.j.window()["fresh"]

    def register(self):
        self.j.append(0, "register", dict(demo.DRAFT, pin=self.fresh()["pair"]["pin"]))

    def reader(self, documents=None):
        g = access.grant(self.home, "reader", "lab", documents=documents)
        graph_view.enable(self.home, g["id"])
        d.enable(self.home, g["id"], self.j.rule, self.fresh()["digest"])
        return g["token"]

    def challenge(self, card, decision="open", reviewer="origin"):
        self.j.challenge(card["concern"]["ticket"], reviewer, decision, "private source concern")

    def test_hold_is_separate_reversible_and_cannot_revive_pin(self):
        self.register()
        self.j.append(1, "review", dict(decision="accepted", reviewer="editor", note="original"))
        old = self.fresh()["cards"][0]
        self.challenge(old)
        held = self.fresh()["cards"][0]
        self.assertEqual(held["decision"], "accepted")
        self.assertEqual(held["concern"]["state"], "open")
        other = Journal(self.home, "lab", self.j.rule, "other")
        self.assertIsNone(other.read()["fresh"]["pair"])
        with self.assertRaisesRegex(SourceError, "stale"):
            self.challenge(old)
        with self.assertRaisesRegex(SourceError, "second_reader_required"):
            self.challenge(held, "cleared", "Origin")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.append(2, "review", dict(decision="accepted", reviewer="x", note="late"))
        self.challenge(held, "cleared", "editor")
        self.assertEqual(self.fresh()["cards"][0]["concern"]["original"]["reviewer"], "origin")
        self.assertEqual(self.fresh()["status"], "matched")
        version, = self.j.read()["versions"]
        self.assertEqual((version["review"], version["dependency"]), ("accepted", "needs_review"))
        self.assertNotEqual(version["plan"]["pin"], self.fresh()["pair"]["pin"])

    def test_flags_follow_graph_review_and_preserve_alternatives(self):
        self.register()
        old = self.fresh()["cards"][1]
        self.challenge(old)
        key = old["item"]["link"]
        graph.review(self.home, key, "another", "accepted", expected=1)
        d.index_claim(self.home, key, review=2, parents=())
        self.assertEqual(self.fresh()["cards"][1]["concern"]["state"], "open")
        demo.add(self.home, "independent", "drift",
                 "S1 增益（输出与输入之比，V/V）在 20–40 °C 升至 1.08。")
        card, = [c for c in self.fresh()["cards"] if c["item"]["study"]=="independent"]
        self.j.assess(card["ticket"], "other", "accepted", "alternative")
        self.assertEqual(self.fresh()["pair"]["observation"]["study"], "independent")
        self.assertIsNone(self.j.read()["versions"][0]["pair"])

    def test_scoped_results_do_not_disclose_owner_note_or_hidden_flag(self):
        token = self.reader(["method"])
        before = d.check(self.home, token, self.j.rule)
        self.challenge(self.fresh()["cards"][1])
        self.assertEqual(d.check(self.home, token, self.j.rule), before)
        visible = d.check(self.home, self.reader(), self.j.rule)
        self.assertNotIn("private source concern", str(visible))
        self.assertEqual(visible["cards"][1]["concern"], dict(state="open", version=1))
        self.assertIsNone(visible["pair"])

    def test_opposite_reports_block_without_voting_or_hidden_disclosure(self):
        rule = replace(demo.SPLIT_RULE, revision=2, opposites=("falls",))
        d.publish(self.home, "lab", rule)
        for c in self.fresh()["cards"]:
            self.j.assess(c["ticket"], "reader", "accepted", "ok")
        self.register()
        token = self.reader(["method", "calibration"])
        baseline = d.check(self.home, token, self.j.rule)
        demo.add(self.home, "contrary", "falls", "20–40 °C 下 S1 增益降低。", family="calibration")
        self.assertEqual(d.check(self.home, token, self.j.rule), baseline)
        self.assertEqual(self.fresh()["status"], "contested")
        pair, = self.fresh()["contrasts"]
        self.assertEqual((pair["kind"], pair["relation"]), ("opposite", "same_study"))
        self.assertEqual(self.j.read()["versions"][0]["dependency"], "contested")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.append(1, "register", dict(demo.DRAFT, pin=baseline["pair"]["pin"]))
        with self.assertRaisesRegex(SourceError, "invalid_rule"):
            d.publish(self.home, "lab", replace(rule, revision=3, opposites=("drift",)))

    def test_absence_is_not_a_contrary_observation(self):
        p = self.j.suggest("calibration", "observation")["proposal"]
        entry = segments.link(p, study="calibration", proposer="fixture")
        key = graph.propose(self.home, replace(entry, stance="not_observed"))
        graph.review(self.home, key, "fixture", "accepted")
        d.index_claim(self.home, key, review=1, parents=())
        pair, = self.fresh()["contrasts"]
        self.assertEqual((pair["kind"], pair["relation"]), ("not_observed", "same_source"))
        self.assertFalse(self.fresh()["opposites"])

    def test_later_inconclusive_does_not_hide_mixed_tests(self):
        self.register()
        for n, result in enumerate(("support","refute","inconclusive"),1):
            demo.sample(self.j, n)
            item, = self.j.read()["versions"][0]["candidates"]
            self.j.append(n, "test", dict(candidate=item["candidate"], reviewer="user", result=result, note="raw"))
        self.assertEqual(self.j.window()["versions"][0]["outcome"], "mixed")
        entry = publication.withdraw(self.home, "lab", "run-2")
        intake_queue.decide(self.home, entry["id"], "approve", entry["plan"])
        publication.publish(self.home, entry["id"])
        v, = self.j.window()["versions"]
        self.assertEqual(v["outcome"], "support")
        self.assertEqual(len(v["tests"]), 3)


    def test_explicit_revision_requires_exact_sentence_and_direction(self):
        token = self.reader()
        for n, (phrase, expected) in enumerate([
                ("was revised down from", "possible_revision"),
                ("was not revised down from", "internal_mismatch"),
                ("was revised up from", "internal_mismatch"),
                ("moved from", "internal_mismatch"),
                ("was flat. Demand was revised down from", "internal_mismatch")]):
            doc = "report-" + str(n)
            lab = f"April grid yield {phrase} 3.9 percent to 3.1 percent."
            demo._publish(self.home, doc, lab)
            hit, = [r for r in SourceStore(self.home).search("grid",domain="lab")["results"]
                    if r["doc_id"] == doc]
            a = disputes.Reading(hit["ref"], graph.Span("3.9"), "grid yield", "percent", "April",
                                 doc, "monthly", "initial")
            b = replace(a, value=graph.Span("3.1"))
            self.assertEqual(disputes.compare(self.home, token, b, a)["kind"], expected)

    def test_comparison_checks_numbers_context_scope_and_lineage(self):
        def reading(key, value):
            demo._publish(self.home, key, "Grid yield in April was "+value+" percent. Estimate 2.")
            hit, = [r for r in SourceStore(self.home).search("Grid",domain="lab")["results"] if r["doc_id"]==key]
            return disputes.Reading(hit["ref"], graph.Span(value), "Grid yield", "percent", "April",
                                    key, "monthly", "initial")
        first, second = reading("north", "10.4"), reading("south", "11.4")
        token = self.reader()
        compare = lambda r: disputes.compare(self.home, token, first, r)
        self.assertEqual(compare(second)["kind"], "possible_conflict")
        self.assertTrue(compare(second)["multiple_numbers"])
        self.assertEqual(compare(replace(second, basis="annual"))["kind"], "different_scope")
        self.assertEqual(compare(replace(second, study="north", edition="final"))["kind"], "possible_revision")
        self.assertEqual(compare(replace(first, value=graph.Span("2")))["kind"], "internal_mismatch")
        self.assertEqual(compare(first)["kind"], "same_numeral")
        for bad in ("1.4", "4", "13"):
            with self.assertRaisesRegex(SourceError, "invalid_reading"):
                compare(replace(second, value=graph.Span(bad)))
        with self.assertRaisesRegex(SourceError, "unresolved"):
            disputes.compare(self.home, self.reader(["north"]), first, second)
