"""Separate document and path budgets on scoped, unreviewed citation graphs."""
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import ConflictError, StaleEvidenceError, UnauthorizedError, WarpBeam, WarpBeamError
from warpbeam import passage_index


class CandidatePaths(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wb = WarpBeam(tmp.name)
        # A and B cite one another. Both B and D lead to C, also reachable directly.
        for doc, body in {
            "a": "Seedpaper doi:10.1212/a\n\ndoi:10.1212/b doi:10.1212/c doi:10.1212/d",
            "b": "Bridge doi:10.1212/b\n\nIndigo pigment.\n\ndoi:10.1212/a doi:10.1212/c",
            "c": "Endpoint doi:10.1212/c\n\nPurple pigments and indigo.",
            "d": "Other doi:10.1212/d\n\ndoi:10.1212/c",
            "e": "Indigo indigo purple purple",
        }.items():
            self.wb.ingest_text("papers", doc, 1, body)
        self.wb.sync_candidates("papers")
        self.grant = self.wb.grant("read", "papers")
        self.reader = self.wb.reader(self.grant["token"])
        self.ref = self.reader.search("Seedpaper")["results"][0]["ref"]
        self.q = "purple indigo"

    def trace(self, **kwargs):
        return self.reader.trace_candidates(self.ref, self.q, **kwargs)

    def test_independent_budgets_and_alternate_routes(self):
        for ranking in ("text", "linked"):
            full = self.trace(ranking=ranking)
            self.assertEqual(self.trace(limit=0, ranking=ranking)["paths"], full["paths"])
            self.assertEqual(self.trace(path_limit=0, ranking=ranking)["documents"], full["documents"])
            self.assertEqual(self.trace(path_limit=1, ranking=ranking)["documents"], full["documents"])
            self.assertEqual(self.trace(limit=1, ranking=ranking)["paths"], full["paths"])
            self.assertTrue(self.trace(path_limit=1, ranking=ranking)["bounds"]["more_paths"])
            self.assertEqual(self.trace(limit=0, ranking=ranking)["documents"], [])
            self.assertEqual(self.trace(path_limit=0, ranking=ranking)["paths"], [])
        self.assertEqual(self.trace()["paths"], full["paths"])
        self.assertEqual({tuple(s["to_doc"] for s in p["steps"]) for p in full["paths"]},
                         {("b", "c"), ("d", "c")})
        docs = {h["doc_id"]: h for h in full["documents"]}
        self.assertNotIn("d", docs)
        self.assertIn("Purple", self.reader.resolve(docs["c"]["ref"])["text"])
        old = self.reader.investigate(self.ref, query=self.q, limit=5, hops=0)
        self.assertEqual([h["ref"] for h in old["results"]], [h["ref"] for h in self.trace()["documents"]])
        for path in full["paths"]:
            first, last = path["steps"]
            self.assertEqual(path["status"], "needs_review")
            self.assertEqual(first["to_doc"], last["from_doc"])
            self.assertNotEqual(first["to_ref"], last["from_ref"])
            self.assertNotEqual(last["to_ref"], docs["c"]["ref"])
            self.assertEqual([first["direction"], last["direction"]], ["outgoing", "outgoing"])

    def test_reciprocal_direction_precedes_deduplication(self):
        def step(direction):
            paths = self.trace(depth=1, direction=direction)["paths"]
            return next(p["steps"][0] for p in paths if p["steps"][0]["to_doc"] == "b")
        self.assertEqual(step("incoming")["bridge"].lower(), "doi:10.1212/a")
        self.assertEqual(step("outgoing")["bridge"].lower(), "doi:10.1212/b")
        self.assertEqual(self.trace(depth=1, direction="incoming")["paths"][0]["steps"][0]["from_ref"], self.ref)
        self.assertEqual(self.reader.trace_candidates(self.ref, "molybdenum")["paths"], [])

    def test_hidden_bridges_and_live_refs(self):
        grant = self.wb.grant("narrow", "papers", documents=["a", "c"])
        narrow = self.wb.reader(grant["token"])
        result = narrow.trace_candidates(self.ref, self.q, ranking="linked")
        self.assertEqual(result["paths"], [])
        self.assertEqual([h["doc_id"] for h in result["documents"]], ["c"])
        self.wb.ingest_text("papers", "b", 2, "Changed private bridge")
        self.wb.sync_candidates("papers")
        self.assertEqual(result, narrow.trace_candidates(self.ref, self.q, ranking="linked"))
        self.wb.withdraw("papers", "d", 2)
        self.assertEqual(self.trace()["paths"], [])
        self.wb.ingest_text("papers", "a", 2, "Changed seed")
        with self.assertRaises(StaleEvidenceError):
            self.trace()

    def test_path_witness_integrity(self):
        original = passage_index._provenance_neighbors

        def corrupt(*args, **opts):
            result = original(*args, **opts)
            if "b" in result:
                result["b"]["from_ref"] = self.ref  # visible but does not cite B
            return result

        with patch.object(passage_index, "_provenance_neighbors", corrupt):
            with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
                self.trace()

    def test_budget_counts_distinct_refs_and_never_changes_the_rankings(self):
        original = self.trace(ranking="linked")
        self.assertNotIn("review", original)
        self.assertNotIn("seed_signal", original)
        for budget in (*range(14), 50):
            result = self.trace(ranking="linked", read_budget=budget)
            plan = result["review"]
            self.assertEqual(result["documents"], original["documents"])
            self.assertEqual(result["paths"], original["paths"])
            self.assertLessEqual(len(plan["refs"]), budget)
            selected = set(plan["refs"])
            self.assertEqual(len(selected), len(plan["refs"]))
            expected = [i for i, h in enumerate(result["documents"]) if h["ref"] in selected]
            self.assertEqual(plan["documents"], expected)
            covered = {result["documents"][i]["ref"] for i in expected}
            for i, path in enumerate(result["paths"]):
                ends = {step[k] for step in path["steps"] for k in ("from_ref", "to_ref")}
                self.assertEqual(i in plan["paths"], ends <= selected)
                if i in plan["paths"]:
                    covered.update(ends)
            self.assertEqual(selected, covered)
        self.assertEqual(self.trace(limit=0, read_budget=3)["review"]["refs"], [])
        self.assertEqual(self.trace(limit=0, read_budget=4)["review"]["paths"], [0])
        self.assertEqual(self.trace(path_limit=0, read_budget=1)["review"]["documents"], [0])
        self.assertEqual(self.trace(path_limit=0, read_budget=1)["seed_signal"], "not_checked")

    def test_weak_seed_falls_back_without_suppressing_text(self):
        # Both chain endpoints are below the unrelated top hits.
        for i in range(6):
            self.wb.ingest_text("papers", f"extra{i}", 1, "purple indigo purple indigo")
        self.wb.sync_candidates("papers")
        self.assertTrue(self.trace(ranking="linked")["paths"])
        result = self.trace(ranking="adaptive", read_budget=7)
        self.assertEqual(result["seed_signal"], "weak")
        self.assertEqual(result["paths"], [])
        self.assertEqual(result["documents"], self.trace()["documents"])
        self.assertEqual(result["review"]["documents"], list(range(5)))
        self.assertEqual(self.trace(ranking="adaptive", path_limit=0)["documents"], result["documents"])
        # Adding hidden documents cannot affect either the cutoff or the ranks.
        narrow = self.wb.reader(self.wb.grant("small", "papers", documents=list("abcde"))["token"])
        hidden = narrow.trace_candidates(self.ref, self.q, ranking="adaptive", read_budget=7)
        self.wb.ingest_text("papers", "secret", 1, "purple indigo")
        self.assertEqual(narrow.trace_candidates(self.ref, self.q, ranking="adaptive", read_budget=7), hidden)

    def test_seed_signal_and_no_path(self):
        from warpbeam.candidate_paths import _seed_signal
        paths = [[dict(to_doc="b"), dict(to_doc="c")]]
        self.assertEqual(_seed_signal(paths, {"b": 5, "c": 20}, 100), "aligned")
        self.assertEqual(_seed_signal(paths, {"b": 5, "c": 21}, 100), "weak")
        self.assertEqual(_seed_signal(paths, {"c": 1}, 5000), "aligned")
        self.assertEqual(_seed_signal(paths, {"c": 2}, 5000), "weak")
        self.assertEqual(_seed_signal([paths[0][:1]], {"b": 11}, 100), "weak")
        none = self.reader.trace_candidates(self.ref, "molybdenum", ranking="adaptive", read_budget=9)
        self.assertEqual(none["seed_signal"], "no_path")
        self.assertEqual(none["review"]["refs"], [])

    def test_input_limits(self):
        for opts in (dict(path_limit=True), dict(limit=11), dict(limit=0, path_limit=0),
                     dict(path_limit=-1), dict(depth=0), dict(direction=[]), dict(ranking="maybe"),
                     dict(read_budget=-1), dict(read_budget=51), dict(read_budget=True), dict(read_budget=1.5)):
            with self.assertRaisesRegex(WarpBeamError, "invalid_arguments"):
                self.trace(**opts)
        for q in ("", "t " * 257, None):
            with self.assertRaisesRegex(WarpBeamError, "invalid_arguments"):
                self.reader.trace_candidates(self.ref, q)

    def test_encoding_rechecks_snapshot_and_access(self):
        class Encoder:
            model = "test"
            dimension = 2

            def encode(self, texts, *, role):
                if role == "query":
                    self.callback()
                return [[1, 0]] * len(texts)
        enc = Encoder()
        self.wb.sync_passage_vectors("papers", enc)
        enc.callback = lambda: self.wb.withdraw("papers", "b", 2)
        with self.assertRaises(ConflictError):
            self.reader.trace_candidates(self.ref, self.q, enc)
        self.wb.sync_passage_vectors("papers", enc)
        enc.callback = lambda: self.wb.revoke(self.grant["id"])
        with self.assertRaises(UnauthorizedError):
            self.reader.trace_candidates(self.ref, self.q, enc)
