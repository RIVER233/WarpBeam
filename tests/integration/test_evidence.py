import hashlib
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from warpbeam.contracts import Event, SourceError
from warpbeam.store import SourceStore

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = SourceStore(self.root)
        self.first = Event.load(EXAMPLES / "1-upsert.json")
        self.second = Event.load(EXAMPLES / "2-upsert.json")
        self.withdraw = Event.load(EXAMPLES / "3-withdraw.json")
        self.objects = EXAMPLES / "objects"

    def put(self, data, **changes):
        digest = hashlib.sha256(data).hexdigest()
        (self.root / digest).write_bytes(data)
        return self.store.ingest(replace(self.first, sha256=digest, **changes), self.root)

    def test_update_replay_and_withdraw(self):
        self.store.ingest(self.first, self.objects)
        before = self.store.search("EF-204")
        ref = before["results"][0]["ref"]
        self.assertIn("42 MPa", self.store.resolve(ref)["text"])
        self.assertIsNone(before["results"][0]["page_start"])
        self.assertEqual(self.store.ingest(self.first, self.root), "duplicate")
        self.assertEqual(before, self.store.search("EF-204"))
        self.store.ingest(self.second, self.objects)
        after = self.store.search("EF-204")
        self.assertNotEqual(after["snapshot_id"], before["snapshot_id"])
        self.assertIn("46 MPa", after["results"][0]["snippet"])
        self.assertEqual(self.store.resolve(ref)["status"], "stale")
        self.assertNotIn("text", self.store.resolve(ref))
        self.store.apply(self.withdraw, self.objects)
        self.assertEqual(self.store.search("EF-204")["results"], [])
        self.assertEqual(self.store.resolve(after["results"][0]["ref"])["status"], "stale")

    def test_raw_head_hides_old_index_and_can_be_promoted_without_object(self):
        self.store.ingest(self.first, self.objects)
        ref = self.store.search("strength")["results"][0]["ref"]
        self.store.apply(self.second, self.objects)
        self.assertEqual(self.store.search("strength")["results"], [])
        self.assertEqual(self.store.resolve(ref)["status"], "stale")
        self.store.ingest(self.second, self.root)
        self.assertIn("46 MPa", self.store.search("strength")["results"][0]["snippet"])

    def test_invalid_content_and_index_failure_preserve_previous_state(self):
        self.store.ingest(self.first, self.objects)
        before = self.store.search("EF-204")
        for data in (b"  ", bytes([255]), b"x" + bytes([0]), "���".encode()):
            with self.assertRaises(SourceError):
                self.put(data, revision=2)
        with patch("warpbeam.store.write_index", side_effect=sqlite3.OperationalError("full")):
            with self.assertRaises(sqlite3.Error):
                self.store.ingest(self.second, self.objects)
        self.assertEqual(self.store.status("lab", "EF-204")["revision"], 1)
        self.assertEqual(self.store.search("EF-204"), before)

    def test_scopes_and_failures(self):
        self.store.ingest(self.first, self.objects)
        ref = self.store.search("EF-204")["results"][0]["ref"]
        self.store.ingest(replace(self.first, source_id="other"), self.objects)
        self.assertEqual(len(self.store.search("EF-204", domain="other")["results"]), 1)
        self.assertEqual(len(self.store.search("EF-204")["results"]), 2)
        self.assertEqual(self.store.resolve(ref)["status"], "ok")
        self.assertEqual(self.store.resolve(ref, domain="other")["status"], "denied")
        self.assertEqual(self.store.resolve("bad")["status"], "unresolved")
        self.assertEqual(SourceStore(self.root / "empty").resolve(ref)["status"], "missing")
        self.assertEqual(self.store.resolve(ref[:-1] + ("1" if ref[-1] != "1" else "2"))["status"],
                         "unresolved")

    def test_mixed_text_identifiers_and_references(self):
        self.store.ingest(self.first, self.objects)
        self.store.ingest(Event.load(EXAMPLES / "mixed.json"), self.objects)
        self.assertEqual(len(self.store.search("EF-204")["results"]), 1)
        self.assertEqual(self.store.search("EF-2040")["results"][0]["doc_id"], "EF-2040")
        self.assertIn("混凝土", self.store.search("凝土")["results"][0]["snippet"])
        self.assertEqual(self.store.search("unknown")["results"], [])
        self.assertEqual(self.store.search("EF-204", domain="other")["results"], [])

    def test_long_paragraph_can_be_resolved(self):
        self.put(b"word " * 500 + b"lastmarker")
        hit = self.store.search("lastmarker")["results"][0]
        self.assertIn("lastmarker", self.store.resolve(hit["ref"])["text"])
        self.assertLessEqual(len(hit["snippet"]), 1000)

    def test_tampered_chunk_is_not_verified(self):
        self.store.ingest(self.first, self.objects)
        ref = self.store.search("strength")["results"][0]["ref"]
        with self.store.connect() as db:
            db.execute("UPDATE passages SET body='wrong'")
        result = self.store.resolve(ref)
        self.assertEqual(result["status"], "unresolved")
        self.assertNotIn("text", result)
        with self.assertRaisesRegex(SourceError, "index_mismatch"):
            self.store.search("strength")

    def test_chinese_queries_require_character_order(self):
        self.put("凝固前 土壤".encode())
        self.assertEqual(self.store.search("凝土")["results"], [])

    def test_wal_writer_between_fingerprint_and_query_does_not_mix_versions(self):
        from warpbeam import retrieval

        self.store.ingest(self.first, self.objects)
        with self.store.connect() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        before = self.store.search("strength")
        snapshot = retrieval.snapshot

        def interleave(reader):
            old = snapshot(reader)
            self.store.ingest(self.second, self.objects)
            return old

        with patch.object(retrieval, "snapshot", side_effect=interleave):
            self.assertEqual(self.store.search("strength"), before)
        after = self.store.search("strength")
        self.assertNotEqual(before["snapshot_id"], after["snapshot_id"])
        self.assertIn("46 MPa", after["results"][0]["snippet"])
