import tempfile
import unittest
from pathlib import Path

from warpbeam import intake_queue, publication, vault, services_config, access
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
        with self.assertRaisesRegex(SourceError,"new_destination_required"):
            vault.transfer(self.home,"restore",self.backup)

    def test_invalid_snapshot_never_published(self):
        vault.transfer(self.home,"backup",self.backup)
        with (self.backup/"sources.sqlite").open("ab") as stream:
            stream.write(b"broken")
        with self.assertRaisesRegex(SourceError,"backup_digest_mismatch"):
            vault.transfer(self.new,"restore",self.backup)
        self.assertFalse(self.new.exists())

    def test_incremental(self):
        moved=self.file.rename(self.folder/"b.txt")
        def scan():
            return vault.sync(self.home,"demo",self.folder,True)
        self.assertEqual(scan()["items"][0]["state"],"moved")
        self.assertEqual(scan()["items"][0]["state"],"unchanged")
        moved.write_text("This revision should require approval.")
        item=scan()["items"][0]
        self.assertEqual(item["doc"],self.receipt["doc_id"])
        self.assertEqual(scan()["items"][0]["id"],item["id"])
        intake_queue.decide(self.home,item["id"],"approve",item["plan"])
        self.assertEqual(publication.publish(self.home,item["id"])["revision"],2)
        moved.unlink()
        self.assertEqual(scan()["missing"],[item["doc"]])
        self.assertEqual(SourceStore(self.home).status("demo",item["doc"])["revision"],2)
