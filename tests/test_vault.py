import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from warpbeam import intake, intake_queue, publication, vault, services_config, access
from warpbeam.store import SourceStore
from warpbeam.contracts import SourceError


class Vault(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.home=self.root/"old"
        self.backup=self.root/"copy"
        self.new=self.root/"new"
        self.folder=self.root/"files"
        self.folder.mkdir()
        publication.manage(self.home,"demo")
        self.file=self.folder/"a.txt"
        self.file.write_text("A test source for offline backup.")
        item,=intake_queue.stage(self.home,"demo",[self.file],kind="note")["items"]
        intake_queue.decide(self.home,item["id"],"approve",item["plan"])
        self.receipt=publication.publish(self.home,item["id"])

    def test_backup_grants_and_overwrite(self):
        services_config.save_parser_config(self.home,dict(provider="mineru",api_key="secret-marker"))
        access.grant(self.home,"agent","demo","reader",[],3600,[self.receipt["doc_id"]])
        vault.transfer(self.home,"backup",self.backup)
        self.assertNotIn("secret-marker",(self.backup/"services.json").read_text())
        vault.transfer(self.new,"restore",self.backup)
        for path,expected in ((self.new,1),(self.home,0)):
            with SourceStore(path).connect() as db:
                self.assertEqual(db.execute("SELECT revoked FROM grants").fetchone()[0],expected)
        with SourceStore(self.new, readonly=True).connect() as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM heads").fetchall()
            self.assertEqual(reader.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            publication.manage(self.new, "demo", paused=True)
        self.assertTrue(vault.verify(self.backup)["verified"])
        with self.assertRaisesRegex(SourceError,"new_destination_required"):
            vault.transfer(self.home,"restore",self.backup)

    def test_invalid_snapshot_never_published(self):
        vault.transfer(self.home,"backup",self.backup)
        with (self.backup/"sources.sqlite").open("ab") as stream:
            stream.write(b"broken")
        with self.assertRaisesRegex(SourceError,"backup_digest_mismatch"):
            vault.transfer(self.new,"restore",self.backup)
        self.assertFalse(self.new.exists())

    def test_stale_selection_cannot_record_moves(self):
        self.file.rename(self.folder/"moved.txt")
        note = self.folder/"note.md"
        note.write_text("New source.")

        def scan():
            return vault.sync(self.home, "demo", self.folder, False)["items"]

        moved, new = scan()
        self.assertEqual(moved["state"], "moved")
        for selection in (None, [moved, new]):
            with self.assertRaisesRegex(SourceError, "move_confirmation_required"):
                vault.sync(self.home, "demo", self.folder, True, selection=selection)
            self.assertEqual(len(intake_queue.listing(self.home)), 1)
            self.assertEqual(scan(), [moved, new])
        note.write_text("New source!")
        with self.assertRaisesRegex(SourceError, "conflict"):
            vault.sync(self.home, "demo", self.folder, True, selection=[moved, new], confirm_moves=True)
        self.assertEqual(len(intake_queue.listing(self.home)), 1)
        self.assertEqual(scan()[0], moved)
        vault.sync(self.home, "demo", self.folder, True, selection=scan()[1:])
        self.assertEqual(scan()[0], moved)
        vault.sync(self.home, "demo", self.folder, True, selection=[moved], confirm_moves=True)
        self.assertEqual(scan()[0]["state"], "unchanged")

    def test_concurrent_claim_aborts_both_moves(self):
        def publish(path, key):
            item, = intake_queue.stage(self.home, "demo", [path], kind="note", key=key)["items"]
            intake_queue.decide(self.home, item["id"], "approve", item["plan"])
            publication.publish(self.home, item["id"])

        other = self.folder / "b.txt"
        other.write_text("Second original.")
        publish(other, "second")
        self.file.rename(self.folder / "x.txt")
        other.rename(self.folder / "y.txt")
        selection = vault.sync(self.home, "demo", self.folder, False)["items"]
        claim = self.root / "y.txt"
        claim.write_text("Independent owner import.")
        read = intake.read_file

        def interleave(path):
            if path.samefile(self.folder / "y.txt"):
                publish(claim, "third")
            return read(path)

        with patch.object(intake, "read_file", interleave), self.assertRaisesRegex(SourceError, "conflict"):
            vault.sync(self.home, "demo", self.folder, True, selection=selection, confirm_moves=True)
        store = SourceStore(self.home, readonly=True)
        self.assertEqual(store.status("demo", "third")["revision"], 1)
        with store.connect() as db:
            for row in selection:
                self.assertFalse(intake.location(db, "demo", row["doc"]))
        first, second = vault.sync(self.home, "demo", self.folder, False)["items"]
        self.assertEqual((first["state"], second["state"]), ("moved", "ambiguous"))

    def test_unreadable_original_and_duplicate(self):
        (self.folder/"copy.txt").write_bytes(self.file.read_bytes())
        with self.file.open("wb") as stream:
            stream.truncate(32*1024*1024+1)
        (self.folder/"safe.md").write_text("Independent study.")
        result = vault.sync(self.home, "demo", self.folder, False)
        bad, copy, good = result["items"]
        self.assertEqual(bad, dict(file="a.txt", state="unreadable", reason="object_too_large"))
        self.assertEqual(result["missing"], [])
        with self.assertRaisesRegex(SourceError, "object_too_large"):
            vault.sync(self.home, "demo", self.folder, True)
        with self.assertRaisesRegex(SourceError, "ambiguous_file"):
            vault.sync(self.home, "demo", self.folder, True, selection=[copy])
        row, = vault.sync(self.home, "demo", self.folder, True, selection=[good])["items"]
        self.assertEqual(row["status"], "ready")

    def test_move_invalidates_both_pending_paths(self):
        def stage():
            rows = vault.sync(self.home, "demo", self.folder, False)["items"]
            return vault.sync(self.home, "demo", self.folder, True, selection=rows, confirm_moves=True)["items"]

        store = SourceStore(self.home)
        ref = store.search("offline")["results"][0]["ref"]
        original = self.file.read_bytes()
        target = self.folder / "b.txt"
        self.file.write_text("Revised draft")
        target.write_text("Separate draft")
        update, create = stage()
        self.assertEqual((update["state"], create["state"]), ("changed", "new"))
        self.file.unlink()
        target.write_bytes(original)
        self.assertEqual(stage()[0]["state"], "moved")
        self.file.write_text("Revised draft")
        target.write_text("Separate draft")
        for row in (update, create):
            intake_queue.decide(self.home, row["id"], "approve", row["plan"])
            with self.assertRaisesRegex(SourceError, "conflict"):
                publication.publish(self.home, row["id"])
        self.assertEqual(store.resolve(ref)["status"], "ok")
        self.assertFalse(store.search("draft")["results"])

    def test_nested_binding_survives_review_and_cli_update(self):
        (self.folder / "project").mkdir()
        path = self.folder / "project/note.txt"
        path.write_text("Shared note.")
        _, pending = vault.sync(self.home, "demo", self.folder, True)["items"]
        alternate = self.folder / "PROJECT/NOTE.TXT"
        if alternate.is_file():
            path = alternate
        pending = intake_queue.revise(self.home, pending["id"], pending["plan"],
                                      file=path, title="Shared note.", reason="confirmed title")
        self.assertTrue(pending["report"]["inbox"])
        intake_queue.decide(self.home, pending["id"], "approve", pending["plan"])
        doc = publication.publish(self.home, pending["id"])["doc_id"]
        path.write_text("Second draft.")
        update, = intake_queue.stage(self.home, "demo", [path], kind="note", key=doc)["items"]
        intake_queue.decide(self.home, update["id"], "approve", update["plan"])
        publication.publish(self.home, update["id"])
        _, live = vault.sync(self.home, "demo", self.folder, False)["items"]
        self.assertEqual((live["doc"], live["state"]), (doc, "unchanged"))

    def test_owner_claims_new_path(self):
        (self.folder / "project").mkdir()
        for name, state in (("note.txt", "changed"), ("project/copy.txt", "moved")):
            path = self.folder / name
            path.write_text(name)
            pending = vault.sync(self.home, "demo", self.folder, True)["items"][-1]
            if state == "changed":
                path.write_text("Owner revision.")
            alternate = path.with_name(path.name.upper())
            source = alternate if alternate.is_file() else path
            owner, = intake_queue.stage(self.home, "demo", [source], kind="note", key=path.stem)["items"]
            for row in (owner, pending):
                intake_queue.decide(self.home, row["id"], "approve", row["plan"])
            publication.publish(self.home, owner["id"])
            path.write_text(name)
            with self.assertRaisesRegex(SourceError, "conflict"):
                publication.publish(self.home, pending["id"])
            live = vault.sync(self.home, "demo", self.folder, False)["items"][-1]
            self.assertEqual((live["state"], live["doc"]), (state, path.stem))

    def test_pdf_selection_preserves_unindexed_last_page(self):
        from integration.test_pdf import fixture
        from warpbeam.library import Library

        paper = fixture(b"First page text").replace(b"[3 0 R 4 0 R]", b"[4 0 R 3 0 R]")
        (self.folder / "paper.pdf").write_bytes(paper)
        (self.folder / "scan.pdf").write_bytes(fixture(b""))
        rows = vault.sync(self.home, "demo", self.folder, False)["items"]
        item, scan = vault.sync(self.home, "demo", self.folder, True, selection=rows[1:])["items"]
        if importlib.util.find_spec("pypdf") is None:
            for row in (item, scan):
                self.assertEqual((row["status"], row["reasons"]), ("blocked", ["pdf_unavailable"]))
            return
        self.assertEqual(scan["reasons"], ["no_searchable_text"])
        self.assertIn("no_text", item["warnings"])
        self.assertEqual(item["quality"], dict(status="mixed", count=2, covered=1, ocr=[2]))
        intake_queue.decide(self.home, item["id"], "approve", item["plan"])
        publication.publish(self.home, item["id"])
        doc = Library(self.home, "demo", None, self.root).document(item["doc"])
        self.assertEqual((doc["page_count"], doc["quality"]["ocr"]), (2, [2]))

    def test_incremental(self):
        (self.folder / "sub").mkdir()
        moved=self.file.rename(self.folder/"sub/b.txt")
        # Legacy data cannot be adopted by whichever profile scans first.
        with self.assertRaisesRegex(SourceError, "explicit_directory_required"):
            vault.sync(self.home, "demo", self.folder, False, owner=False)
        self.assertFalse((self.home / "agent-local.sqlite").exists())
        def scan():
            return vault.sync(self.home,"demo",self.folder,True,confirm_moves=True)
        self.assertEqual(scan()["items"][0]["state"],"moved")
        self.assertEqual(scan()["items"][0]["state"],"unchanged")
        moved.write_text("This revision should require approval.")
        item=scan()["items"][0]
        self.assertEqual(item["doc"],self.receipt["doc_id"])
        self.assertEqual(scan()["items"][0]["id"],item["id"])
        intake_queue.decide(self.home,item["id"],"approve",item["plan"])
        self.assertEqual(publication.publish(self.home,item["id"])["revision"],2)
        moved.write_text("Approved with the owner CLI.")
        row, = intake_queue.stage(self.home, "demo", [moved], kind="note", key=item["doc"])["items"]
        intake_queue.decide(self.home, row["id"], "approve", row["plan"])
        self.assertEqual(publication.publish(self.home, row["id"])["revision"], 3)
        self.assertEqual(scan()["items"][0]["state"], "unchanged")
        moved.unlink()
        self.assertEqual(scan()["missing"],[item["doc"]])
        self.assertEqual(SourceStore(self.home).status("demo",item["doc"])["revision"],3)
