"""Backend conformance. Inherit SourceContract and implement open_backend for a fresh namespace."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from warpbeam import WarpBeam, UnauthorizedError, StaleEvidenceError
from warpbeam.contracts import Event, SourceError
from warpbeam.storage import SourceBackend
from warpbeam.store import SourceStore


def put(text, revision=1, domain="main", doc="memo"):
    raw = text.encode()
    return Event("source/1", domain, doc, "upsert", revision, "text/plain", sha256(raw).hexdigest()), raw


class SourceContract:
    """No SQL assumptions here. Each call must open an independent handle on this test's database."""

    def test_identity_restart_tombstone(self):
        db = self.open_backend()
        self.assertIsInstance(db, SourceBackend)
        event, raw = put("alpha")
        self.assertEqual(db.apply_bytes(event, raw), "applied")
        snapshot = db.search("alpha", domain="main")
        ref = snapshot["results"][0]["ref"]
        again = self.open_backend()
        self.assertEqual(again.apply_bytes(event, raw), "duplicate")
        self.assertEqual(again.search("alpha", domain="main"), snapshot)
        self.assertEqual(again.resolve(ref)["text"], "alpha")
        self.assertEqual(again.read(ref,domain="main",limit=1)["passages"][0]["ref"],ref)
        self.assertEqual(again.resolve(ref, domain="other")["status"], "denied")
        with self.assertRaisesRegex(SourceError, "conflict"):
            again.apply_bytes(*put("other"))
        tomb = replace(event, revision=3, operation="withdraw")
        self.assertEqual(again.apply_bytes(tomb, None), "applied")
        self.assertEqual(db.status("main", "memo")["operation"], "withdraw")
        self.assertEqual(db.apply_bytes(tomb, None), "duplicate")
        self.assertEqual(db.search("alpha")["results"], [])
        with self.assertRaisesRegex(SourceError, "stale"):
            self.open_backend().apply_bytes(*put("late", 2))
        db.apply_bytes(*put("alpha", 4))
        self.assertEqual(again.resolve(ref)["status"], "stale")
        self.assertNotEqual(db.search("alpha")["results"][0]["ref"], ref)

    def test_rollback_scope_and_integrity(self):
        db = self.open_backend()
        db.apply_bytes(*put("alpha"))
        before = db.search("alpha", domain="main")
        db.apply_bytes(*put("alpha", domain="elsewhere"))
        with self.assertRaisesRegex(SourceError, "digest_mismatch"):
            db.apply_bytes(put("beta", 2)[0], b"other")
        with self.assertRaisesRegex(SourceError, "invalid_glyph"):
            db.apply_bytes(*put("invalid\x00text", 2))
        self.assertEqual(self.open_backend().search("alpha", domain="main"), before)
        self.assertEqual(db.status("main", "memo")["revision"], 1)

    def test_same_revision_has_one_winner(self):
        db = self.open_backend()
        db.apply_bytes(*put("old"))
        barrier = Barrier(2)

        def write(text):
            writer = self.open_backend()
            barrier.wait(timeout=10)
            try:
                return writer.apply_bytes(*put(text, 2))
            except SourceError as error:
                return str(error)

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(write, ("first", "second")), ["applied", "conflict"])
        self.assertFalse(db.search("old")["results"])
        self.assertEqual(sum(len(db.search(t)["results"]) for t in ("first","second")), 1)


class ReaderContract:
    """Higher-layer requirements. Future adapters must pass these in addition to SourceContract."""

    def test_projection_and_grant_lifecycle(self):
        class Encoder:
            model, dimension = "conformance-v1", 2
            def encode(self, texts, *, role):
                return [[1,1] for _ in texts]

        wb = self.open_owner()
        wb.ingest_text("main", "memo", 1, "alpha\n\nbeta")
        grant = wb.grant("client", "main", documents=["memo"])
        model = Encoder()
        self.assertEqual(wb.sync_passage_vectors("main", model)["indexed"],2)
        reader = self.open_owner().reader(grant["token"])
        def lookup():
            return reader.search_passages(["alpha"], model, localize=True)
        hits = lookup()
        ref = hits["results"][0]["linear"][0]["ref"]
        wb.ingest_text("main", "secret", 1, "alpha")
        self.assertEqual(lookup(), hits)
        wb.ingest_text("main", "memo", 2, "alpha\n\ngamma")
        with self.assertRaises(StaleEvidenceError):
            reader.resolve(ref)
        stats = wb.sync_passage_vectors("main",model)
        self.assertEqual((stats["indexed"],stats["reused"]), (2,1))
        wb.withdraw("main","memo",3)
        self.assertEqual(lookup()["visible_documents"],0)
        self.open_owner().revoke(grant["id"])
        with self.assertRaises(UnauthorizedError):
            lookup()


class SQLite(SourceContract, ReaderContract, unittest.TestCase):
    journal = "delete"

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        with closing(sqlite3.connect(self.home/"sources.sqlite")) as db:
            mode = db.execute("PRAGMA journal_mode="+self.journal).fetchone()[0]
            self.assertEqual(mode, self.journal)

    def open_backend(self):
        return SourceStore(self.home)

    def open_owner(self):
        return WarpBeam(self.home)


class SQLiteWAL(SQLite):
    journal = "wal"
