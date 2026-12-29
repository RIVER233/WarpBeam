"""Real stores, tiny deterministic provider and hostile lifecycle changes."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import ConflictError, StaleEvidenceError, UnauthorizedError, WarpBeam, WarpBeamError


class Encoder:
    model = "local-test-v1"
    dimension = 2
    callback = None

    def encode(self, texts, *, role):
        if self.callback:
            self.callback()
        return [[int("water" in t or "aqua" in t), 0.2] for t in texts]


class TestPassages(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sources.sqlite"
        self.wb = WarpBeam(folder.name)
        self.p = Encoder()
        self.wb.ingest_text("lib", "a", 1, "stone\n\naqua\n\naqua")
        self.wb.ingest_text("lib", "b", 1, "water")
        self.grant = self.wb.grant("reader", "lib", documents=["a", "b"])
        self.r = self.wb.reader(self.grant["token"])

    def sync(self, budget=10):
        return self.wb.sync_passage_vectors("lib", self.p, budget=budget)

    def search(self):
        return self.r.search_passages(["water", "water"], self.p, mode="all")

    def test_bm25_tokenizes_each_visible_passage_once_per_batch(self):
        from warpbeam import projection

        self.wb.ingest_text("lib", "hidden", 1, "aqua secret")
        with patch.object(projection, "_tokens", wraps=projection._tokens) as tokenize:
            rows = self.r.search_passages(["aqua water", "stone aqua"], mode="bm25")["results"]
        self.assertEqual([c.args[0] for c in tokenize.call_args_list
                          if c.args[0] in {"stone", "aqua", "water", "aqua secret"}],
                         ["stone", "aqua", "aqua", "water"])
        self.assertEqual({hit["doc_id"] for hit in rows[0]["bm25"]}, {"a", "b"})
        self.assertEqual(rows[1]["bm25"][0]["doc_id"], "a")
        for row in rows:
            for hit in row["bm25"]:
                self.assertEqual(self.r.resolve(hit["ref"])["status"], "ok")

    def test_revision_reuse_rebind_and_restore(self):
        with self.assertRaisesRegex(WarpBeamError, "vector_budget"):
            self.sync(2)
        s = self.sync()
        self.assertEqual((s["passages"], s["indexed"], self.sync(0)["calls"]), (4, 3, 0))
        result = self.search()
        self.assertEqual(result["query_vectors"], 1)
        old = result["results"][0]["passage"][0]["ref"]
        self.assertEqual(self.r.resolve(old)["text"], "aqua")
        self.wb.ingest_text("lib", "a", 2, "aqua\n\nnew")
        with self.assertRaises(StaleEvidenceError):
            self.r.investigate(old)
        with self.assertRaisesRegex(WarpBeamError, "vectors_incomplete"):
            self.search()
        self.assertEqual(self.sync(1)["indexed"], 1)
        self.assertNotEqual(old, self.search()["results"][0]["passage"][0]["ref"])
        self.wb.withdraw("lib", "a", 3)
        self.assertEqual(self.search()["visible_documents"], 1)
        self.wb.ingest_text("lib", "a", 4, "aqua")
        self.assertEqual(self.sync()["indexed"], 1)

    def test_scope_similarity_and_no_writes(self):
        self.sync()
        before = self.search()
        self.wb.ingest_text("lib", "hidden", 1, "water")
        self.assertEqual(before, self.search())
        start = before["results"][0]["bm25"][0]["ref"]
        data = self.path.read_bytes()
        pair = self.r.investigate(start, self.p)
        self.assertEqual(pair["status"], "insufficient_evidence")
        self.assertEqual([h["text"] for h in pair["results"]], ["aqua"])
        self.assertEqual(data, self.path.read_bytes())

    def test_corruption_and_model_change(self):
        self.sync()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE passage_vectors_v1 SET vector=X'01' WHERE doc_id='b'")
        with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
            self.search()
        self.assertEqual(self.sync()["indexed"], 1)
        self.p.model = "local-test-v2"
        with self.assertRaisesRegex(WarpBeamError, "vectors_incomplete"):
            self.search()
        self.assertEqual(self.sync()["indexed"], 3)

    def test_concurrent_write_and_revocation(self):
        self.p.callback = lambda: self.wb.ingest_text("lib", "b", 2, "rain")
        with self.assertRaises(ConflictError):
            self.sync()
        self.p.callback = None
        self.assertEqual(self.sync()["indexed"], 3)
        self.p.callback = lambda: self.wb.revoke(self.grant["id"])
        with self.assertRaises(UnauthorizedError):
            self.search()

    def test_direct_citation_review_only(self):
        self.wb.ingest_text("net", "rfc6749", 1, "The OAuth 2.0 Authorization Framework [RFC6749].")
        self.wb.ingest_text("net", "rfc6750", 1, "Bearer Token Usage [RFC6750] for [RFC6749].")
        self.wb.sync_candidates("net")
        r = self.wb.reader(self.wb.grant("reader", "net")["token"])
        ref = r.search("Bearer")["results"][0]["ref"]
        self.assertEqual(r.investigate(ref, structural=False)["status"], "insufficient_evidence")
        result = r.investigate(ref)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["results"][0]["doc_id"], "rfc6749")
        narrow = self.wb.reader(self.wb.grant("other", "net", documents=["rfc6750"])["token"])
        self.assertEqual(narrow.investigate(ref)["results"], [])
        with self.assertRaises(UnauthorizedError):
            self.r.investigate(ref)
