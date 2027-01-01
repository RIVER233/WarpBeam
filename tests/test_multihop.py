"""Mixed retrieval, restart provenance and graph visibility."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import ConflictError, UnauthorizedError, WarpBeam, WarpBeamError, passage_index
from warpbeam import graph_view, multihop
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

    def test_adaptive_restarts_without_inventing_a_seed_edge(self):
        args = dict(query="indigo purple", ref=self.seed, width=1, hops=3)
        fixed = self.r.retrieve(**args, restart=False)
        found = self.r.retrieve(**args, restart="adaptive")
        self.assertEqual(found["matches"], fixed["matches"])
        self.assertNotIn("centers", fixed)
        self.assertTrue(found["centers"])
        self.assertLessEqual(found["expanded"], 4)
        for i, center in enumerate(found["centers"], 1):
            self.assertEqual(center["depth"], i)
            self.assertEqual(center["origin"], "query")
            self.assertNotEqual(center["root"], self.seed)
            self.assertEqual(self.r.resolve(center["ref"])["status"], "ok")
        self.assertTrue(all(r["origin"] == "query" for r in found["leads"]))

    def test_adaptive_requires_two_inputs_and_obeys_scope(self):
        for args in (dict(ref=self.b), dict(query="purple"),
                     dict(query="purple", ref=self.b, hops=0), dict(query="zzzz", ref=self.b)):
            adaptive = self.r.retrieve(**args, restart="adaptive")
            self.assertEqual(adaptive.pop("centers"), [])
            self.assertEqual(adaptive, self.r.retrieve(**args))
        with self.wb.reader(self.wb.grant("hidden", "papers", documents=["a", "b"])["token"]) as r:
            only = r.retrieve("indigo purple", ref=self.seed, restart="adaptive")
            self.assertEqual(only["leads"], [])
            self.assertEqual(only["centers"], [])
            with self.assertRaises(UnauthorizedError):
                r.retrieve("indigo", ref=self.seed, restart="adaptive", expand=("graph",))
        for value in (1, "yes", None, []):
            with self.assertRaises(WarpBeamError):
                self.r.retrieve("purple", restart=value)

    def test_adaptive_center_can_switch_without_splicing_paths(self):
        def edge(doc, direction="outgoing"):
            return dict(kind="signal", direction=direction, to_doc=doc)

        # A top-ranked query root has no votes until a neighbour aligns.
        query = multihop.Route("query", self.b, (edge("c"),))
        seed = multihop.Route("seed", self.seed, (edge("d"),))
        ranks = {"b": 1, "c": 2, "d": 3}
        self.assertIs(multihop._focus([query, seed], ranks, 4)[0], query)
        self.assertIs(multihop._focus([query, seed], {"b": 1, "d": 2}, 4)[0], seed)
        # The two routes meet at C. Keep the existing directed chain even
        # when its bridge has no text rank and the query route scores higher.
        witness = multihop.Route("seed", self.seed, (edge("d"), edge("c")))
        ordered = multihop._focus([query, witness], {"b": 1, "c": 2}, 4)
        self.assertEqual(ordered, [witness, query])
        self.assertEqual(witness.documents(), ["a", "d", "c"])
        reverse = multihop.Route("seed", self.seed, (edge("d"), edge("c", "incoming")))
        self.assertIs(multihop._focus([query, reverse], {"b": 1, "c": 2}, 4)[0], query)

    def test_center_and_deepest_endpoint_are_separate(self):
        c = self.r.search("Purple pigment")["results"][0]["ref"]
        leader = multihop.Route("seed", self.seed, (dict(to_doc="b", to_ref=self.b),
                                                  dict(to_doc="c", to_ref=c)))
        match = self.r.search("doi:10.1212/c")["results"][0]["ref"]
        self.assertNotEqual(match, self.b)
        self.assertEqual(match.split(":")[2], "b")
        center = multihop._center(leader, leader, {"b": 1, "c": 5}, [dict(ref=match)], 2)
        self.assertEqual((center["ref"], center["match_rank"]), (self.b, 1))
        self.assertEqual(center["frontier_ref"], c)
        self.assertEqual(center["match_ref"], match)
        self.assertIsNone(multihop._center(leader, leader, {"a": 1}, [], 2)["ref"])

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
        adaptive = self.r.retrieve("purple", ref=self.b, provider=model, limit=2, restart="adaptive")
        self.assertEqual(adaptive["matches"], result["matches"])
        self.assertTrue(adaptive["centers"])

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
