"""Mixed retrieval, restart provenance and graph visibility."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import ConflictError, UnauthorizedError, WarpBeam, WarpBeamError, passage_index
from warpbeam import graph_view
from warpbeam.graph import Link, Span
from test_graph import accept
from test_graph_explore import scenario
from test_graph_view import reader


class MultiHop(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.wb = WarpBeam(temp.name)
        for key, text in {
            "a": "Wrongseed unrelated",
            "b": "Indigo pigment doi:10.1212/b\n\ndoi:10.1212/c",
            "c": "Purple pigment doi:10.1212/c",
            "d": "Purple violet",
        }.items():
            self.wb.ingest_text("papers", key, 1, text)
        self.wb.sync_candidates("papers")
        self.r = self.wb.reader(self.wb.grant("mixed", "papers")["token"])
        self.addCleanup(self.r.close)
        self.seed = self.r.search("Wrongseed")["results"][0]["ref"]
        self.b = self.r.search("Indigo")["results"][0]["ref"]

    def test_restart_is_independent(self):
        args = dict(query="indigo purple", ref=self.seed, expand=("signal",))
        fixed = self.r.retrieve(**args, restart=False)
        mixed = self.r.retrieve(**args)
        self.assertEqual(fixed["matches"], mixed["matches"])
        self.assertFalse(fixed["leads"])
        self.assertTrue(mixed["leads"])
        for lead in mixed["leads"]:
            self.assertEqual(lead["origin"], "query")
            self.assertNotEqual(lead["root"], self.seed)
            self.assertEqual(len(lead["steps"]), 1)
        self.assertFalse(self.r.retrieve(ref=self.seed)["leads"])

    def test_content_after_signal(self):
        answer = self.r.retrieve(ref=self.b, hops=2, limit=20)
        routes = [r for r in answer["leads"] if [s["kind"] for s in r["steps"]] == ["signal", "content"]]
        self.assertTrue(any(r["steps"][-1]["to_doc"] == "d" for r in routes))
        self.assertEqual(self.r.retrieve("indigo", hops=0)["expanded"], 0)
        self.assertTrue(self.r.retrieve("indigo")["leads"])

    def test_scope_and_graph_access(self):
        with self.assertRaises(UnauthorizedError):
            self.r.retrieve("purple", expand=("graph",))
        with self.wb.reader(self.wb.grant("subset", "papers", documents=["a", "b"])["token"]) as r:
            self.assertFalse(r.retrieve(ref=self.b, expand=("signal",))["leads"])
            self.assertFalse(r.retrieve("purple")["matches"])
        for args in (dict(hops=True), dict(width=0), dict(limit=21), dict(expand=["bad"])):
            with self.assertRaises(WarpBeamError):
                self.r.retrieve("indigo", **args)

    def test_concurrent_write(self):
        search = passage_index.search

        def write(*args, **kwargs):
            result = search(*args, **kwargs)
            self.wb.grant("different", "papers")
            return result

        with patch.object(passage_index, "search", write), self.assertRaises(ConflictError):
            self.r.retrieve("purple", hops=0)

    def test_graph_signal_content(self):
        accept(self.wb.home, Link("seed", "indigo", "mentions", self.seed, self.b,
                                  (Span("Wrongseed"),), "editor"))
        grant = self.wb.grant("graph", "papers")
        graph_view.enable(self.wb.home, grant["id"])
        with self.wb.reader(grant["token"]) as r:
            result = r.retrieve(ref=self.seed, hops=3, expand=("graph", "signal", "content"), limit=20)
        self.assertIn(["graph", "signal", "content"],
                      [[s["kind"] for s in p["steps"]] for p in result["leads"]])

    def test_two_origins_and_vectors(self):
        class Encoder:
            model = "mixed-test"
            dimension = 2

            def encode(self, texts, *, role):
                return [[1, 0] if "indigo" in s.lower() else [0, 1] for s in texts]

        model = Encoder()
        self.wb.sync_passage_vectors("papers", model)
        result = self.r.retrieve("purple", ref=self.b, provider=model, limit=2)
        self.assertEqual(result["mode"], "linear")
        self.assertEqual([p["origin"] for p in result["leads"]], ["seed", "query"])

    def test_graph_identity_and_review(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            _, refs, _, _ = scenario(home, pending="B")
            with WarpBeam(home).reader(reader(home)) as r:
                result = r.retrieve(ref=refs["A"], expand=("graph",))
                paths = [p["steps"] for p in result["leads"] if len(p["steps"]) == 2]
                self.assertTrue(paths)
                self.assertNotIn("B", {p[1]["from_doc"] for p in paths})
                self.assertTrue(all(p[0]["right"] == p[1]["left"] for p in paths))
