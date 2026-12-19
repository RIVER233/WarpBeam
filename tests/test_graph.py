"""Local owner operations for graph/1, with disposable source stores."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from warpbeam import graph
from warpbeam.benchmark import build
from warpbeam.contracts import SourceError
from warpbeam.graph import Link, Span


def accept(home, candidate):
    key = graph.propose(home, candidate)
    graph.review(home, key, "reader", "accepted")
    return key


class Owner(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.store = build(self.home, {"documents": {
            "S": "Study cites Example. Example.\r\nReferences:\r\n[1] HiddenTitle",
            "T": "Target paper."}, "withdraw": []})
        src = self.store.search("Study")["results"][0]["ref"]
        dst = self.store.search("Target")["results"][0]["ref"]
        self.link = Link("origin", "work", "cites", src, dst,
                         (Span("[1] HiddenTitle"),), "editor", bibliography=True)

    def test_bibliography_reverse_and_replay(self):
        before = self.store.search("Study")
        key = accept(self.home, self.link)
        self.assertEqual(self.store.search("Study"), before)
        self.assertFalse(self.store.search("HiddenTitle")["results"])
        self.assertEqual(graph.propose(self.home, self.link), key)
        item = graph.inspect(self.home, key)
        self.assertEqual(item["decision"], "accepted")
        self.assertEqual(item["region"], "bibliography")
        self.assertEqual(item["evidence"][0]["start"], 1)
        self.assertEqual(item["evidence"][0]["text"], "[1] HiddenTitle")
        for ref in (self.link.source, self.link.target):
            self.assertEqual(graph.reverse(self.home, ref), [item])
        with self.assertRaisesRegex(SourceError, "conflict"):
            graph.review(self.home, key, "other", "rejected")
        graph.review(self.home, key, "other", "rejected", expected=1)
        self.assertEqual(graph.inspect(self.home, key)["decision"], "rejected")

    def test_f04_ranges(self):
        for spans, reason in [((), "missing"), ((Span("  "),), "blank"),
                              ((Span("Example"),), "ambiguous"),
                              ((Span("Example", -1),), "missing"),
                              ((Span("example", 12),), "missing")]:
            candidate = replace(self.link, quotes=spans, bibliography=False)
            key = graph.propose(self.home, candidate)
            self.assertEqual(graph.inspect(self.home, key)["gaps"], [reason])
            with self.assertRaisesRegex(SourceError, "unresolved"):
                graph.review(self.home, key, "owner", "accepted")
        good = replace(self.link, quotes=(Span(""), Span("Example", 12)), bibliography=False)
        item = graph.inspect(self.home, accept(self.home, good))
        self.assertEqual([q["text"] for q in item["evidence"]], ["Example"])

    def test_both_ends_required(self):
        for field in ("source", "target"):
            value = getattr(self.link, field)
            for bad in (value.replace(":lab:", ":other:"), value.replace(":1:", ":2:")):
                with self.assertRaises(SourceError):
                    graph.propose(self.home, replace(self.link, **{field: bad}))
        self.assertEqual(graph.reverse(self.home, self.link.source), [])
