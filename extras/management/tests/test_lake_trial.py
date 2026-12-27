"""Dependency-free guardrails for the source-only lake pilot."""
from pathlib import Path
import runpy
import tempfile
import unittest

from warpbeam_management.catalog import CatalogError, fingerprint


pilot = runpy.run_path(str(Path(__file__).resolve().parents[1] / "pilots" / "lake_trial.py"))


class LakeTrial(unittest.TestCase):
    def setUp(self):
        self.sample = [(fingerprint(i), 100+i, 5+i) for i in range(8)]

    def test_historical_correction_is_one_known_value(self):
        first, both, current = pilot["versions"](self.sample)
        self.assertEqual(len(first), 4)
        self.assertEqual(first, both[:4])
        self.assertIsNone(first[0][-1])
        self.assertEqual(current[0][-1], 5)
        self.assertEqual(both[1:], current[1:])
        self.assertEqual([r[1] for r in current], [1]*4 + [2]*4)

    def test_duplicate_documents_and_invalid_metrics(self):
        for sample in (self.sample[:3], self.sample*2, self.sample + [("name", 50, 1)],
                       self.sample + [(fingerprint(99), 100, False)]):
            with self.assertRaises(CatalogError):
                pilot["versions"](sample)

    def test_unknown_approval_and_active_writer_stop_before_maintenance(self):
        for pins, active in ((None, False), ({4}, False), (set(), True), (set(), None)):
            with self.assertRaisesRegex(CatalogError, "retention_conflict"):
                pilot["_maintain"](None, None, True, [3, 4, 5], [], pins, active)
        pilot["retention"]([3, 4], {5}, False)

    def test_missing_changed_extra_and_uncheckpointed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "data.parquet"
            path.write_bytes(b"trial")
            delete = root / "part-delete.parquet"
            delete.write_bytes(b"row")
            original = pilot["inventory"](root)
            pilot["verify"](root, original)
            for body in (b"bad", None):
                if body is None:
                    delete.unlink()
                else:
                    delete.write_bytes(body)
                with self.assertRaisesRegex(CatalogError, "component_mismatch"):
                    pilot["verify"](root, original)
            delete.write_bytes(b"row")
            (root / "extra.parquet").touch()
            with self.assertRaisesRegex(CatalogError, "component_mismatch"):
                pilot["verify"](root, original)
            (root / "catalog.db.wal").touch()
            with self.assertRaisesRegex(CatalogError, "not_frozen"):
                pilot["inventory"](root)

    def test_read_rejects_absent_version_and_untrusted_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(CatalogError, "snapshot_missing"):
                pilot["_read"](None, root, False, 1)
            (root / "v1.json").write_text('[["../other.parquet","invalid"]]')
            with self.assertRaisesRegex(CatalogError, "part_mismatch"):
                pilot["_read"](None, root, False, 1)
