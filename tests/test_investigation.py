"""Investigation policies on small, non-RFC graphs and real scoped stores."""
from tempfile import TemporaryDirectory
import unittest

from warpbeam import ConflictError, StaleEvidenceError, UnauthorizedError, WarpBeam, WarpBeamError
from warpbeam import passage_index


class Ranking(unittest.TestCase):
    def test_shared_budget_and_dedup(self):
        for n in range(1, 11):
            direct = list("abcdefghij")
            hits = list("abhijklmnop")
            extra = list("pqrstuvwxyz")
            one = passage_index._explore_order(n, 1, direct, [], hits)
            two = passage_index._balanced_order(n, direct, extra, hits, False)
            self.assertEqual(list(two)[:n], one)
            self.assertEqual(list(passage_index._balanced_order(n, direct, extra, hits, True))[:n], hits[:n])
        sparse = passage_index._balanced_order(5, ["b"], ["c", "d", "e"], ["b", "j", "k"], False)
        self.assertEqual(list(sparse)[:5], ["b", "c", "d", "j", "k"])
        self.assertEqual(sparse["c"], "expansion")
        self.assertEqual(sparse["e"], "backfill")

    def test_alternate_paths_do_not_vote_and_best_bridge_is_retained(self):
        def route(i, via):
            return i, [dict(to_doc=via), {}]
        paths = dict(a=[route(0, "x")], b=[route(1, "x"), route(1, "y")],
                     c=[route(0, "y")], d=[route(2, "x")])
        ordered = passage_index._pool_paths(paths, ["d", "y"])
        self.assertEqual(list(ordered), ["a", "c", "b", "d"])
        self.assertEqual(ordered["b"][0]["to_doc"], "y")


class Investigation(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wb = WarpBeam(tmp.name)
        self.wb.ingest_text("lab", "paper", 1, "Seedpaper doi:10.1212/seed uses doi:10.1212/notes.")
        self.wb.ingest_text("lab", "notes", 1, "Notes doi:10.1212/notes cite doi:10.1212/method.")
        self.wb.ingest_text("lab", "method", 1, "Method doi:10.1212/method.\n\nOnly zirconium meets the criterion.")
        self.wb.ingest_text("lab", "other", 1, "Observations on frost.")
        self.wb.sync_candidates("lab")
        self.grant = self.wb.grant("test", "lab")
        self.r = self.wb.reader(self.grant["token"])
        self.ref = self.r.search("Seedpaper")["results"][0]["ref"]

    def test_question_match_and_citation_are_different(self):
        opts = dict(hops=2, ranking="balanced", query="zirconium", limit=1)
        answer = self.r.investigate(self.ref, **opts)
        row, = answer["results"]
        self.assertEqual(answer["displaced"], ["notes"])
        self.assertEqual((row["doc_id"], row["selection"], row["match_rank"]), ("method", "retrieval", 1))
        self.assertEqual([s["direction"] for s in row["path"]], ["outgoing", "outgoing"])
        self.assertEqual(row["ref"], row["path"][-1]["to_ref"])
        self.assertNotIn("zirconium", row["text"])
        self.assertIn("zirconium", self.r.resolve(row["match_ref"])["text"])
        reverse = self.r.investigate(row["ref"], ranking="balanced")
        self.assertEqual(reverse["results"][0]["path"][0]["direction"], "incoming")
        zero = self.r.investigate(self.ref, query="zirconium", hops=0)
        self.assertEqual(row["match_ref"], zero["results"][0]["ref"])
        self.assertEqual(self.r.investigate(self.ref, **dict(opts, query="frost"))["status"],
                         "insufficient_evidence")
        self.assertEqual(self.r.investigate(self.ref), self.r.investigate(self.ref, ranking="explore"))

    def test_hidden_bridge_and_stale_seed(self):
        grant = self.wb.grant("narrow", "lab", documents=["paper", "method"])
        reader = self.wb.reader(grant["token"])
        args = dict(hops=2, ranking="balanced", query="zirconium")
        result = reader.investigate(self.ref, **args)
        self.assertEqual(result["results"][0]["path"], [])
        self.assertEqual(result["displaced"], [])
        self.assertNotIn("notes", str(result["results"]))
        self.wb.ingest_text("lab", "notes", 2, "New private text on zirconium")
        self.wb.sync_candidates("lab")
        self.assertEqual(reader.investigate(self.ref, **args), result)
        self.wb.ingest_text("lab", "paper", 2, "Changed seed")
        with self.assertRaises(StaleEvidenceError):
            reader.investigate(self.ref, **args)

    def test_invalid_inputs(self):
        for opts in (dict(ranking="unknown"), dict(ranking=[]), dict(query=""), dict(query=2),
                     dict(query="q " * 257), dict(query="q" * 4097)):
            with self.assertRaisesRegex(WarpBeamError, "invalid_arguments"):
                self.r.investigate(self.ref, **opts)

    def test_snapshot_change_and_revocation_during_encoding(self):
        class Encoder:
            model = "test"
            dimension = 2

            def encode(self, texts, *, role):
                if role == "query":
                    self.callback()
                return [[1, 0]] * len(texts)

        model = Encoder()
        args = dict(hops=2, ranking="balanced", query="zirconium")
        self.wb.sync_passage_vectors("lab", model)
        model.callback = lambda: self.wb.ingest_text("lab", "other", 2, "updated")
        with self.assertRaises(ConflictError):
            self.r.investigate(self.ref, model, **args)
        self.wb.sync_passage_vectors("lab", model)
        model.callback = lambda: self.wb.revoke(self.grant["id"])
        with self.assertRaises(UnauthorizedError):
            self.r.investigate(self.ref, model, **args)
