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
