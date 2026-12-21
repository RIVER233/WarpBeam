"""Offline regression for scoped retrieval, replacement, failure and audit boundaries."""
from pathlib import Path
import sqlite3
import struct
from contextlib import closing
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, UnauthorizedError, ConflictError, WarpBeamError, StaleEvidenceError
from warpbeam.llm_extract import denoise_candidates
from warpbeam.projection import _scores


class Encoder:
    model = "test/1"
    dimension = 3

    def __init__(self):
        self.calls = []

    def encode(self, texts, *, role):
        self.calls.append((role, len(texts)))
        return [[int("aqua" in t or "water" in t), int("stone" in t), 0.2] for t in texts]


class TestProjection(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.wb = WarpBeam(self.home)
        self.provider = Encoder()
        self.db = self.home / "sources.sqlite"
        for doc, text in (("a", "aqua"), ("b", "stone")):
            self.wb.ingest_text("lib", doc, 1, text)
        self.grant = self.wb.grant("viewer", "lib", documents=["a", "b"])
        self.reader = self.wb.reader(self.grant["token"])

    def search(self):
        return self.reader.search_documents(["water", "stone", "water"], self.provider, mode="all")

    def test_stdlib_scores_stream_query_rows(self):
        a, b = struct.pack("<2f", 1., 0.), struct.pack("<2f", 0., -1.)
        queries = iter([a, b])
        with patch.dict("sys.modules", numpy=None):
            scores = iter(_scores(queries, [a, b, a], 2))
            self.assertEqual(next(scores), [1., 0., 1.])
            self.assertEqual(list(queries), [b])

    def test_repeat_scoped_reopen_and_invalidation(self):
        wb, p = self.wb, self.provider
        self.assertEqual(wb.sync_vectors("lib", p)["indexed"], 2)
        self.assertEqual(WarpBeam(self.home).sync_vectors("lib", p, budget=0)["reused"], 2)
        self.assertEqual(p.calls, [("document", 2)])
        before = self.db.read_bytes()
        result = self.search()
        self.assertEqual(before, self.db.read_bytes())
        self.assertEqual(p.calls[-1], ("query", 2))
        self.assertEqual(result["status"], "unverified_candidate")
        first = result["results"][0]
        self.assertEqual(first["bm25"], [])
        for route in ("dense", "linear", "rrf"):
            self.assertEqual(first[route][0]["doc_id"], "a")
        old = first["linear"][0]["first_ref"]
        self.assertEqual(self.reader.resolve(old)["text"], "aqua")
        wb.ingest_text("lib", "hidden", 1, "water " * 50)
        wb.ingest_text("other", "a", 1, "water")
        self.assertEqual(result, self.search())
        wb.sync_vectors("lib", p)
        self.assertEqual(result, self.search())
        wb.ingest_text("lib", "a", 2, "stone")
        with self.assertRaisesRegex(WarpBeamError, "vectors_incomplete"):
            self.search()
        with self.assertRaises(StaleEvidenceError):
            self.reader.resolve(old)
        self.assertEqual(wb.sync_vectors("lib", p)["indexed"], 1)
        wb.withdraw("lib", "a", 3)
        self.assertEqual(self.search()["visible_documents"], 1)
        with closing(sqlite3.connect(self.db)) as db, db:
            self.assertFalse(db.execute("SELECT 1 FROM document_vectors_v1 WHERE doc_id='a'").fetchone())
        wb.ingest_text("lib", "a", 4, "aqua")
        self.assertEqual(wb.sync_vectors("lib", p)["indexed"], 1)
        self.assertNotEqual(old, self.search()["results"][0]["linear"][0]["first_ref"])
        wb.revoke(self.grant["id"])
        n = len(p.calls)
        with self.assertRaises(UnauthorizedError):
            self.search()
        self.assertEqual(len(p.calls), n)

    def test_budget_bad_output_atomic_and_model_switch(self):
        wb, p = self.wb, self.provider
        with self.assertRaisesRegex(WarpBeamError, "vector_budget"):
            wb.sync_vectors("lib", p, budget=1)
        self.assertFalse(p.calls)
        wb.sync_vectors("lib", p)
        before = self.db.read_bytes()
        p.model = "new"
        with self.assertRaisesRegex(WarpBeamError, "vectors_incomplete"):
            self.search()
        good = p.encode
        for bad in ([0]*3, [0], [float("nan")]*3, [1, 2, float("inf")]):
            p.encode = lambda texts, role: [bad] if texts == ["stone"] else good(texts, role=role)
            with self.assertRaisesRegex(WarpBeamError, "invalid_vectors"):
                wb.sync_vectors("lib", p, batch_size=1)
            self.assertEqual(self.db.read_bytes(), before)
        p.encode = good
        self.assertEqual(wb.sync_vectors("lib", p)["indexed"], 2)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE document_vectors_v1 SET vector=zeroblob(12) WHERE doc_id='a'")
        with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
            self.search()
        self.assertEqual(wb.sync_vectors("lib", p)["indexed"], 1)

    def test_writer_race_and_revocation_during_encoding(self):
        p = self.provider
        original = p.encode

        def mutate(texts, role):
            if role == "document":
                self.wb.ingest_text("lib", "a", 2, "new")
            else:
                self.wb.revoke(self.grant["id"])
            return original(texts, role=role)
        p.encode = mutate
        with self.assertRaises(ConflictError):
            self.wb.sync_vectors("lib", p)
        self.assertEqual(self.wb.sync_vectors("lib", Encoder())["indexed"], 2)
        with self.assertRaises(UnauthorizedError):
            self.search()

    def test_query_encoding_requires_visible_complete_vectors(self):
        wb, p = self.wb, self.provider
        queries = ["water", "stone", "water"]
        searches = (self.reader.search_documents, self.reader.search_passages)
        for search in searches:
            with self.assertRaisesRegex(WarpBeamError, "vectors_incomplete"):
                search(queries, p, mode="all")
        self.assertFalse(p.calls)
        wb.sync_vectors("lib", p)
        wb.sync_passage_vectors("lib", p)
        p.calls.clear()
        live = [search(queries, p, mode="all") for search in searches]
        self.assertEqual(p.calls, [("query", 2), ("query", 2)])
        for doc in ("a", "b"):
            wb.withdraw("lib", doc, 2)
        p.calls.clear()
        for search, before in zip(searches, live):
            result = search(queries, p, mode="all")
            self.assertEqual(result["space"], before["space"])
            self.assertEqual(result["query_vectors"], 0)
            self.assertEqual(result["results"], [{key: [] for key in before["results"][0]} for _ in queries])
        blocks = self.reader.search_passages(queries, p, mode="blocks")
        self.assertEqual(blocks["results"], [{"blocks": []} for _ in queries])
        self.assertEqual(blocks["query_vectors"], 0)
        self.assertFalse(p.calls)

    def test_lexical_only_no_vector_table(self):
        out = self.reader.search_documents(["stone", "stone aqua"], mode="bm25")
        self.assertEqual(len(out["results"][1]["bm25"]), 2)
        self.assertIsNone(out["space"])
        self.assertEqual(out["query_vectors"], 0)
        with self.assertRaises(WarpBeamError):
            self.reader.search_documents([""], mode="bm25")
        with self.assertRaises(WarpBeamError):
            self.reader.search_documents(["stone"], mode="all")

    def test_boilerplate_dilution_and_real_dependency(self):
        for i in range(5):
            self.wb.ingest_text("mix", f"rfc{4010+i}", 1,
                                f"Study {i}. Key words are interpreted as described in [RFC9998].")
        self.wb.sync_candidates("mix")
        r = self.wb.reader(self.wb.grant("view", "mix")["token"])
        self.assertFalse(r.discover_candidates()["candidates"])
        for i in range(5):
            self.wb.ingest_text("mix", f"other{i}", 1, "Unrelated abstract.")
        self.assertFalse(r.discover_candidates()["candidates"])
        for i in range(2):
            self.wb.ingest_text("mix", f"rfc{5010+i}", 1,
                                "Resolver DNS resource records are encoded per [RFC1035].")
        self.wb.sync_candidates("mix")
        candidates = r.discover_candidates()["candidates"]
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["bridge"], "RFC 1035")
        self.assertGreater(candidates[0]["other_bridges"], 0)

    def test_unsent_is_not_rejected(self):
        items = [dict(id=str(i), signal="identifier", source_doc="a", target_doc=str(i),
                      bridge="term") for i in range(18)]
        result = denoise_candidates({"candidates": items}, None,
                                    transport=lambda *_: '{"decisions":[]}')
        self.assertEqual(result["not_reviewed"], ["16", "17"])
        self.assertTrue(result["review_budget_exhausted"])
        self.assertEqual(len(result["dropped_noise"]), 16)


    def test_related_keeps_real_anchor_and_explicit_scope(self):
        wb = self.wb
        wb.ingest_text("r", "rfc1010", 1, "Alpha evidence\n\nOther passage cites [RFC2020].")
        wb.ingest_text("r", "rfc2020", 1, "Alpha [RFC2020] material.")
        wb.ingest_text("r", "hidden", 1, "Alpha evidence hidden")
        wb.sync_vectors("r", self.provider)
        reader = wb.reader(wb.grant("viewer", "r", documents=["rfc1010", "rfc2020"])["token"])
        ref = reader.search("evidence")["results"][0]["ref"]
        result = reader.related_documents(ref, self.provider)
        self.assertEqual(result["anchor"], ref)
        item, = result["results"]
        self.assertEqual(item["doc_id"], "rfc2020")
        self.assertEqual(item["bridge"]["status"], "unverified_candidate")
        self.assertNotEqual(item["bridge"]["source_ref"], ref)
        self.assertNotIn("hidden", str(result))
        wb.withdraw("r", "rfc1010", 2)
        with self.assertRaises(StaleEvidenceError):
            reader.related_documents(ref, self.provider)

    def test_concurrent_model_replacement(self):
        winner, delayed = Encoder(), Encoder()
        winner.model = "winner"
        callback = delayed.encode

        def overlap(texts, role):
            self.wb.sync_vectors("lib", winner)
            return callback(texts, role=role)
        delayed.encode = overlap
        with self.assertRaises(ConflictError):
            self.wb.sync_vectors("lib", delayed)
        self.assertEqual(self.wb.sync_vectors("lib", winner, budget=0)["reused"], 2)
