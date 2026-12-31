"""Exercise hot scoped indexes, including mutations that do not advance document heads."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import (ConflictError, StaleEvidenceError, UnauthorizedError, WarpBeam, WarpBeamError,
                      candidates, passage_index, projection)
from warpbeam.service import Service
from warpbeam.contracts import SourceError


class Encoder:
    model = "session-test"
    dimension = 3
    callback = None

    def encode(self, texts, *, role):
        if self.callback:
            self.callback()
        return [[float("vector" in text), float("signal" in text), 1.] for text in texts]


class SessionIndexes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.wb = WarpBeam(self.home)
        self.provider = Encoder()
        for doc, body in (
            ("rfc4000", "Vector signal [RFC4000] uses [RFC4001].\n\nAnother vector."),
            ("rfc4001", "Signal [RFC4001] requires [RFC4002]."),
            ("rfc4002", "Private signal specification [RFC4002]."),
        ):
            self.wb.ingest_text("test", doc, 1, body)
        self.wb.sync_vectors("test", self.provider)
        self.wb.sync_passage_vectors("test", self.provider)
        self.wb.sync_candidates("test")
        self.full = self.wb.grant("all", "test")
        self.small = self.wb.grant("two", "test", documents=["rfc4000", "rfc4001"])
        self.reader = self.enterContext(self.wb.reader(self.full["token"]))
        self.ref = self.reader.search("vector signal")["results"][0]["ref"]

    def mutate(self, sql):
        with closing(sqlite3.connect(self.home / "sources.sqlite")) as db, db:
            db.execute(sql)

    def test_reuse_across_queries_and_batches_matches_unpooled(self):
        cold = self.wb.reader(self.full["token"])
        queries = ["signal", "vector"]
        expected = cold.search_passages(queries, self.provider, mode="all")
        docs = cold.search_documents(queries, self.provider, mode="all")
        with (patch.object(passage_index, "_materialize", wraps=passage_index._materialize) as load,
              patch.object(passage_index, "_lexical", wraps=passage_index._lexical) as fts,
              patch.object(projection, "_matrix", wraps=projection._matrix) as matrix,
              patch.object(projection, "_load", wraps=projection._load) as doc_vectors):
            for _ in range(2):
                self.assertEqual(self.reader.search_passages(queries, self.provider, mode="all"), expected)
                self.assertEqual(self.reader.search_documents(queries, self.provider, mode="all"), docs)
            self.assertEqual((load.call_count, fts.call_count, doc_vectors.call_count), (1, 1, 1))
            corpus_calls = [c for c in matrix.call_args_list if len(c.args[0]) > 2]
            self.assertEqual(len(corpus_calls), 2)
        for mode, localize in (("blocks", False), ("coverage", True), ("bm25", False)):
            args = dict(mode=mode, localize=localize)
            self.assertEqual(self.reader.search_passages(queries, self.provider, **args),
                             cold.search_passages(queries, self.provider, **args))

    def test_switch_scope_same_connection_and_rebuild_after_revocation(self):
        service = self.enterContext(Service(self.home, pool=True))
        for grant in (self.full, self.small, self.full, self.small):
            token = grant["token"]
            other = self.wb.reader(token)
            live = passage_index.search(self.home, token, ["private signal"], self.provider,
                                        mode="all", session=service)
            self.assertEqual(live, other.search_passages(["private signal"], self.provider, mode="all"))
            result = passage_index.investigate(self.home, token, self.ref, self.provider,
                                               hops=2, session=service)
            self.assertEqual(result, other.investigate(self.ref, self.provider, hops=2))
            if grant is self.small:
                self.assertNotIn("Private signal specification", str(result))
                self.assertEqual(live["visible_documents"], 2)
        self.wb.revoke(self.small["id"])
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            passage_index.search(self.home, self.small["token"], ["signal"], self.provider, session=service)
        with service._read_connection() as db:
            self.assertIsNone(db.wb_projection)

    def test_corruption_same_revision_and_model_switch(self):
        for search, table in ((self.reader.search_passages, "passage_vectors_v1"),
                              (self.reader.search_documents, "document_vectors_v1")):
            search(["signal"], self.provider)
            self.provider.model = "another"
            with self.assertRaisesRegex(WarpBeamError, "vectors_incomplete"):
                search(["signal"], self.provider)
            self.provider.model = "session-test"
            search(["signal"], self.provider)
            self.mutate(f"UPDATE {table} SET vector=zeroblob(12) WHERE doc_id='rfc4001'")
            with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
                search(["signal"], self.provider)
        self.reader.search_passages(["vector"], mode="bm25")
        self.mutate("UPDATE passages SET body='changed' WHERE doc_id='rfc4002'")
        with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
            self.reader.search_passages(["vector"], mode="bm25")

    def test_graph_lease_drops_after_signal_write_and_withdrawal(self):
        with patch.object(candidates, "_visible_buckets", wraps=candidates._visible_buckets) as build:
            original = self.reader.investigate(self.ref, hops=2)
            self.assertTrue(any(row["hops"] == 2 for row in original["results"]))
            self.assertEqual(original, self.reader.investigate(self.ref, hops=2))
            self.assertEqual(build.call_count, 1)
            self.mutate("DELETE FROM candidate_signals WHERE domain='test'")
            changed = self.reader.investigate(self.ref, hops=2)
            self.assertEqual(build.call_count, 2)
            self.assertEqual(changed["status"], "insufficient_evidence")
        self.wb.withdraw("test", "rfc4002", 2)
        self.assertEqual(self.reader.search_passages(["signal"], self.provider)["visible_documents"], 2)
        self.wb.ingest_text("test", "rfc4000", 2, "Revised vector.")
        with self.assertRaises(StaleEvidenceError):
            self.reader.investigate(self.ref)

    def test_recheck_after_callback_on_warm_matrix(self):
        self.reader.search_passages(["signal"], self.provider)
        self.provider.callback = lambda: self.wb.ingest_text("test", "rfc4002", 2, "Replacement")
        with self.assertRaises(ConflictError):
            self.reader.search_passages(["signal"], self.provider)
        self.provider.callback = None
        self.wb.sync_passage_vectors("test", self.provider)
        self.reader.search_passages(["signal"], self.provider)
        self.provider.callback = lambda: self.wb.revoke(self.full["id"])
        with self.assertRaises(UnauthorizedError):
            self.reader.search_passages(["signal"], self.provider)

    def test_delta_only_loads_one_doc_and_keeps_full_idf(self):
        reader = self.reader
        def query(r):
            return r.search_passages(["signal", "vector"], self.provider, mode="all")
        query(reader)
        self.wb.ingest_text("test", "rfc4000", 2, "vector revised\n\nsignal\n\nthird")
        with patch.object(passage_index, "_materialize", wraps=passage_index._materialize) as texts, \
             patch.object(passage_index, "_cache", wraps=passage_index._cache) as vectors:
            stats = self.wb.sync_passage_vectors("test", self.provider)
            result = query(reader)
            self.assertEqual((stats["passages"], stats["indexed"], stats["reused"]), (5, 3, 2))
            self.assertTrue(texts.called and vectors.called)
            for call in texts.call_args_list:
                self.assertEqual(set(call.args[1]), {"rfc4000"})
            for call in vectors.call_args_list:
                self.assertEqual(set(call.args[2]), {"rfc4000"})
        reference = self.wb.reader(self.full["token"])
        self.assertEqual(result, query(reference))
        self.wb.withdraw("test", "rfc4001", 2)
        self.assertEqual(query(reader), query(reference))
        self.wb.ingest_text("test", "aaa", 1, "signal\n\nvector")
        self.wb.sync_passage_vectors("test", self.provider)
        self.assertEqual(query(reader), query(reference))
        self.wb.ingest_text("other", "aaa", 1, "unrelated change")
        with patch.object(passage_index, "_lexical", side_effect=AssertionError("rebuilt")):
            query(reader)

    def test_revision_change_plus_unrelated_raw_mutation_is_not_reused(self):
        self.reader.search_passages(["vector"], self.provider)
        self.wb.ingest_text("test", "rfc4000", 2, "new")
        self.mutate("UPDATE passages SET body='altered' WHERE doc_id='rfc4001'")
        with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
            self.wb.sync_passage_vectors("test", self.provider)
        with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
            self.reader.search_passages(["signal"], mode="bm25")

    def test_raw_vector_repair_and_guard_loss(self):
        self.reader.search_passages(["vector"], self.provider)
        self.mutate("UPDATE passage_vectors_v1 SET vector=X'01' WHERE doc_id='rfc4001'")
        with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
            self.reader.search_passages(["vector"], self.provider)
        self.assertEqual(self.wb.sync_passage_vectors("test", self.provider)["indexed"], 1)
        self.reader.search_passages(["vector"], self.provider)
        self.mutate("DROP TRIGGER prepare_passage_vectors_v1_update")
        self.mutate("UPDATE passage_vectors_v1 SET vector=X'01' WHERE doc_id='rfc4001'")
        with self.assertRaisesRegex(WarpBeamError, "index_integrity"):
            self.reader.search_passages(["vector"], self.provider)
        self.assertEqual(self.wb.sync_passage_vectors("test", self.provider)["indexed"], 1)

    def test_lexical_fallback_without_vectors_reuses_unchanged_documents(self):
        self.wb.ingest_text("plain", "one", 1, "first studying")
        self.wb.ingest_text("plain", "two", 1, "second studied")
        token = self.wb.grant("test", "plain")["token"]
        with self.wb.reader(token) as r:
            r.search_passages(["study"], mode="bm25")
            self.wb.ingest_text("plain", "one", 2, "third studying\n\nfourth")
            with patch.object(projection, "_tokens", wraps=projection._tokens) as tokens:
                result = r.search_passages(["study"], mode="bm25")
                self.assertNotIn("second studied", [c.args[0] for c in tokens.call_args_list])
            self.assertEqual(result, self.wb.reader(token).search_passages(["study"], mode="bm25"))

    def test_legacy_layout_and_damaged_terms_fall_back(self):
        with TemporaryDirectory() as folder:
            wb = WarpBeam(folder)
            wb.ingest_text("legacy", "one", 1, "original")
            wb.ingest_text("legacy", "two", 1, "other")
            path = Path(folder)/"sources.sqlite"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute(passage_index.TABLE + " WITHOUT ROWID")
            wb.sync_passage_vectors("legacy", self.provider)
            grant = wb.grant("test", "legacy")
            with wb.reader(grant["token"]) as reader:
                expected = reader.search_passages(["original"], self.provider)
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("UPDATE passage_prepared_v1 SET terms='bad' WHERE doc_id='one'")
                self.assertEqual(reader.search_passages(["original"], self.provider), expected)
                self.assertEqual(wb.sync_passage_vectors("legacy", self.provider, budget=0)["indexed"], 0)
                wb.ingest_text("legacy", "one", 2, "revised")
                self.assertEqual(wb.sync_passage_vectors("legacy", self.provider)["indexed"], 1)
                self.assertEqual(reader.search_passages(["revised"], self.provider),
                                 wb.reader(grant["token"]).search_passages(["revised"], self.provider))

    def test_cold_token_reuse_does_not_change_localized_or_block_results(self):
        with patch.object(projection, "_tokens", wraps=projection._tokens) as tokens:
            self.reader.search_passages(["vector"], self.provider)
            self.assertNotIn("Another vector.", [c.args[0] for c in tokens.call_args_list])
        self.wb.ingest_text("test", "rfc4001", 2, "revised signal\n\nother")
        self.wb.sync_passage_vectors("test", self.provider)
        cold = self.wb.reader(self.full["token"])
        for mode, localize in (("coverage", True), ("blocks", False), ("linear", False)):
            def result(reader):
                return reader.search_passages(["vector signal"], self.provider, mode=mode, localize=localize)
            self.assertEqual(result(self.reader), result(cold))
