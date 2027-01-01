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

from warpbeam import UnauthorizedError, ValidationError, WarpBeam, assets, memory, retrieval, vault
from warpbeam import document_quality, publication
from warpbeam.contracts import SourceError
from warpbeam.store import SourceStore
from warpbeam_management import Catalog, CatalogError, Target
from warpbeam_management.authority import advance
from warpbeam_management.drill import drill, rescue
from warpbeam_management.notebooks import export_notebook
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
        if "authority" not in options:
            path = Path(tempfile.mkdtemp(dir=self.root)) / "owner"
            advance(path, self.decisions, vault.digest(self.decisions), initialize=True)
            options["authority"] = path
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

    def test_previous_core_set_keeps_its_pin_and_quarantine(self):
        for version in ("0.2.0", "0.3.0rc1", "0.3.0rc2", "0.3.0", "0.3.1", "0.3.2", "0.4.0"):
            with patch("warpbeam_management.recovery.__version__", version):
                self.new_snapshot(version)
            self.assertEqual(verify(self.bundle, self.pin)[0]["version"], version)
            self.assertEqual(self.run_drill()["notebook_status"], "pending")
            manifest = self.bundle / "recovery.json"
            self.assertEqual(vault.digest(manifest), self.pin)
        meta = json.loads(manifest.read_bytes())
        for change in ({"version": "0.3.0rc0"}, {"version": "0.4.2"},
                       {"version": "0.1.0"}, {"schema": "recovery/2"}):
            manifest.write_text(json.dumps(dict(meta, **change)), encoding="utf8")
            with self.assertRaisesRegex(CatalogError, "pin_mismatch"):
                verify(self.bundle, self.pin)
            with self.assertRaisesRegex(CatalogError, "unsupported_set"):
                verify(self.bundle, vault.digest(manifest))

    def notebook_fixture(self, *, after=False):
        self.note_args = dict(documents=["keep"], memory="study")
        for name in ("other", "study"):
            grant = self.wb.grant("writer", "lab", documents=["keep"], memory=name, memory_write=True)
            with self.wb.reader(grant["token"]) as reader:
                for uid in ("N", "K"):
                    record = reader.pack_asset(dict(id=uid, items=[dict(ref=self.journal["approval"]["allow"])],
                        claims=[dict(id="fact", text="Approved", by="writer", requires=[0])]))
                    reader.save_memory(record)
                    if uid == "N":
                        link = reader.save_memory(reader.pack_asset(assets.revise(record)))["link"]
        if not after:
            self.new_snapshot()
        with self.wb.reader(grant["token"]) as reader:
            reader.withdraw_memory(**link)
        if after:
            self.new_snapshot()
        self.scope = memory.scope_pin(self.wb.home, grant["token"])
        section = export_notebook(self.cat, self.key, self.target, self.bundle, self.pin, self.scope)
        self.journal.update(schema="decisions/2", notebook=section)
        return section

    def check_notebook(self, parts):
        wb = WarpBeam(parts.parent / "library")
        for args in (dict(memory="other", documents=["keep"]), dict(memory="study"),
                     dict(self.note_args, memory_write=True)):
            with self.assertRaises(UnauthorizedError):
                wb.grant("check", "lab", **args)
        grant = wb.grant("check", "lab", **self.note_args)
        try:
            with WarpBeam(wb.home).reader(grant["token"]) as reader:
                self.assertEqual([i["id"] for i in reader.search_memory("")["items"]], ["K"])
                for revision in (None, 1, 2):
                    with self.assertRaisesRegex(ValidationError, "missing"):
                        reader.read_memory("N", revision=revision)
                self.assertEqual(reader.read_memory("K")["audit"]["status"], "current")
                self.assertTrue(reader.search("Approved")["results"])
            with SourceStore(wb.home, readonly=True).connect() as db:
                rows = db.execute("SELECT scope,withdrawn_by FROM memory_records WHERE id='N' AND revision=2")
                self.assertEqual({json.loads(s)[0]: bool(v) for s, v in rows}, {"study": True, "other": False})
        finally:
            wb.revoke(grant["id"])
        return True

    def test_notebook_replay_and_reopen(self):
        section = self.notebook_fixture()
        self.assertEqual(section["through"], 1)
        self.assertNotIn("Approved", json.dumps(section))
        for _ in range(2):
            outcome = self.run_drill(verify_parts=self.check_notebook)
            self.assertEqual((outcome["notebook_status"], outcome["notebook_through"]), ("scope_verified", 1))
            self.assertFalse(outcome["ready_for_service"])

    def test_notebook_withdrawal_already_in_snapshot(self):
        self.notebook_fixture(after=True)
        self.assertTrue(self.run_drill(verify_parts=self.check_notebook)["business_verified"])

    def test_legacy_documents_cannot_admit_notebooks(self):
        self.notebook_fixture()
        self.journal.pop("notebook")
        self.journal["schema"] = "decisions/1"

        def pending(parts):
            with self.assertRaises(UnauthorizedError):
                WarpBeam(parts.parent / "library").grant("check", "lab", **self.note_args)
            return True

        result = self.run_drill(verify_parts=pending)
        self.assertEqual(result["notebook_status"], "pending")
        self.assertTrue(result["grant_tested"])
        self.journal["schema"] = "decisions/2"
        with self.assertRaisesRegex(CatalogError, "wrong_notebook"):
            self.run_drill()

    def test_notebook_identity_gap_and_conflicts(self):
        section = self.notebook_fixture()
        event = section["events"][0]
        with patch.object(WarpBeam, "grant", side_effect=AssertionError):
            for obj, key, value, reason in (
                (section, "epoch", 3, "wrong_notebook"),
                (section, "pin", "0" * 64, "wrong_notebook"),
                (section, "scope", "0" * 64, "wrong_notebook"),
                (section, "through", 2, "notebook_gap"),
                (event, "seq", 2, "notebook_gap"),
                (event, "revision", 1, "notebook_revision_conflict"),
                (event, "sha256", "0" * 64, "notebook_revision_conflict"),
            ):
                with self.subTest(key=key), patch.dict(obj, {key: value}), self.assertRaisesRegex(CatalogError, reason):
                    self.run_drill()
            heads = iter([True, True, True, False])
            with self.assertRaisesRegex(CatalogError, "decisions_stale"):
                self.run_drill(head=lambda: vault.digest(self.decisions) if next(heads) else "")

    def test_notebook_checkpoint_rejects_rollback_and_fork(self):
        section = self.notebook_fixture()
        self.publish(initialize=True)
        self.journal["generation"] = 10
        with patch.dict(section, through=0, events=[]), self.assertRaisesRegex(CatalogError, "authority_rollback"):
            self.publish()
        with patch.dict(section["events"][0], id="K"), self.assertRaisesRegex(CatalogError, "authority_fork"):
            self.publish()
        with patch.dict(section, scope="0" * 64), patch.dict(section["events"][0], scope="0" * 64):
            with self.assertRaisesRegex(CatalogError, "wrong_decisions"):
                self.publish()

    def test_notebook_legacy_tombstone_and_missing_scope(self):
        self.notebook_fixture()
        with SourceStore(self.wb.home).connect() as db:
            db.execute("DROP TABLE memory_withdrawals")
        with self.assertRaisesRegex(CatalogError, "notebook_history_incomplete"):
            export_notebook(self.cat, self.key, self.target, self.bundle, self.pin, self.scope)
        with self.assertRaisesRegex(CatalogError, "notebook_missing"):
            export_notebook(self.cat, self.key, self.target, self.bundle, self.pin, "0" * 64)

    def test_cli_notebook_and_document_checkpoint_upgrade(self):
        section = self.notebook_fixture()
        with patch("sys.argv", ["warpbeam-recovery", "notebook", "--catalog", str(self.cat.path),
                                "--binding", self.key, "--home", str(self.target.path),
                                "--instance", self.target.instance, "--bundle", str(self.bundle),
                                "--pin", self.pin, "--scope-pin", self.scope]), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(), 0)
            self.assertEqual(json.loads(output.getvalue()), section)
        del self.journal["notebook"]
        self.journal["schema"] = "decisions/1"
        self.publish(initialize=True)
        with patch.dict(self.journal, schema="decisions/2", generation=10, notebook=section):
            self.publish()
            self.assertEqual(self.run_drill(authority=self.authority)["notebook_status"], "scope_verified")
        self.journal["generation"] = 11
        with self.assertRaisesRegex(CatalogError, "wrong_decisions"):
            self.publish()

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

    def publish(self, **flags):
        self.decisions.write_text(json.dumps(self.journal), encoding="utf8")
        self.authority = self.root / "owner"
        return advance(self.authority, self.decisions, vault.digest(self.decisions), **flags)

    def test_joint_rollback_and_same_position_fork(self):
        last = self.journal["events"].pop()
        self.journal["through"] = 8
        self.publish(initialize=True)
        self.journal["events"].append(last)
        self.journal["through"] = 9
        self.assertEqual(self.publish(), self.publish())
        with self.assertRaisesRegex(CatalogError, "authority_exists"):
            self.publish(initialize=True)
        with patch.object(WarpBeam, "grant", side_effect=AssertionError):
            self.journal["approval"]["agent"] = "replaced"
            with self.assertRaisesRegex(CatalogError, "authority_rollback"):
                self.publish()
            with self.assertRaisesRegex(CatalogError, "authority_mismatch"):
                self.run_drill(authority=self.authority)
            self.journal["events"].pop()
            self.journal["through"] = 8
            with self.assertRaisesRegex(CatalogError, "authority_rollback"):
                self.publish()
            with self.assertRaisesRegex(CatalogError, "authority_mismatch"):
                self.run_drill(authority=self.authority)
            self.assertFalse(self.run_drill(authority=None)["grant_tested"])

    def test_divergent_prefix_and_late_change(self):
        self.publish(initialize=True)
        grant = self.journal["events"][0]
        self.journal["generation"] = 10
        grant["grant"] += "x"
        with self.assertRaisesRegex(CatalogError, "authority_fork"):
            self.publish()
        grant["grant"] = grant["grant"][:-1]
        self.journal.pop("generation")

        def replace_checkpoint(parts):
            self.journal["generation"] = 10
            self.publish()
            self.journal.pop("generation")
            self.decisions.write_text(json.dumps(self.journal), encoding="utf8")
            return True

        with patch.object(WarpBeam, "grant", side_effect=AssertionError):
            with self.assertRaisesRegex(CatalogError, "authority_mismatch"):
                self.run_drill(authority=self.authority, verify_parts=replace_checkpoint)
            (self.root / "owner.pending").touch()
            with self.assertRaisesRegex(CatalogError, "authority_unavailable"):
                self.run_drill(authority=self.authority)

    def test_external_index_digest_and_inputs(self):
        (self.parts / "idx").unlink()
        with patch.object(WarpBeam, "grant", side_effect=AssertionError):
            with self.assertRaisesRegex(CatalogError, "index_mismatch"):
                self.run_drill(rebuild_index=lambda p, name: (p / name).write_bytes(b"evil"))
        result = self.run_drill(rebuild_index=lambda p, name: (p / name).write_bytes((p / "file").read_bytes()))
        self.assertEqual((result["rebuilt_indexes"], result["rebuild_required"]), (1, 0))
        self.assertFalse((self.parts / "idx").exists())

    def new_snapshot(self, name="other"):
        self.bundle = self.root / name
        self.pin = build(self.cat, self.key, self.target, self.bundle, self.rows, watermark=7)["pin"]
        self.journal["pin"] = self.pin

    def test_missing_domain_fts_rebuilt_after_withdrawal(self):
        tbl = retrieval._domain_table("lab")
        publication.manage(self.target.path, "lab")
        publication.manage(self.target.path, "lab", paused=True)
        with SourceStore(self.target.path).connect() as db:
            db.execute(f"DROP TABLE {tbl}")
            db.execute("DELETE FROM domain_meta WHERE domain=?", ("lab",))
        self.new_snapshot()
        publication.manage(self.target.path, "lab")

        def search(parts):
            store = SourceStore(parts.parent / "library", readonly=True)
            with store.connect() as db:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
                self.assertEqual(db.execute("SELECT epoch FROM import_domains WHERE domain='lab'").fetchone(), (None,))
            self.assertFalse(store.search("Expired", domain="lab")["results"])
            return store.search("Approved", domain="lab")["results"][0]["ref"] == self.journal["approval"]["allow"]

        outcome = self.run_drill(rebuild_fts=True, verify_parts=search)
        self.assertEqual(outcome["fts"], {"rebuilt": True, "passages": 2})
        with SourceStore(self.target.path).connect() as db:
            self.assertIsNone(retrieval._domain_fts_ready(db, "lab"))
            self.assertIsNotNone(db.execute("SELECT epoch FROM import_domains WHERE domain='lab'").fetchone()[0])

    def test_fts_accepts_pending_ocr_but_not_lost_passages(self):
        from warpbeam.library import Library
        from warpbeam_management.indexes import ensure_fts
        publication.manage(self.target.path, "lab")
        lib = Library(self.target.path, "lab", None, self.root)
        path = self.root / "scan.pdf"
        path.write_bytes(document_quality.sample().replace(b"WarpBeam 7319", b" " * 13))
        # Exercise the owner publication path even in the dependency-free install.
        with patch.object(document_quality, "inspect_pdf", return_value=([], document_quality.summarize(1, []))):
            preview, = lib.inbox.preview([(path, path.name)])
            scan, = lib.inbox.confirm([preview["ticket"]])
        self.assertEqual(preview["quality"]["status"], "pending_ocr")
        self.new_snapshot()
        self.assertEqual(self.run_drill(rebuild_fts=True)["fts"]["passages"], 2)
        with lib.store.connect() as db:
            db.execute("UPDATE indexed SET digest=(SELECT digest FROM indexed WHERE doc_id='keep') "
                       "WHERE doc_id=?", (scan["doc_id"],))
        with self.assertRaisesRegex(CatalogError, "index_mismatch"):
            ensure_fts(self.target.path, "lab")

    def test_partial_fts_cannot_pass(self):
        tbl = retrieval._domain_table("lab")
        with SourceStore(self.target.path).connect() as db:
            db.execute(f"DELETE FROM {tbl}")
        self.new_snapshot()
        with patch.object(WarpBeam, "grant", side_effect=AssertionError):
            with self.assertRaisesRegex(CatalogError, "index_mismatch"):
                self.run_drill(rebuild_fts=True)

    def test_rescue_uses_receipt_and_private_target(self):
        self.publish(initialize=True)
        repo = unittest.mock.Mock()
        repo.fetch.return_value = self.bundle
        receipt = dict(pin=self.pin)
        result = rescue(repo, receipt, authority=self.authority, decisions=self.decisions,
                        head=lambda: vault.digest(self.decisions), rebuild_fts=True)
        self.assertTrue(result["repository_checked"] and result["grant_tested"])
        self.assertFalse(result["fts"]["rebuilt"])
        repo.check.assert_called_once()
        repo.fetch.assert_called_once()
        self.assertFalse(repo.fetch.call_args.args[1].parent.exists())
        repo.check.side_effect = CatalogError("restic_failed")
        with self.assertRaisesRegex(CatalogError, "restic_failed"):
            rescue(repo, receipt)
        repo.fetch.assert_called_once()

    def test_cli_explicit_owner_initialization(self):
        authority, head = self.root / "checkpoint", self.root / "digest"
        self.decisions.write_text(json.dumps(self.journal), encoding="utf8")
        head.write_text(vault.digest(self.decisions), encoding="ascii")
        flags = ["--decisions", str(self.decisions), "--authority", str(authority), "--head", str(head)]

        def invoke(*args):
            with patch("sys.argv", ["warpbeam-recovery", *args, *flags]), redirect_stdout(io.StringIO()) as output:
                return main(), json.loads(output.getvalue())

        self.assertEqual(invoke("advance")[0], 2)
        self.assertFalse(authority.exists())
        self.assertEqual(invoke("advance", "--initialize"), (0, {"through": 9, "generation": 9}))
        status, result = invoke("drill", "--bundle", str(self.bundle), "--pin", self.pin, "--rebuild-fts")
        self.assertEqual(status, 0)
        self.assertTrue(result["grant_tested"])
        self.journal["domain"] = "other"
        self.decisions.write_text(json.dumps(self.journal), encoding="utf8")
        with self.assertRaisesRegex(CatalogError, "wrong_decisions"):
            advance(authority, self.decisions, vault.digest(self.decisions))

    def test_native_manifest_cannot_be_bypassed_by_rebuild(self):
        with SourceStore(self.target.path).connect() as db:
            db.execute(f"DROP TABLE {retrieval._domain_table('lab')}")
        with self.assertRaisesRegex(SourceError, "invalid_database"):
            self.new_snapshot()
        self.assertFalse(self.bundle.exists())
