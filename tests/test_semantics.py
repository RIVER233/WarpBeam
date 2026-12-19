"""H04: label permutations, currency, scope and a distinct measurement target."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import access, discovery as d, graph, graph_view, lab_demo as demo, publication, intake_queue
from warpbeam.contracts import SourceError
from warpbeam.hypotheses import Journal


BASE = "S1 增益（输出与输入之比，V/V）在 20–40 °C 升至 1.09。"


class MeaningTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.j = demo.seed(self.home, reviewed=False)

    def fresh(self):
        return self.j.window()["fresh"]

    def assess(self, card, decision="accepted"):
        self.j.assess(card["ticket"], "reader", decision, "private audit reason")

    def approve(self):
        for card in self.fresh()["cards"]:
            self.assess(card)
        return dict(demo.DRAFT, pin=self.fresh()["pair"]["pin"])

    def test_same_labels_different_meaning(self):
        for doc, source, gap in [
            ("device", BASE.replace("S1", "S10"), "subject"),
            ("reciprocal", BASE.replace("输出与输入", "输入与输出"), "operation"),
            ("scale", BASE.replace("V/V", "mV/V"), "unit"),
            ("metric", BASE.replace("增益", "效率"), "quantity"),
            ("range", BASE.replace("20–40", "120–40"), "condition"),
            ("split", BASE.replace("在", "。在"), "condition"),
            ("tag", "The model optimizes accuracy. 20–40 °C", "subject"),
            ("stance", BASE.replace("升至", "降至"), "cue"),
        ]:
            with self.subTest(doc=doc):
                demo.add(self.home, doc, "drift", source)
                card, = [c for c in self.fresh()["cards"] if c["item"]["study"] == doc]
                self.assertEqual(card["decision"], "insufficient")
                self.assertIn(gap, card["gaps"])
                self.assertNotIn("ticket", card)
                graph.review(self.home, card["item"]["link"], "editor", "rejected", expected=1)

    def test_multiple_matches_and_human_disambiguation(self):
        # All literal anchors present but the reported change applies to another device.
        demo.add(self.home, "control", "drift", BASE.replace("升至", "作为参照，S2 升至"))
        negative, = [c for c in self.fresh()["cards"] if c["item"]["study"] == "control"]
        self.assertEqual(negative["decision"], "pending")
        self.assess(negative, "rejected")
        for card in self.fresh()["cards"]:
            if card["decision"] == "pending":
                self.assess(card)
        self.assertEqual(self.fresh()["pair"]["observation"]["study"], "calibration")
        demo.add(self.home, "other", "drift", BASE)
        alt, = [c for c in self.fresh()["cards"] if c["item"]["study"] == "other"]
        self.assess(alt)
        self.assertEqual(sum(c["decision"] == "accepted" for c in self.fresh()["cards"]), 3)

    def test_human_gate_ticket_and_reversal(self):
        fresh = self.fresh()
        self.assertEqual((fresh["status"], fresh["pair"]), ("needs_review", None))
        card = fresh["cards"][0]
        for reviewer, note in [("Fixture", "ok"), ("reader", " ")]:
            with self.assertRaises(SourceError):
                self.j.assess(card["ticket"], reviewer, "accepted", note)
        plan = self.approve()
        self.j.append(0, "register", plan)
        self.assertEqual(Journal(self.home, "lab", demo.RULE.name, "another").read()["fresh"]["pair"]["pin"],
                         plan["pin"])
        with self.assertRaisesRegex(SourceError, "stale"):
            self.assess(card, "rejected")
        self.assess(self.fresh()["cards"][0], "rejected")
        self.assertIsNone(self.fresh()["pair"])
        self.assess(self.fresh()["cards"][0])
        self.assertNotEqual(plan["pin"], self.fresh()["pair"]["pin"])
        self.assertEqual(self.j.read()["versions"][0]["dependency"], "needs_review")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.append(1, "register", plan)

    def test_scoped_cards_and_no_private_notes(self):
        self.approve()
        grant = access.grant(self.home, "reader", "lab", documents=["method"])
        graph_view.enable(self.home, grant["id"])
        d.enable(self.home, grant["id"], demo.RULE.name, self.fresh()["digest"])
        scoped = d.check(self.home, grant["token"], demo.RULE.name, per_slot=1)
        self.assertEqual(len(scoped["cards"]), 1)
        self.assertEqual(scoped["status"], "missing")
        self.assertNotIn("private audit", json.dumps(scoped))
        self.assertNotIn("calibration", json.dumps(scoped))
        self.assertNotIn("note", scoped["cards"][0])
        self.assertIn("private audit", self.fresh()["cards"][0]["note"])

    def test_withdrawn_or_reindexed_claim_cannot_reuse_decision(self):
        self.approve()
        a, b = self.fresh()["cards"]
        link = a["item"]["link"]
        graph.review(self.home, link, "user", "accepted", expected=1)
        d.index_claim(self.home, link, review=2, parents=())
        self.assertEqual(self.fresh()["cards"][0]["decision"], "pending")
        entry = publication.withdraw(self.home, "lab", "calibration")
        intake_queue.decide(self.home, entry["id"], "approve", entry["plan"])
        publication.publish(self.home, entry["id"])
        for card in (a, b):
            with self.assertRaisesRegex(SourceError, "stale"):
                self.assess(card, "rejected")
        self.assertNotIn("标定报告", str(self.fresh()))

    def test_legacy_rule_and_revision(self):
        self.approve()
        d.publish(self.home, "lab", replace(demo.RULE, revision=2))
        self.assertTrue(all(c["decision"] == "pending" for c in self.fresh()["cards"]))
        d.publish(self.home, "lab", replace(demo.RULE, revision=3, meaning=None))
        self.assertTrue(self.fresh()["requires_meaning"])
        grant = access.grant(self.home, "reader", "lab")
        graph_view.enable(self.home, grant["id"])
        d.enable(self.home, grant["id"], demo.RULE.name, self.fresh()["digest"])
        strict = d.check(self.home, grant["token"], demo.RULE.name, require_meaning=True)
        self.assertEqual((strict["schema"], strict["status"], strict["pair"]),
                         ("discovery/2", "needs_review", None))
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.append(0, "register", dict(demo.DRAFT, pin="unverified"))

    def test_fail_closed_on_counter_and_budget(self):
        plan = self.approve()
        self.j.append(0, "register", plan)
        demo.add(self.home, "exception", "compensation", "20–40 °C。")
        self.assertEqual(self.fresh()["status"], "blocked")
        for n in range(4):
            demo.add(self.home, "extra-"+str(n), "drift", str(n) + " 20–40 °C。")
        self.assertEqual(self.fresh()["status"], "exhausted")
        self.assertIsNone(self.fresh()["pair"])

    def test_invalid_profile(self):
        for meaning in ("bad", replace(demo.MEANING, operation=" "),
                        replace(demo.MEANING, quantity="S1"),
                        replace(demo.MEANING, measurement=replace(demo.MEASUREMENT, unit_phrase="1"))):
            with self.assertRaisesRegex(SourceError, "invalid_meaning"):
                d.publish(self.home, "lab", replace(demo.RULE, revision=2, meaning=meaning))

    def test_measurement_uses_exact_slot_and_independent_raw_spans(self):
        plan = self.approve()
        self.j.append(0, "register", plan)
        demo.add(self.home, "unrelated", "other", BASE)
        demo.add(self.home, "tampered", "reading", "20–40 °C 的 S1 读数比（初值与末值之比，单位 1）采用均值。",
                 measurement=True)
        with patch.object(graph, "_inspect", wraps=graph._inspect) as spy:
            self.assertFalse(self.j.window()["versions"][0]["candidates"])
            self.assertEqual(spy.call_count, 3)
        demo.sample(self.j, 1)
        candidate, = self.j.window()["versions"][0]["candidates"]
        self.assertEqual(len(candidate["anchors"]), 6)
        self.assertEqual(candidate["study"], "run-1")
        with self.assertRaisesRegex(SourceError, "ineligible"):
            self.j.append(1, "test", dict(reviewer="reader", result="support", note="checked",
                                         candidate="forged"))
