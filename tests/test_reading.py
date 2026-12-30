"""Budget, lookup, live visibility and revocation on the public reading path."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import WarpBeam, StaleEvidenceError, UnauthorizedError, ValidationError
from warpbeam.selection import _fit


class Constant:
    model = "tiny-test"
    dimension = 2

    def encode(self, texts, *, role):
        return [[1, 0] for _ in texts]


class TestReading(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.wb = WarpBeam(self.home)
        self.wb.ingest_text("lib", "a", 1, "An unrelated long article heading.\n\nAlpha limits delay.")
        self.wb.ingest_text("lib", "b", 1, "A very different passage up front.\n\nBeta measures delay.")
        self.grant = self.wb.grant("reader", "lib", documents=["a", "b"])
        self.r = self.wb.reader(self.grant["token"])
        self.p = Constant()
        self.wb.sync_passage_vectors("lib", self.p)

    def query(self):
        return self.r.search_passages(["Alpha limits and Beta measures delay"], self.p,
                                      localize=True, mode="coverage")

    def test_budget_replaces_without_reordering_or_writing(self):
        path = self.home/"sources.sqlite"
        raw = path.read_bytes()
        first = self.r.search_passages(["Alpha limits and Beta measures delay"], self.p, mode="coverage")
        result = self.query()
        hits = result["results"][0]["coverage"]
        self.assertEqual([h["doc_id"] for h in hits], [h["doc_id"] for h in first["results"][0]["coverage"]])
        self.assertEqual({h["text"] for h in hits}, {"Alpha limits delay.", "Beta measures delay."})
        for h in hits:
            self.assertEqual(h["ordinal"], 1)
            self.assertEqual(self.r.read(h["ref"], offset=h["ordinal"], limit=1)["passages"][0]["ref"], h["ref"])
            self.assertEqual(h["text"], self.r.resolve(h["ref"])["text"])
        self.assertLessEqual(sum(len(h["text"]) for h in hits),sum(h["original_chars"] for h in hits))
        self.assertEqual(raw,path.read_bytes())
        self.wb.ingest_text("lib","hidden",1,"Alpha limits delay. " * 100)
        self.assertEqual(result,self.query())
        self.wb.ingest_text("lib","a",2,"A replacement")
        with self.assertRaises(StaleEvidenceError):
            self.r.resolve(next(h["ref"] for h in hits if h["doc_id"]=="a"))

    def test_lexical_empty_and_invalid_options(self):
        result = self.r.search_passages(["Alpha", "absent"],mode="bm25",localize=True)
        self.assertEqual(result["query_vectors"],0)
        self.assertEqual(result["results"][0]["bm25"][0]["matched_terms"],["alpha"])
        self.assertEqual(result["results"][1]["bm25"],[])
        self.wb.ingest_text("lib", "a", 2, "Title\n\nMethod\n\nA major fracture was observed.")
        for localize in (False, True):
            row, = self.r.search_passages(["fractures"], mode="bm25", localize=localize)["results"]
            hit, = row["bm25"]
            self.assertEqual(hit["ordinal"], 2)
            self.assertIn("fracture", self.r.resolve(hit["ref"])["text"])
        for options in (dict(limit=11),dict(mode="all")):
            with self.assertRaises(ValidationError):
                self.r.search_passages(["alpha"],self.p,localize=True,**options)
        with self.assertRaises(ValidationError):
            self.r.search_passages(["alpha"],self.p,localize=1)

    def test_revoke_during_query(self):
        encode = self.p.encode
        def revoke(texts, *, role):
            self.wb.revoke(self.grant["id"])
            return encode(texts, role=role)
        self.p.encode = revoke
        with self.assertRaises(UnauthorizedError):
            self.query()

    def test_caps_cover_each_document(self):
        groups = [[0,1],[2,3,4]]
        lengths = [10,20,11,22,40]
        for limit in range(21,61):
            ids = _fit(groups, [1,4,2,4,5], lengths, limit)
            self.assertTrue(all(i in g for i,g in zip(ids,groups,strict=True)))
            self.assertLessEqual(sum(lengths[i] for i in ids),limit)
