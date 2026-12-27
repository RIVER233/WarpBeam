"""Only private synthetic recovery sets are used by these owner-side tests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import asdict, replace
import errno
import io
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, vault
from warpbeam_management import Catalog, CatalogError, Target
from warpbeam_management import maintenance as m
from warpbeam_management.recovery import Component, build, verify
from warpbeam_management.restic import Restic


class Maintenance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.cat = Catalog.create(self.base / "catalog.db")
        self.home = self.base / "live"
        self.root = self.base / "mirror"
        self.root.mkdir()
        self.bundle = self.base / "bundle"
        WarpBeam(self.home).ingest_text("lab", "one", 1, "no-payload-in-log")
        self.key = self.cat.register("library", host="local", role="development", kind="warpbeam",
                                     scope="lab", capabilities=["backup_all"])["id"]
        target = Target(self.home, "instance")
        self.cat.claim(self.key, target)
        data = self.base / "input"
        data.write_bytes(b"private-attachment")
        receipt = build(self.cat, self.key, target, self.bundle,
                        {"pdf": Component(data, "attachment", vault.digest(data))}, watermark=0)
        self.job = m.Job(self.key, str(self.home), "instance", str(self.bundle), receipt["pin"],
                         str(self.root), "worker", int(time.time())+600)

    def approve(self, job=None):
        job = job or self.job
        preview = m.plan(self.cat, job)
        return m.approve(self.cat, job, preview["digest"])["operation"]

    def test_approval_is_specific_and_single_use(self):
        preview = m.plan(self.cat, self.job)
        self.assertFalse(any(self.root.iterdir()))
        with self.assertRaisesRegex(CatalogError, "plan_changed"):
            m.approve(self.cat, replace(self.job, worker="other"), preview["digest"])
        op = self.approve()
        self.assertEqual(op, self.approve())
        for job in [replace(self.job, max_bytes=4096), replace(self.job, worker="other"),
                    replace(self.job, root=str(self.base)), replace(self.job, pin="0"*64)]:
            with self.assertRaisesRegex(CatalogError, "plan_changed"):
                m.apply(self.cat, job, op)
        self.assertEqual(m.apply(self.cat, self.job, op)["state"], "verified")
        verify(self.root / op / "verified", self.job.pin)
        with self.assertRaisesRegex(CatalogError, "already_claimed"):
            m.apply(self.cat, self.job, op)
        for marker in (str(self.base), "private-attachment", "no-payload-in-log"):
            self.assertNotIn(marker.encode(), self.cat.path.read_bytes())

    def test_verified_mirror_restic_roundtrip(self):
        op = self.approve()
        self.assertEqual(m.apply(self.cat, self.job, op)["state"], "verified")
        mirror = self.root / op / "verified"
        folder = self.base / "repo"
        folder.mkdir()
        repo = Restic(self.base / "input", folder, self.base / "input")
        snapshot = "a"*64

        def transport(cwd, action, *args):
            if action == "backup":
                self.assertEqual(cwd / args[-1], mirror)
                shutil.copytree(cwd / args[-1], folder / args[-1])
                return json.dumps(dict(message_type="summary", snapshot_id=snapshot))
            self.assertEqual(action, "restore")
            shutil.copytree(folder, args[-1], dirs_exist_ok=True)

        with patch.object(repo, "lookup", side_effect=[None, snapshot, snapshot, snapshot]), \
                patch.object(repo, "_run", transport):
            receipt = repo.store(mirror, self.job.pin, self.base)
            dest = self.base / "fetched"
            self.assertEqual(repo.fetch(receipt, dest), dest / "bundle")
            self.assertEqual(verify(dest / "bundle", self.job.pin), verify(self.bundle, self.job.pin))
            (folder / "bundle").mkdir()
            with self.assertRaisesRegex(CatalogError, "invalid_set"):
                repo.fetch(receipt, self.base / "extra")
            self.assertFalse((self.base / "extra").exists())

    def test_expired_before_and_during(self):
        op = self.approve()
        with patch.object(m.time, "time", return_value=self.job.expires):
            with self.assertRaisesRegex(CatalogError, "expired"):
                m.apply(self.cat, self.job, op)
        self.assertFalse(any(self.root.iterdir()))
        original = m._copy_file
        with patch.object(m.time, "time", return_value=time.time()) as clock:
            def expire(*args):
                original(*args)
                clock.return_value = self.job.expires
            with patch.object(m, "_copy_file", expire):
                result = m.apply(self.cat, self.job, op)
        self.assertEqual((result["state"], result["reason"]), ("rolled_back", "expired"))
        self.assertFalse((self.root / op / "verified").exists())

    def test_changed_set_and_destination_identity(self):
        op = self.approve()
        self.root.rename(self.base / "old")
        self.root.mkdir()
        with self.assertRaises(CatalogError):
            m.apply(self.cat, self.job, op)
        self.assertFalse(any(self.root.iterdir()))
        op = self.approve()
        (self.bundle / "parts/pdf").write_bytes(b"replacement")
        with self.assertRaises(CatalogError):
            m.apply(self.cat, self.job, op)
        self.assertFalse(any(self.root.iterdir()))

    def test_concurrent_jobs_and_late_worker(self):
        first = self.approve()
        other = replace(self.job, worker="second")
        second = self.approve(other)
        entered, release = threading.Event(), threading.Event()
        copy = m._copy_file

        def pause(*args):
            entered.set()
            self.assertTrue(release.wait(10))
            copy(*args)

        with patch.object(m, "_copy_file", pause), ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(m.apply, self.cat, self.job, first)
            try:
                self.assertTrue(entered.wait(10))
                with self.assertRaisesRegex(CatalogError, "conflict"):
                    m.apply(self.cat, other, second)
                with self.assertRaisesRegex(CatalogError, "already_claimed"):
                    m.apply(self.cat, self.job, first)
                self.assertEqual(m.reconcile(self.cat, self.job, first)["state"], "pending")
            finally:
                release.set()
            self.assertEqual(task.result()["state"], "verified")
        with self.assertRaises(CatalogError):
            m.apply(self.cat, other, second)
        self.assertEqual(list(self.root.iterdir()), [self.root / first])

    def test_lost_ack_requires_verified_destination(self):
        op = self.approve()
        with patch.object(m, "_finish", side_effect=SystemExit), self.assertRaises(SystemExit):
            m.apply(self.cat, self.job, op)
        cat = Catalog(self.cat.path)
        self.assertEqual(m.status(cat, op)["state"], "pending")
        with self.assertRaisesRegex(CatalogError, "already_claimed"):
            m.apply(cat, self.job, op)
        path = self.root / op / "verified/parts/pdf"
        path.rename(path.with_name("missing"))
        with self.assertRaises(CatalogError):
            m.reconcile(cat, self.job, op)
        self.assertEqual(m.status(cat, op)["state"], "pending")
        path.with_name("missing").rename(path)
        m.switch(cat, True)
        with patch.object(m.time, "time", return_value=self.job.expires+1):
            result = m.reconcile(cat, self.job, op)
        self.assertEqual((result["state"], result["reason"]), ("verified", "reconciled"))
        self.assertEqual(result, m.reconcile(cat, self.job, op))

    def test_unknown_is_not_retryable(self):
        op = self.approve()
        with patch.object(m, "_copy_file", side_effect=SystemExit), self.assertRaises(SystemExit):
            m.apply(self.cat, self.job, op)
        self.assertEqual(m.reconcile(self.cat, self.job, op)["state"], "pending")
        with self.assertRaisesRegex(CatalogError, "conflict"):
            self.approve()
        self.assertFalse((self.root / op / "verified").exists())

    def test_audit_failure_precedes_side_effect(self):
        op = self.approve()
        with self.cat._db(write=True) as db:
            db.execute("""CREATE TRIGGER no_audit BEFORE UPDATE ON mirror_job
                BEGIN SELECT RAISE(ABORT,'audit_full'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            m.apply(self.cat, self.job, op)
        self.assertFalse(any(self.root.iterdir()))
        self.assertEqual(m.status(self.cat, op)["state"], "approved")

    def test_budget_and_disk_full(self):
        with self.assertRaisesRegex(CatalogError, "size_budget"):
            self.approve(replace(self.job, max_bytes=1))
        op = self.approve()
        with patch.object(m, "space", side_effect=CatalogError("insufficient_space")):
            self.assertEqual(m.apply(self.cat, self.job, op)["state"], "blocked")
        self.assertFalse(any(self.root.iterdir()))
        op = self.approve()
        with patch.object(m, "_copy_file", side_effect=OSError(errno.ENOSPC, "private")):
            result = m.apply(self.cat, self.job, op)
        self.assertEqual((result["state"], result["reason"]), ("rolled_back", "disk_full"))
        self.assertTrue((self.root / op / "quarantine").is_dir())

    def test_rollback_failure_blocks_further_changes_and_keeps_old_copy(self):
        keep = self.approve()
        m.apply(self.cat, self.job, keep)
        op = self.approve()
        with patch.object(m, "_copy_file", side_effect=OSError(errno.ENOSPC, "full")), \
                patch.object(m, "_move", side_effect=PermissionError):
            result = m.apply(self.cat, self.job, op)
        self.assertEqual(result["state"], "rollback_failed")
        self.assertTrue((self.root / op / "stage").is_dir())
        self.assertFalse((self.root / op / "verified").exists())
        verify(self.root / keep / "verified", self.job.pin)
        with self.assertRaisesRegex(CatalogError, "conflict"):
            self.approve()

    def test_switch_survives_reopen_and_stale_approval(self):
        op = self.approve()
        m.switch(self.cat, True)
        cat = Catalog(self.cat.path)
        with self.assertRaisesRegex(CatalogError, "stopped"):
            m.apply(cat, self.job, op)
        m.switch(cat, False)
        with self.assertRaises(CatalogError):
            m.apply(cat, self.job, op)
        self.assertFalse(any(self.root.iterdir()))
        fresh = self.approve()
        original = m._copy_file

        def halt(*args):
            original(*args)
            m.switch(cat, True)

        with patch.object(m, "_copy_file", halt):
            result = m.apply(cat, self.job, fresh)
        self.assertEqual((result["state"], result["reason"]), ("rolled_back", "stopped"))

    def test_freeze_during_independent_verification(self):
        op = self.approve()
        original = m._verify

        def revoke(job, root, row):
            result = original(job, root, row)
            if root.name == "stage":
                self.cat.freeze(self.key)
            return result

        with patch.object(m, "_verify", revoke):
            result = m.apply(self.cat, self.job, op)
        self.assertEqual(result["state"], "rolled_back")
        self.assertFalse((self.root / op / "verified").exists())

    def test_approved_source_changes_after_staging(self):
        op = self.approve()
        original = m._verify

        def change(job, root, row):
            result = original(job, root, row)
            if root.name == "stage":
                (self.bundle / "parts/pdf").write_bytes(b"changed")
            return result

        with patch.object(m, "_verify", change):
            result = m.apply(self.cat, self.job, op)
        self.assertEqual(result["state"], "rolled_back")
        self.assertFalse((self.root / op / "verified").exists())

    def test_owner_cli(self):
        job = self.base / "job.json"
        job.write_text(json.dumps(asdict(self.job)))

        def call(action, *args):
            argv = ["warpbeam-maintenance", "--catalog", str(self.cat.path), action, "--job", str(job), *args]
            with patch("sys.argv", argv), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(m.main(), 0)
                return json.loads(out.getvalue())

        digest = call("plan")["digest"]
        op = call("approve", "--digest", digest)["operation"]
        self.assertEqual(call("apply", "--operation", op)["state"], "verified")
