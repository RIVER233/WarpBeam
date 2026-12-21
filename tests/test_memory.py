"""Exercise scoped memory between independent sessions using synthetic sources."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import ConflictError, UnauthorizedError, ValidationError, WarpBeam, assets, inplace, mcp, vault
from warpbeam.service import Service


class Memory(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wb = WarpBeam(self.root / "library")
        self.wb.ingest_text("lab", "rule", 1, "Limit 5 ms")
        self.wb.ingest_text("lab", "test", 1, "Observed 4 ms")
        self.grant = self.wb.grant("first", "lab", documents=["rule", "test"], memory="study", memory_write=True)
        self.reader = self.wb.reader(self.grant["token"])
        self.record = self.reader.pack_asset(dict(
            id="fit", items=[dict(ref=self.reader.search(q)["results"][0]["ref"]) for q in ("Limit", "Observed")],
            claims=[dict(id="rule", text="Five", unit="ms", by="lab", requires=[0]),
                    dict(id="fit", text="Within range", condition="常温", by="lab", requires=[1], depends_on=["rule"]),
                    dict(id="doubt", text="Only one trial", by="peer", requires=[1], opposes="fit")]))

    def session(self, token):
        session = mcp.Session(Service(self.wb.home), token, discovery=True)
        session.phase = "ready"

        def call(name=None, **args):
            result = session.dispatch(dict(id=1, jsonrpc="2.0", method="tools/call" if name else "tools/list",
                                           params=dict(name=name, arguments=args) if name else {}))["result"]
            return result["structuredContent"] if name else [t["name"] for t in result["tools"]]
        return call

    def test_new_grant_scope_and_changed_source(self):
        call = self.session(self.grant["token"])
        self.assertIn("save_memory", call())
        saved = call("save_memory", asset=self.record)
        self.assertEqual(saved["status"], "saved")
        self.assertEqual(self.reader.save_memory(self.record)["status"], "duplicate")
        self.wb.revoke(self.grant["id"])
        self.assertEqual(call("read_memory", id="fit")["error"], "unauthorized")
        for docs, name in [(["test"], "study"), (None, "study"), (["rule", "test"], "other")]:
            token = self.wb.grant("second", "lab", documents=docs, memory=name)["token"]
            restricted = self.session(token)
            self.assertEqual(restricted("search_memory", query="")["items"], [])
            self.assertEqual(restricted("read_memory", id="fit")["error"], "missing")
        token = self.wb.grant("peer", "lab", documents=["test", "rule"], memory="study")["token"]
        peer = self.session(token)
        self.assertNotIn("save_memory", peer())
        self.assertEqual(peer("save_memory", asset=self.record)["error"], "denied")
        self.assertEqual(peer("search_memory", query="常温")["items"], [saved["link"]])
        self.assertEqual(peer("read_memory", id="fit")["asset"], self.record)
        self.wb.ingest_text("lab", "rule", 2, "Replacement")
        changed = peer("read_memory", id="fit")
        self.assertNotIn("asset", changed)
        self.assertNotIn("Replacement", str(changed))
        self.assertEqual(changed["audit"]["current"], [1])
        self.assertEqual(changed["current_items"], [dict(index=1, item=self.record["items"][1])])
        self.assertEqual([x["id"] for x in changed["audit"]["review"]], ["rule", "fit"])

    def test_revision_conflict_history_and_withdrawal(self):
        first = self.reader.save_memory(self.record)["link"]
        draft = assets.revise(self.record)
        draft["claims"][1]["condition"] = "new condition"
        second = self.reader.save_memory(self.reader.pack_asset(draft))["link"]
        self.assertFalse(self.reader.read_memory("fit", revision=1)["latest"])
        self.assertEqual(self.reader.search_memory("NEW")["items"], [second])
        draft["claims"][1]["text"] = "different"
        with self.assertRaises(ConflictError):
            self.reader.save_memory(self.reader.pack_asset(draft))
        with self.assertRaises(ConflictError):
            self.reader.withdraw_memory(**first)
        for _ in range(2):
            self.assertEqual(self.reader.withdraw_memory(**second)["status"], "withdrawn")
        self.assertFalse(self.reader.search_memory("")["items"])
        with self.assertRaisesRegex(ValidationError, "missing"):
            self.reader.read_memory("fit", revision=1)
        with self.assertRaises(ConflictError):
            self.reader.save_memory(self.record)

    def test_restore_requires_fresh_memory_permission(self):
        self.reader.save_memory(self.record)
        self.reader.save_memory(self.reader.pack_asset(assets.revise(self.record)))
        snapshot = self.root / "backup"
        vault.transfer(self.wb.home, "backup", snapshot)
        new = WarpBeam(self.root / "restored")
        vault.transfer(new.home, "restore", snapshot)
        with self.assertRaises(UnauthorizedError):
            new.reader(self.grant["token"]).read_memory("fit")
        grant = new.grant("fresh", "lab", documents=["rule", "test"], memory="study")
        restored = new.reader(grant["token"])
        self.assertEqual(restored.read_memory("fit", revision=1)["asset"], self.record)
        self.assertEqual(restored.read_memory("fit")["link"]["revision"], 2)

    def test_no_implicit_rights_and_no_stale_write(self):
        plain = self.wb.grant("third", "lab")
        self.assertNotIn("search_memory", self.session(plain["token"])())
        with self.assertRaises(UnauthorizedError):
            self.wb.reader(plain["token"]).save_memory(self.record)
        with self.assertRaises(ValidationError):
            self.wb.grant("third", "lab", memory_write=True)
        limited = self.wb.grant("third", "lab", documents=["test"], memory="study", memory_write=True)
        with self.assertRaises(UnauthorizedError):
            self.wb.reader(limited["token"]).save_memory(self.record)
        self.wb.withdraw("lab", "rule", 2)
        self.assertEqual(self.reader.save_memory(self.record)["status"], "needs_review")
        self.assertFalse(self.reader.search_memory("")["items"])

    @unittest.skipUnless(os.name == "posix", "descriptor-relative access")
    def test_in_place_replacement(self):
        path = self.root / "note.md"
        path.write_text("Limit 5 ms")
        inplace.bind(self.wb.home, "files", "rule", 1, self.root, path.name)
        grant = self.wb.grant("local", "files", documents=["rule"], in_place=True, memory="study", memory_write=True)
        reader = self.wb.reader(grant["token"])
        ref = reader.search("Limit")["results"][0]["ref"]
        record = reader.pack_asset(dict(id="rule", items=[dict(ref=ref)], claims=self.record["claims"][:1]))
        call = self.session(grant["token"])
        self.assertIn("save_memory", call())
        self.assertEqual(call("save_memory", asset=record)["status"], "saved")
        path.write_text("Different")
        result = call("read_memory", id="rule")
        self.assertNotIn("asset", result)
        self.assertEqual(result["audit"]["status"], "needs_review")
