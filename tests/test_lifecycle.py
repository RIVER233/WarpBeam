import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from warpbeam import access, clients, maintenance, parse_usage, vault
from warpbeam.cli import parser, run
from warpbeam.contracts import SourceError
from warpbeam.store import SourceStore


class Lifecycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root/"lib"
        probe = patch.object(clients, "probe", return_value=dict(
            ok=True, tools=["describe","read","resolve","search","evidence_paths","list_documents","audit_report",*maintenance.TOOLS],
            server_version="test"))
        probe.start()
        self.addCleanup(probe.stop)

    def agent(self,*params):
        return run(parser().parse_args(["--home",str(self.home),"agent",*params]))[0]

    def test_reuse_expiry_rotation_and_config(self):
        config = self.root/"config.toml"
        config.write_text('unrelated = "keep"\n')
        args = ("setup","codex","--codex-config",str(config))
        first = self.agent(*args)
        self.assertFalse(first["graph"])
        self.assertNotIn("--graph",first["stdio"]["args"])
        with self.assertRaisesRegex(SourceError,"setup_scope_changed"):
            self.agent(*args,"--graph")
        second = self.agent(*args)
        self.assertTrue(second["reused"])
        self.assertEqual(first["profile"],second["profile"])
        self.assertEqual(len(access.listings(self.home)),1)
        self.assertEqual(parse_usage.inventory(self.home,"mineru")["page_limit"],0)
        parse_usage.set_limits(self.home,"mineru",3,19)
        with self.assertRaisesRegex(SourceError,"setup_scope_changed"):
            self.agent(*args,"--role","library")
        with access.owner(self.home) as db:
            db.execute("UPDATE grants SET expires=0")
        with self.assertRaisesRegex(SourceError,"profile_inactive"):
            self.agent(*args)
        rotated = self.agent(*args,"--rotate","--graph")
        self.assertTrue(rotated["graph"])
        self.assertIn("--graph",rotated["stdio"]["args"])
        with self.assertRaisesRegex(SourceError,"setup_scope_changed"):
            self.agent(*args)
        self.assertNotEqual(rotated["profile"],first["profile"])
        self.assertEqual(rotated["server"],first["server"])
        self.assertEqual(self.agent("check",rotated["profile"])["server"],rotated["server"])
        data = tomllib.loads(config.read_text())
        self.assertEqual(data["unrelated"],"keep")
        self.assertEqual(data["mcp_servers"],{first["server"]:rotated["stdio"]})
        self.assertEqual(parse_usage.inventory(self.home,"mineru")["page_limit"],19)

    def test_review_capability_cannot_be_added_by_reusing_binding(self):
        with patch.object(clients, "probe", return_value=dict(
                ok=True, tools=["describe","read","resolve","search","evidence_paths","list_documents","audit_report",
                                "library_findings","library_review",*maintenance.TOOLS], server_version="test")):
            args = ("setup", "curator")
            first = self.agent(*args)
            with self.assertRaisesRegex(SourceError, "setup_scope_changed"):
                self.agent(*args, "--role", "reviewer")
            second = self.agent(*args, "--role", "reviewer", "--rotate")
            self.assertNotEqual(first["profile"], second["profile"])
            self.assertTrue(self.agent(*args, "--role", "reviewer")["reused"])
            with self.assertRaises(SourceError):
                clients.load(self.home, first["profile"])

    def test_import_only_and_idempotent_receipt(self):
        profile = self.agent("setup","editor","--role","imports")
        key = profile["profile"]
        token = clients.load(self.home,key)
        def call(name,**args):
            return maintenance.call(self.home,token,key,"library_"+name,args)
        for op in ("backup","restore","status","health","limit","grant_reader"):
            with self.assertRaisesRegex(SourceError,"denied"):
                call(op)
        (Path(profile["folder"])/"control.txt").write_text("Test for repeated publication.")
        row, = call("sync",stage=True)["items"]
        params = dict(id=row["id"],plan=row["plan"],confirm=True)
        receipt = call("publish",**params)
        self.assertEqual(receipt,call("publish",**params))
        with self.assertRaisesRegex(SourceError,"conflict"):
            call("publish",**dict(params,plan="wrong"))
        with SourceStore(self.home).connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM import_receipts").fetchone()[0],1)
        self.agent("disconnect", key)
        other = self.root / "other"
        other.mkdir()
        (other/"control.txt").write_text("Unrelated document with the same relative path.")
        with self.assertRaisesRegex(SourceError, "inbox_root_conflict"):
            self.agent("setup", "second", "--role", "imports", "--folder", str(other))
        with self.assertRaisesRegex(SourceError, "inbox_root_conflict"):
            vault.sync(self.home, "papers", other, True)
        self.assertEqual(SourceStore(self.home).status("papers",row["doc"])["revision"],1)
        self.assertTrue(self.agent("health")["ok"])
        with (self.home/vault.QUEUE).open("r+b") as f:
            f.write(b"damaged header")
        result,code=run(parser().parse_args(["--home",str(self.home),"agent","health"]))
        self.assertFalse(result["ok"])
        self.assertNotEqual(code,0)

    def test_profile_pruning(self):
        key = self.agent("setup","editor","--role","imports")["profile"]
        kept = self.agent("setup","other")["profile"]
        access.revoke(self.home,key)
        self.assertEqual(self.agent("prune-profiles"),dict(eligible_files=2,removed_files=0))
        self.assertTrue(clients.secret(self.home,key).exists())
        self.assertEqual(self.agent("prune-profiles","--apply")["removed_files"],2)
        self.assertFalse(clients.secret(self.home,key).exists())
        self.assertTrue(clients.load(self.home,kept))
        self.assertEqual(len(access.listings(self.home)),2)

    def test_restore_and_health(self):
        args = ("setup","codex","--role","library")
        result = self.agent(*args)
        key = result["profile"]
        token = clients.load(self.home,key)
        def call(name):
            return maintenance.call(self.home,token,key,"library_"+name,{})
        sid = call("backup")["snapshot"]
        archive = Path(result["backups"])/sid
        self.assertTrue(call("health")["ok"])
        prior = self.home
        self.home = self.root/"restored"
        restored = self.agent(*args,"--restore",str(archive))
        self.assertTrue(self.agent(*args,"--restore",str(archive))["reused"])
        self.assertNotEqual(key,restored["profile"])
        self.home = prior
        with (archive/vault.DB).open("ab") as f:
            f.write(b"damaged")
        self.assertFalse(call("health")["ok"])
        self.assertTrue(self.agent("health")["ok"])
