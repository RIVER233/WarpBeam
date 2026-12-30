from pathlib import Path
import tempfile
import unittest

from warpbeam import WarpBeam, intake, intake_queue, publication, source_history as history, vault
from warpbeam.contracts import SourceError
from warpbeam.store import SourceStore


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "live"
        self.base = self.root / "snapshot"
        self.delta = self.root / "delta"
        self.new = self.root / "recovery"
        self.path = self.root / "spec.txt"
        publication.manage(self.home, "lab")
        self.first = self.publish("A baseline text for the study.")
        history.enable(self.home, "lab")
        vault.transfer(self.home, "backup", self.base)

    def publish(self, body):
        if body:
            self.path.write_text(body, encoding="utf8")
            item, = intake_queue.stage(self.home, "lab", [self.path], kind="note")["items"]
        else:
            item = publication.withdraw(self.home, "lab", self.first["doc_id"])
        intake_queue.decide(self.home, item["id"], "approve", item["plan"])
        return publication.publish(self.home, item["id"])

    def test_prefix_and_withdrawal(self):
        publication.manage(self.home, "other")
        second = self.publish("A different calibration result.")
        ref = SourceStore(self.home).search("calibration")["results"][0]["ref"]
        self.assertEqual(publication.publish(self.home, second["id"]), second)
        duplicate = self.publish("A different calibration result.")
        withdrawn = self.publish(None)
        delta = history.export(self.home, "lab", self.base, self.delta)
        self.assertEqual(delta["position"], 3)
        interim = self.root / "interim"
        history.replay(self.base, self.delta, interim, delta["sha256"], until=1)
        self.assertEqual(SourceStore(interim).search("calibration")["results"][0]["ref"], ref)
        history.replay(self.base, self.delta, self.new, delta["sha256"])
        for receipt in (self.first, second, duplicate, withdrawn):
            self.assertEqual(publication.receipt(self.new, receipt["id"]), receipt)
        self.assertEqual(SourceStore(self.new).search("calibration")["results"], [])
        self.assertFalse((self.new / vault.QUEUE).exists())
        with SourceStore(self.new).connect() as db:
            self.assertEqual(db.execute("SELECT * FROM import_domains").fetchall(), [("lab", None)])
        with self.assertRaisesRegex(SourceError, "new_destination_required"):
            history.replay(self.base, self.delta, self.home, delta["sha256"])

    def test_managed_sdk_baseline(self):
        self.home = self.root / "adopted"
        WarpBeam(self.home).ingest_text("lab", "rule", 1, "Original requirement.")
        ref = SourceStore(self.home).search("requirement")["results"][0]["ref"]
        publication.manage(self.home, "lab")
        history.enable(self.home, "lab")
        base = self.root / "adopted-base"
        vault.transfer(self.home, "backup", base)
        self.publish("Additional instructions.")
        delta = history.export(self.home, "lab", base, self.delta)
        result = history.replay(base, self.delta, self.new, delta["sha256"])
        self.assertEqual((result["documents"], result["position"]), (2, 1))
        restored = SourceStore(self.new)
        self.assertEqual(restored.search("requirement")["results"][0]["ref"], ref)
        with restored.connect() as db:
            self.assertEqual(intake.binding(db, "lab", "rule")["metadata"], {"record_key": "rule"})
        with SourceStore(self.home).connect() as db:
            db.execute("DELETE FROM indexed WHERE doc_id='rule'")
        with self.assertRaisesRegex(SourceError, "projection_mismatch"):
            history.enable(self.home, "lab")

    def test_missing_or_damaged(self):
        row = self.publish("A replacement source.")
        delta = history.export(self.home, "lab", self.base, self.delta)
        (self.delta / row["sha256"]).write_bytes(b"incorrect")
        with self.assertRaisesRegex(SourceError, "digest_mismatch"):
            history.replay(self.base, self.delta, self.new, delta["sha256"])
        self.assertFalse(self.new.exists())
        with SourceStore(self.home).connect() as db:
            db.execute("DELETE FROM source_history")
        with self.assertRaisesRegex(SourceError, "history_gap"):
            history.export(self.home, "lab", self.base, self.root / "gap")

    def test_later_baseline_fork_and_retention(self):
        fork = self.root / "fork"
        vault.transfer(fork, "restore", self.base)
        self.publish("Change after splitting.")
        later = self.root / "later"
        vault.transfer(self.home, "backup", later)
        self.publish("New measurement after the snapshot.")
        delta = history.export(self.home, "lab", later, self.delta)
        self.assertEqual(delta["start"], 1)
        with self.assertRaisesRegex(SourceError, "baseline_mismatch"):
            history.replay(self.base, self.delta, self.new, delta["sha256"])
        history.replay(later, self.delta, self.new, delta["sha256"])
        with self.assertRaisesRegex(SourceError, "history_fork"):
            history.export(fork, "lab", later, self.root / "branch")
        info = history.log(self.home, "lab", after=1)
        self.assertEqual([e["position"] for e in info["entries"]], [2])
        history.forget(self.home, "lab", info["stream"])
        self.assertEqual(history.enable(self.home, "lab")["position"], 0)
        with self.assertRaisesRegex(SourceError, "history_fork"):
            history.export(self.home, "lab", self.base, self.root / "reset")

    def test_native_pdf_projection(self):
        import importlib.util
        if not importlib.util.find_spec("pypdf"):
            self.skipTest("optional PDF reader")
        from integration.test_pdf import fixture
        path = self.root / "trial.pdf"
        path.write_bytes(fixture(b"Measured calibration 42 MPa"))
        item, = intake_queue.stage(self.home, "lab", [path], kind="note")["items"]
        intake_queue.decide(self.home, item["id"], "approve", item["plan"])
        publication.publish(self.home, item["id"])
        delta = history.export(self.home, "lab", self.base, self.delta)
        history.replay(self.base, self.delta, self.new, delta["sha256"])
        self.assertEqual(SourceStore(self.home).search("calibration")["results"][0]["ref"],
                         SourceStore(self.new).search("calibration")["results"][0]["ref"])

    def test_owner_scan_replay_preserves_empty_projection(self):
        import importlib.util
        if not importlib.util.find_spec("pypdf"):
            self.skipTest("optional PDF reader")
        from integration.test_pdf import fixture
        from warpbeam.library import Library
        path = self.root / "scan.pdf"
        path.write_bytes(fixture(b""))
        lib = Library(self.home, "lab", None, self.root)
        preview, = lib.inbox.preview([(path, path.name)])
        item, = lib.inbox.confirm([preview["ticket"]])
        delta = history.export(self.home, "lab", self.base, self.delta)
        history.replay(self.base, self.delta, self.new, delta["sha256"])
        restored = Library(self.new, "lab", None, self.root).document(item["doc_id"])
        self.assertFalse(restored["passages"])
        self.assertEqual(restored["quality"], preview["quality"])

    def test_receipt_rollback_and_lost_ack(self):
        from unittest.mock import patch
        import sqlite3

        self.path.write_text("A later proposal for review.")
        item, = intake_queue.stage(self.home, "lab", [self.path], kind="note")["items"]
        intake_queue.decide(self.home, item["id"], "approve", item["plan"])
        with SourceStore(self.home).connect() as db:
            db.execute("""CREATE TRIGGER fail BEFORE INSERT ON source_history
                BEGIN SELECT RAISE(ABORT,'failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            publication.publish(self.home, item["id"])
        self.assertEqual(history.log(self.home, "lab")["position"], 0)
        with SourceStore(self.home).connect() as db:
            db.execute("DROP TRIGGER fail")
        with patch.object(intake_queue, "_event", side_effect=RuntimeError("lost ack")):
            with self.assertRaisesRegex(RuntimeError, "lost ack"):
                publication.publish(self.home, item["id"])
        result = publication.publish(self.home, item["id"])
        self.assertEqual(result["revision"], 2)
        self.assertEqual(history.log(self.home, "lab")["entries"], [dict(position=1, receipt=result)])
