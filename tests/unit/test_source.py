import hashlib
import tempfile
import unittest
from pathlib import Path

from warpbeam.contracts import Event, SourceError
from warpbeam.store import SourceStore


class SourceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = SourceStore(self.root / "state")
        self.digest = hashlib.sha256(b"example").hexdigest()
        self.path = self.root / self.digest
        self.path.write_bytes(b"example")
        self.data = dict(schema="source/1", source_id="lab", doc_id="EF-204",
                         operation="upsert", revision=1, media_type="text/plain",
                         sha256=self.digest)

    def apply(self, **changes):
        return self.store.apply(Event.parse(self.data | changes), self.root)

    def test_tombstone_survives_restart_and_prevents_late_delivery(self):
        self.assertEqual(self.apply(), "applied")
        self.path.unlink()
        self.assertEqual(self.apply(), "duplicate")
        self.assertEqual(self.apply(operation="withdraw", revision=3), "applied")
        self.store = SourceStore(self.root / "state")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.apply(revision=2)
        self.assertEqual(self.store.status("lab", "EF-204")["operation"], "withdraw")
        with self.assertRaisesRegex(SourceError, "conflict"):
            self.apply(revision=3)

    def test_first_event_can_be_a_withdrawal_and_other_sources_are_independent(self):
        self.apply(revision=4, operation="withdraw")
        self.apply(source_id="other")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.apply()
        self.assertEqual(self.store.status("other", "EF-204")["revision"], 1)
        self.assertEqual(self.apply(revision=5), "applied")

    def test_invalid_payload_does_not_advance_watermark(self):
        self.apply()
        self.path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(SourceError, "digest_mismatch"):
            self.apply(revision=2)
        self.path.unlink()
        try:
            self.path.symlink_to(self.root / "state", target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            # Non-elevated Windows without Developer Mode. Exercise a real
            # directory and simulate a symlink to otherwise valid data.
            self.path.mkdir()
            with self.assertRaisesRegex(SourceError, "invalid_object"):
                self.apply(revision=2)
            self.path.rmdir()
            self.path.write_bytes(b"example")
            from unittest.mock import patch
            with patch.object(type(self.path), "is_symlink", return_value=True):
                with self.assertRaisesRegex(SourceError, "invalid_object"):
                    self.apply(revision=2)
        else:
            with self.assertRaisesRegex(SourceError, "invalid_object"):
                self.apply(revision=2)
        self.assertEqual(self.store.status("lab", "EF-204")["revision"], 1)

    def test_closed_schema(self):
        for bad in (dict(doc_id="../x"), dict(source_id=""), dict(revision=True),
                    dict(revision=0), dict(revision=2**63), dict(operation="remove"),
                    dict(sha256="a"*63), dict(media_type="image/png"), dict(path="/x"),
                    dict(schema="source/2"), dict(doc_id=None)):
            with self.subTest(bad=bad), self.assertRaises(SourceError):
                Event.parse(self.data | bad)
