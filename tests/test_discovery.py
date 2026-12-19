"""Synthetic H01 sensor example and regression tests."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from warpbeam import access, discovery as d, graph, graph_view
from warpbeam.benchmark import build
from warpbeam.contracts import Event, SourceError
from warpbeam.graph import Link, Span

from test_graph import accept
from test_graph_fixture import anchors
from test_graph_view import revise


KEY = d.Alignment("gain", "S1 gain = output/input (V/V)", "V/V", "20-40 C")
RULE = d.Rule("gain-test", 1, "analyst", KEY, "constant", "drift",
              "Check the constant gain premise under fixed input.", ("compensation",))
TEXT = {
    "A": "The method assumes constant gain at 20-40 C.",
    "B": "Calibration shows gain drift at 20-40 C.",
    "C": "A separate trial found gain drift at 20-40 C.",
    "D": "The device uses automatic compensation at 20-40 C.",
    "N": "The trial did not observe gain drift at 20-40 C.",
    "U": "Calibration shows gain drift at 20-40 C.",
    "T": "Calibration shows gain drift at 50-70 C.",
    "X": "Calibration shows gain drift at 20-40 C.",
    "R": "Calibration shows gain drift at 20-40 C.",
}
DEFS = {"U": "S1 gain = output/input (mV/V)", "X": "S2 gain = output/input (V/V)"}


def setup(home, names="AB"):
    docs = {n: TEXT[n] + " " + DEFS.get(n, KEY.definition) for n in names}
    store = build(home, {"documents": docs, "withdraw": []})
    refs = anchors(store, docs)
    links = {}
    for n, ref in refs.items():
        links[n] = Link("gain", {"A": "constant", "D": "compensation"}.get(n, "drift"),
                        "mentions" if n == "A" else "association", ref, ref, (Span(TEXT[n]),),
                        "curator", condition="50-70 C" if n == "T" else KEY.condition,
                        study="family-" + n, stance={"A": "neutral", "N": "not_observed"}.get(n, "observed"),
                        left_key=Span(DEFS.get(n, KEY.definition)),
                        right_key=Span("mV/V" if n == "U" else KEY.unit))
    return store, links


def add(home, link):
    key = accept(home, link)
    d.index_claim(home, key, review=1, parents=())
    return key


def reader(home, documents=None, rule=RULE):
    grant = access.grant(home, "reader", "lab", documents=documents)
    graph_view.enable(home, grant["id"])
    digest = d.publish(home, "lab", rule)
    d.enable(home, grant["id"], rule.name, digest)
    return grant


def walkthrough(home):
    store, links = setup(home, "ABC")
    token = reader(home)["token"]
    add(home, links["A"])
    partial = d.check(home, token, RULE.name)
    add(home, links["B"])
    pair = d.check(home, token, RULE.name)
    add(home, links["C"])
    event = Event.parse(store.status("lab", "B"))
    store.apply(replace(event, operation="withdraw", revision=2), home)
    old = d.check(home, token, RULE.name, pinned=pair["pair"]["pin"])
    alternative = d.check(home, token, RULE.name)
    return dict(initial=partial, combined=pair, after_withdrawal=old, alternative=alternative)


class Discovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def run_case(self, names="AB", documents=None):
        store, links = setup(self.home, names)
        self.grant = reader(self.home, documents)
        self.token = self.grant["token"]
        self.links = links
        self.store = store
        self.keys = {n: add(self.home, link) for n, link in links.items()}

    def check(self, **opts):
        return d.check(self.home, self.token, RULE.name, **opts)

    def test_gap_and_withdrawn_dependency(self):
        results = walkthrough(self.home)
        self.assertEqual(results["initial"]["gaps"], ["observation"])
        self.assertIn(":A:", results["initial"]["available"]["premise"]["source"])
        original = results["combined"]["pair"]
        self.assertEqual(original["premise"]["evidence"][0]["text"], TEXT["A"])
        self.assertEqual(original["observation"]["unit"]["text"], KEY.unit)
        self.assertEqual(results["after_withdrawal"]["status"], "needs_review")
        self.assertIsNone(results["after_withdrawal"]["pair"])
        self.assertIn(":C:", results["alternative"]["pair"]["observation"]["source"])

    def test_mismatch_and_missing_premise(self):
        self.run_case("AUTX")
        self.assertEqual(self.check()["gaps"], ["observation"])
        self.assertEqual(self.check()["inspected"], 1)
        token = reader(self.home, ["T"])["token"]
        self.assertEqual(d.check(self.home, token, RULE.name)["gaps"], ["premise", "observation"])

    def test_hidden_is_absent_even_under_budget(self):
        self.run_case("ABCDN", ["A", "B"])
        alt = self.home / "smaller"
        _, links = setup(alt)
        for link in links.values():
            add(alt, link)
        token = reader(alt)["token"]
        for n in (1, 4):
            self.assertEqual(self.check(per_slot=n), d.check(alt, token, RULE.name, per_slot=n))
        self.assertEqual(self.check()["status"], "matched")
        self.assertNotIn(TEXT["N"], json.dumps(self.check()))

    def test_exceptions_negation_and_exhaustion(self):
        self.run_case("ABCDN")
        self.assertEqual(self.check()["status"], "blocked")
        self.assertIsNone(self.check()["pair"])
        self.assertEqual(self.check()["exceptions"][0]["value"], "compensation")
        limited = self.check(per_slot=1)
        self.assertEqual((limited["status"], limited["truncated"]), ("exhausted", [["observation", "drift"]]))
        self.assertIsNone(limited["pair"])
        self.token = reader(self.home, ["A", "B", "N"])["token"]
        self.assertEqual(self.check()["status"], "contested")
        self.assertEqual(self.check()["counters"][0]["stance"], "not_observed")
        self.token = reader(self.home, ["A", "N"])["token"]
        self.assertEqual(self.check()["gaps"], ["observation"])
        for n in (True, 0, 17):
            with self.assertRaisesRegex(SourceError, "invalid_budget"):
                self.check(per_slot=n)

    def test_declared_lineage_unknown_and_repeated_family(self):
        _, links = setup(self.home)
        self.token = reader(self.home)["token"]
        first = add(self.home, links["A"])
        with self.assertRaisesRegex(SourceError, "derived_input"):
            d.index_claim(self.home, first, review=1, parents=(first,))
        repeated = replace(links["B"], study=links["A"].study)
        add(self.home, repeated)
        self.assertEqual(self.check()["gaps"], ["independence"])
        for changes in (dict(study=None), dict(condition="unknown"), dict(left_key=None),
                        dict(right_key=None), dict(target=links["A"].target)):
            key = accept(self.home, replace(links["B"], **changes))
            with self.assertRaisesRegex(SourceError, "incomplete_claim"):
                d.index_claim(self.home, key, review=1, parents=())
        self.assertIsNone(self.check()["pair"])

    def test_duplicate_bytes_and_replay(self):
        self.run_case("BR")
        d.index_claim(self.home, self.keys["B"], review=1, parents=())
        self.assertEqual(self.check()["inspected"], 2)
        self.assertEqual(self.check()["gaps"], ["premise"])
        # Even an erroneous curator assigning distinct families to copies cannot pair them.
        add(self.home, replace(self.links["R"], kind="mentions", right="constant", stance="neutral"))
        self.assertEqual(self.check()["gaps"], ["independence"])

    def test_review_revision_and_restored_bytes(self):
        self.run_case()
        pin = self.check()["pair"]["pin"]
        key = self.keys["B"]
        graph.review(self.home, key, "editor", "rejected", expected=1)
        self.assertEqual(self.check(pinned=pin)["status"], "needs_review")
        graph.review(self.home, key, "editor", "accepted", expected=2)
        self.assertIsNone(self.check()["pair"])
        with self.assertRaisesRegex(SourceError, "conflict"):
            d.index_claim(self.home, key, review=1, parents=())
        d.index_claim(self.home, key, review=3, parents=())
        self.assertNotEqual(self.check()["pair"]["pin"], pin)
        self.assertIsNone(self.check(pinned=pin)["pair"])
        revise(self.store, "B", "Replacement content")
        self.assertNotIn("Replacement content", json.dumps(self.check()))
        revise(self.store, "B", TEXT["B"] + " " + KEY.definition, revision=3)
        self.assertIsNone(self.check()["pair"])

    def test_damaged_exception_cannot_clear_a_block(self):
        self.run_case("ABD")
        self.assertEqual(self.check()["status"], "blocked")
        with self.store.connect() as db:
            db.execute("UPDATE heads SET payload=? WHERE doc_id='D'", (b"unexpected",))
        with self.assertRaisesRegex(SourceError, "unresolved"):
            self.check()

    def test_rule_changes_and_grant_revocation(self):
        self.run_case()
        original = self.check()
        unapproved = access.grant(self.home, "reader", "lab")
        graph_view.enable(self.home, unapproved["id"])
        with self.assertRaisesRegex(SourceError, "denied"):
            d.check(self.home, unapproved["token"], RULE.name)
        with self.assertRaisesRegex(SourceError, "conflict"):
            d.publish(self.home, "lab", replace(RULE, premise="other"))
        with self.assertRaisesRegex(SourceError, "invalid_rule"):
            d.publish(self.home, "lab", replace(RULE, revision=True))
        digest = d.publish(self.home, "lab", replace(RULE, revision=2, explanation="Revised rationale"))
        with self.assertRaisesRegex(SourceError, "denied"):
            self.check()
        d.enable(self.home, self.grant["id"], RULE.name, digest)
        self.assertEqual(self.check(pinned=original["pair"]["pin"])["status"], "needs_review")
        self.assertEqual(self.check()["rule"]["revision"], 2)
        access.revoke(self.home, self.grant["id"])
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            self.check()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(walkthrough(Path(tmp)), indent=2))
