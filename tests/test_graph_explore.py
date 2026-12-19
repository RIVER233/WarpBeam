"""Run directly for the fictional discovery, contrast and retirement walkthrough."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from warpbeam import graph, graph_view as view
from warpbeam.benchmark import build
from warpbeam.contracts import SourceError
from warpbeam.graph import Link, Span
from warpbeam.graph_explore import explore

from test_graph import accept
from test_graph_fixture import anchors, corpora, load
from test_graph_view import reader, revise


def scenario(home, *, omit=None, missing=None, pending=None):
    docs = {d: v for d, v in corpora()["synthetic"].items() if d != omit}
    store = build(home, {"documents": docs, "withdraw": []})
    refs = anchors(store, docs)
    links, keys = {}, {}
    for doc, ref in refs.items():
        statement, definition = docs[doc].split("。", 1)
        quotes = (Span(statement + "。"),)
        binding = None if missing == doc else Span(definition)
        if doc == "A":
            link = Link("spectral", "K", "estimates", ref, ref, quotes, "editor", right_key=binding)
        elif doc == "D":
            link = Link("K", "measurement", "mentions", ref, ref, quotes, "editor", left_key=binding)
        else:
            link = Link("K", "life", "association", ref, ref, quotes, "editor",
                        condition="恒幅" if doc == "B" else "变幅", study="study-" + doc,
                        stance="observed" if doc == "B" else "not_observed", left_key=binding)
        links[doc] = link
        keys[doc] = (graph.propose if doc == pending else accept)(home, link)
    return store, refs, links, keys


def demo():
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        store, refs, _, _ = scenario(home)
        token = reader(home)
        first = explore(home, token, "spectral")
        path = first["paths"][0]
        view.register(home, "memo", [step["id"] for step in path["steps"]])
        revise(store, "B", load("synthetic")["revisions"]["B"])
        return {"discovery": first, "recheck": view.impact(home, refs["B"]),
                "remaining": explore(home, token, "spectral", "life")}


class Traversal(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)

    def test_f01_f02_f06_walkthrough(self):
        result = demo()
        gold = load("gold")
        first = result["discovery"]
        self.assertEqual(first["status"], "found")
        self.assertEqual((len(first["paths"]), first["documents"], first["studies"]), (2, 2, 2))
        for actual, expected in zip(first["paths"], gold["paths"]):
            self.assertEqual(actual["nodes"], expected["nodes"])
            self.assertEqual(actual["basis"], "matching_key")
            self.assertEqual(actual["steps"][0]["right_key"]["text"], gold["same_definition"])
            self.assertEqual(actual["steps"][1]["left_key"]["text"], gold["same_definition"])
            for step, wanted in zip(actual["steps"], expected["steps"]):
                self.assertIn(":" + wanted["doc"] + ":1:", step["source"])
                self.assertEqual(step["decision"], "accepted")
                q, = step["evidence"]
                self.assertEqual((q["start"], q["end"], q["text"]),
                                 (wanted["start"], wanted["end"], wanted["quote"]))
        contrast, = first["contrasts"]
        self.assertEqual(contrast["stances"], ["observed", "not_observed"])
        self.assertEqual(contrast["conditions"], ["恒幅", "变幅"])
        self.assertEqual(contrast["comparison"], "different")
        self.assertEqual(result["recheck"]["notes"]["memo"]["status"], "needs_review")
        self.assertEqual(result["remaining"]["paths"], first["paths"][1:])
        self.assertEqual(result["remaining"]["contrasts"], [])

    def test_f03_pending_and_mismatch(self):
        for doc, reason in (("A", "missing_right_key"), ("B", "missing_left_key"),
                            ("C", "pending_review")):
            home = self.home / doc
            scenario(home, missing=doc if doc != "C" else None, pending="C" if doc == "C" else None)
            result = explore(home, reader(home), "spectral", "life")
            self.assertEqual(len(result["paths"]), 0 if doc == "A" else 1)
            self.assertTrue(result["leads"])
            for lead in result["leads"]:
                self.assertEqual(lead["gaps"], [reason])
        home = self.home / "mismatch"
        scenario(home)
        result = explore(home, reader(home), "spectral", "measurement")
        self.assertEqual((result["paths"], result["leads"]), ([], []))

    def test_bare_label_and_wrong_polarity(self):
        _, _, links, keys = scenario(self.home)
        bad = replace(links["C"], stance="observed")
        with self.assertRaisesRegex(SourceError, "stance_conflict"):
            accept(self.home, bad)
        graph.review(self.home, keys["A"], "editor", "rejected", expected=1)
        accept(self.home, replace(links["A"], right_key=Span("K", corpora()["synthetic"]["A"].index("K"))))
        accept(self.home, replace(links["B"], left_key=Span("K", corpora()["synthetic"]["B"].index("K"))))
        result = explore(self.home, reader(self.home), "spectral", "life")
        self.assertEqual(result["paths"], [])
        self.assertIn("bare_label", [gap for lead in result["leads"] for gap in lead["gaps"]])

    def test_f07_hidden_intermediate(self):
        _, refs, links, _ = scenario(self.home)
        other = self.home / "without"
        scenario(other, omit="B")
        token = reader(self.home, ["A", "C", "D"])
        alt = reader(other)
        accept(self.home, replace(links["A"], target=refs["B"]))
        for budget in (1, 2, 3, 100):
            self.assertEqual(explore(self.home, token, "spectral", budget=budget),
                             explore(other, alt, "spectral", budget=budget))

    def test_f08_limits(self):
        _, _, links, _ = scenario(self.home)
        accept(self.home, replace(links["B"], right="spectral"))
        token = reader(self.home)
        run = lambda **opts: explore(self.home, token, "spectral", **opts)
        self.assertEqual(len(run()["paths"]), 2)
        self.assertTrue(run(limit=1)["truncated"])
        self.assertEqual(run(goal="spectral")["status"], "no_path")
        self.assertEqual(run(goal="missing")["status"], "no_path")
        self.assertEqual(run(budget=1)["status"], "exhausted")
        with patch("warpbeam.graph_explore.monotonic", side_effect=[0, 10]):
            self.assertEqual(run()["exhausted"], "time")
        with self.assertRaisesRegex(SourceError, "invalid_budget"):
            run(budget=True)


if __name__ == "__main__":
    print(json.dumps(demo(), indent=2, ensure_ascii=False))
