"""P2 counterexamples. Only temporary local data, no restic installation required."""
from contextlib import closing, redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, vault
from warpbeam_management import Catalog, CatalogError, Target
from warpbeam_management.drill import drill
from warpbeam_management.recovery import Component, build, restore, verify
from warpbeam_management.restic import Restic
from warpbeam_management.recover import main


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cat = Catalog.create(self.root / "catalog")
        self.target = Target(self.root / "live", "instance1")
        self.wb = WarpBeam(self.target.path)
        self.wb.ingest_text("lab", "keep", 1, "Approved text.")
        self.old = self.wb.ingest_text("lab", "drop", 1, "Expired evidence.")
        self.wb.ingest_text("lab", "private", 1, "Confidential control.")
        self.grant = self.wb.grant("old", "lab")
        with self.wb.reader(self.grant["token"]) as reader:
            allow, deny = [reader.search(q)["results"][0]["ref"] for q in ("Approved", "Confidential")]
        self.key = self.cat.register("app", host="local", role="development", kind="warpbeam",
                                     scope="lab", capabilities=["backup_all"])["id"]
        self.cat.claim(self.key, self.target)
        self.bundle = self.root / "bundle"
        self.parts = self.bundle / "parts"
        self.rows = {}
        for name, kind in (("db", "sqlite"), ("file", "attachment"), ("idx", "rebuildable_index")):
            file = self.root / name
            if kind == "sqlite":
                with closing(sqlite3.connect(file)) as db:
                    db.execute("CREATE TABLE items(id INTEGER PRIMARY KEY)")
            else:
                file.write_bytes(b"test")
            self.rows[name] = Component(file, kind, vault.digest(file))
        receipt = build(self.cat, self.key, self.target, self.bundle, self.rows, watermark=7)
        self.pin = receipt["pin"]
        self.op = receipt["operation"]
        self.decisions = self.root / "current.json"
        self.journal = dict(schema="decisions/1", binding=self.key, epoch=1, domain="lab", pin=self.pin,
                            after=7, through=9, expires=int(time.time()) + 300, events=[
                                dict(action="revoke", seq=8, grant=self.grant["id"]),
                                dict(action="withdraw", seq=9, doc="drop", revision=2, sha256=self.old["sha256"])],
                            approval=dict(agent="new", allow=allow, deny=deny))

    def run_drill(self, **options):
        self.decisions.write_text(json.dumps(self.journal), encoding="utf8")
        options.setdefault("head", lambda: vault.digest(self.decisions))
        return drill(self.bundle, self.pin, decisions=self.decisions, old_token=self.grant["token"], **options)

    def test_authorization_rebuilt_and_replay_isolated(self):
        result = self.run_drill(verify_parts=lambda p: (p / "file").read_bytes() == b"test")
        self.assertEqual((result["through"], result["withdrawals"], result["revoked_agents"]), (9, 1, 1))
        self.assertTrue(result["old_token_checked"] and result["grant_tested"] and result["business_verified"])
        self.assertFalse(result["ready_for_service"])
        with self.wb.reader(self.grant["token"]) as reader:
            self.assertEqual(len(reader.search("Expired")["results"]), 1)
        self.assertEqual(self.run_drill()["state"], "isolated_checks_passed")

    def test_missing_required_even_when_native_passes(self):
        (self.parts / "file").unlink()
        self.assertTrue(vault.verify(self.bundle / "native")["verified"])
        target = self.root / "attempt"
        with self.assertRaisesRegex(CatalogError, "missing_required"):
            restore(self.bundle, self.pin, target)
        self.assertFalse(target.exists())

    def test_missing_index_cannot_pass(self):
        (self.parts / "idx").unlink()
        result = self.run_drill()
        self.assertEqual(result["reason"], "rebuild_required")
        self.assertFalse(result["grant_tested"])

    def test_damage_extra_and_manifest_replacement(self):
        file = self.parts / "db"
        file.write_bytes(b"wrong")
        with self.assertRaisesRegex(CatalogError, "component_changed"):
            verify(self.bundle, self.pin)
        (self.parts / "extra").touch()
        with self.assertRaisesRegex(CatalogError, "unexpected_component"):
            verify(self.bundle, self.pin)
        (self.bundle / "recovery.json").write_text("{}")
        with self.assertRaisesRegex(CatalogError, "pin_mismatch"):
            verify(self.bundle, self.pin)

    def test_scope_space_and_destination(self):
        with self.assertRaisesRegex(CatalogError, "new_destination_required"):
            restore(self.bundle, self.pin, self.target.path)
        with patch("warpbeam_management.recovery.shutil.disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaisesRegex(CatalogError, "insufficient_space"):
                restore(self.bundle, self.pin, self.root / "full")
        self.cat.freeze(self.key)
        key = self.cat.register("app", host="local", role="development", kind="warpbeam",
                                scope="lab", capabilities=["review"])["id"]
        self.cat.claim(key, self.target)
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            build(self.cat, key, self.target, self.root / "other", self.rows, watermark=7)

    def test_no_authority_no_access(self):
        with patch.object(WarpBeam, "grant", side_effect=AssertionError):
            self.assertEqual(drill(self.bundle, self.pin)["state"], "quarantined")
            with self.assertRaisesRegex(CatalogError, "pin_mismatch"):
                self.run_drill(head=lambda: "0" * 64)
            with self.assertRaisesRegex(CatalogError, "business_check_failed"):
                self.run_drill(verify_parts=lambda p: False)
            self.journal["events"].pop()
            with self.assertRaisesRegex(CatalogError, "decision_gap"):
                self.run_drill()

    def test_authority_changes_before_grant(self):
        heads = iter([True, True, False])
        with patch.object(WarpBeam, "grant", side_effect=AssertionError):
            with self.assertRaisesRegex(CatalogError, "decisions_stale"):
                self.run_drill(head=lambda: vault.digest(self.decisions) if next(heads) else "")

    def test_revoked_identity_and_stale_target_denied(self):
        self.journal["approval"]["agent"] = "old"
        with self.assertRaisesRegex(CatalogError, "approval_conflict"):
            self.run_drill()
        self.journal["epoch"] = 2
        with self.assertRaisesRegex(CatalogError, "wrong_decisions"):
            self.run_drill()
        self.journal["epoch"] = 1
        self.journal["events"][1]["sha256"] = "0" * 64
        with self.assertRaisesRegex(CatalogError, "withdrawal_conflict"):
            self.run_drill()

    def test_incomplete_or_lost_ack_never_retries(self):
        folder = self.root / "repo"
        folder.mkdir()
        repo = Restic(self.rows["file"].path, folder, self.rows["idx"].path)
        with patch.object(repo, "lookup", return_value=None), patch("subprocess.run") as run:
            run.return_value.returncode = 3
            with self.assertRaisesRegex(CatalogError, "incomplete_snapshot"):
                repo.store(self.bundle, self.pin, self.root)
            with self.assertRaisesRegex(CatalogError, "operation_exists"):
                repo.store(self.bundle, self.pin, self.root)
            self.assertEqual(run.call_count, 1)
            self.assertFalse((self.root / self.op / "receipt.json").exists())
        with patch.object(repo, "_run", return_value=b'[{},{}]'):
            with self.assertRaisesRegex(CatalogError, "ambiguous_snapshot"):
                repo.lookup(self.op)

    def test_declared_component_swap(self):
        self.rows["file"].path.write_text("changed")
        other = self.root / "new"
        with self.assertRaisesRegex(CatalogError, "component_changed"):
            build(self.cat, self.key, self.target, other, self.rows, watermark=7)
        self.assertFalse(other.exists())

    def test_cli_reports_all_missing_parts(self):
        def invoke():
            with patch("sys.argv", ["warpbeam-recovery", "verify", "--bundle", str(self.bundle),
                                    "--pin", self.pin]), redirect_stdout(io.StringIO()) as output:
                return main(), json.loads(output.getvalue())

        status, report = invoke()
        self.assertEqual((status, report["batch_status"]), (0, "unknown"))
        (self.parts / "idx").unlink()
        status, report = invoke()
        self.assertEqual((status, report["rebuild"]), (5, ["idx"]))
        for name in ("file", "db"):
            (self.parts / name).unlink()
        self.assertEqual(invoke(), (2, dict(error="missing_required", missing=["db", "file"])))

    def test_mixed_batches_and_sidecars_rejected(self):
        self.rows["db"] = replace(self.rows["db"], batch="older")
        with self.assertRaisesRegex(CatalogError, "batch_conflict"):
            build(self.cat, self.key, self.target, self.root / "mix", self.rows, watermark=7, batch="newer")
        (self.root / "db-wal").touch()
        with self.assertRaisesRegex(CatalogError, "not_frozen"):
            build(self.cat, self.key, self.target, self.root / "hot", self.rows, watermark=7)

    def test_unknown_backup_and_failed_fetch(self):
        folder = self.root / "repo"
        folder.mkdir()
        repo = Restic(self.rows["file"].path, folder, self.rows["idx"].path)
        with patch.object(repo, "lookup", return_value=None), patch("subprocess.run") as run:
            run.side_effect = subprocess.TimeoutExpired("restic", 300)
            with self.assertRaisesRegex(CatalogError, "restic_unknown"):
                repo.store(self.bundle, self.pin, self.root)
            with self.assertRaisesRegex(CatalogError, "operation_exists"):
                repo.store(self.bundle, self.pin, self.root)
            self.assertEqual(run.call_count, 1)
            self.assertFalse((self.root / self.op / "receipt.json").exists())
        dest = self.root / "download"
        receipt = dict(operation=self.op, snapshot="0" * 64, size=100, pin=self.pin)
        with patch.object(repo, "lookup", return_value=receipt["snapshot"]), patch.object(repo, "_run"):
            with self.assertRaisesRegex(CatalogError, "invalid_set"):
                repo.fetch(receipt, dest)
        self.assertFalse(dest.exists())

    def test_expired_or_withdrawn_approval_denied(self):
        with patch.object(WarpBeam, "grant", side_effect=AssertionError):
            self.journal["expires"] = 0
            with self.assertRaisesRegex(CatalogError, "decisions_stale"):
                self.run_drill()
            self.journal["expires"] = int(time.time()) + 300
            with self.wb.reader(self.grant["token"]) as reader:
                self.journal["approval"]["allow"] = reader.search("Expired")["results"][0]["ref"]
            with self.assertRaisesRegex(CatalogError, "approval_conflict"):
                self.run_drill()
