"""Exercise scoped memory between independent sessions using synthetic sources."""
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import ConflictError, UnauthorizedError, ValidationError, WarpBeam, assets, inplace, mcp, vault
from warpbeam.service import Service
from warpbeam.store import SourceStore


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

    def test_scope_pin_reauthorizes_the_exact_notebook(self):
        from warpbeam.memory import scope_pin
        from warpbeam.contracts import SourceError

        def pin(name, docs):
            grant = self.wb.grant("guest", "lab", documents=docs, memory=name)
            return scope_pin(self.wb.home, grant["token"])

        token = self.grant["token"]
        initial = scope_pin(self.wb.home, token)
        self.assertRegex(initial, r"^[a-f0-9]{64}$")
        self.assertEqual(initial, pin("study", ["test", "rule"]))
        self.assertNotEqual(initial, pin("other", ["rule", "test"]))
        self.assertNotEqual(initial, pin("study", ["rule"]))
        self.assertNotEqual(initial, pin("study", None))
        self.wb.revoke(self.grant["id"])
        with self.assertRaises(SourceError):
            scope_pin(self.wb.home, token)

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

    def test_anchor_round_trip_and_report_in_mcp(self):
        call = self.session(self.grant["token"])
        items = [dict(anchor=self.reader.locate_evidence(item["ref"], quote=quote)["anchor"])
                 for item, quote in zip(self.record["items"], ("5 ms", "4 ms"))]
        asset = call("pack_asset", id="study", items=items, claims=self.record["claims"])
        self.assertEqual(asset["schema"], "knowledge/3")
        self.assertEqual(call("save_memory", asset=asset)["status"], "saved")
        self.assertEqual(call("read_memory", id="study")["asset"], asset)
        self.wb.withdraw("lab", "rule", 2)
        claims = [dict(id="limit", requires=[0]), dict(id="fit", requires=[1], depends_on=["limit"])]
        report = call("audit_report", items=items, claims=claims)
        self.assertEqual(report["review"], [dict(id=k, indexes=[0]) for k in ("limit", "fit")])
        self.assertEqual(call("read_memory", id="study")["audit"]["current"], [1])

    def test_duplicate_does_not_certify_stale_citations(self):
        call = self.session(self.grant["token"])
        self.assertEqual(call("save_memory", asset=self.record)["status"], "saved")
        self.wb.ingest_text("lab", "rule", 2, "Limit 3 ms")
        self.assertEqual(call("save_memory", asset=self.record)["status"], "duplicate")
        read = call("read_memory", id="fit")
        self.assertEqual(read["audit"]["status"], "needs_review")
        self.assertNotIn("asset", read)
        item, = read["current_items"]
        self.assertEqual(self.reader.resolve(item["item"]["ref"])["text"], "Observed 4 ms")

    def test_same_citation_opposite_claims(self):
        """A current source is compatible with mutually contradictory annotations."""
        quotes = ["Limit 5 ms", "Observed 4 ms"]
        anchors = [dict(ref=self.reader.search(q)["results"][0]["ref"], quote=q) for q in quotes]
        items = [row["citation"] for row in self.reader.resolve_evidence(anchors)["results"]]
        record = self.reader.pack_asset(dict(id="polarity", items=items, claims=[
            dict(id="positive", text="The limit is 5 ms.", by="writer", requires=[0]),
            dict(id="negative", text="The limit is not 5 ms.", by="critic", requires=[0],
                 opposes="positive"),
            dict(id="observation", text="Observed 4 ms.", by="lab", requires=[1]),
            dict(id="derived", text="Within the stated limit.", by="writer", requires=[1],
                 depends_on=["positive"]),
        ]))
        link = self.reader.save_memory(record)["link"]
        saved = self.reader.read_memory(link["id"], revision=link["revision"])
        self.assertEqual(saved["asset"], record)
        self.assertEqual(saved["audit"]["status"], "current")
        self.wb.ingest_text("lab", "rule", 2, "Limit 3 ms")
        changed = self.reader.read_memory(link["id"])
        self.assertNotIn("asset", changed)
        self.assertEqual(changed["audit"]["current"], [1])
        self.assertEqual({row["id"] for row in changed["audit"]["review"]},
                         {"positive", "negative", "derived"})
        self.assertNotIn("Limit 3 ms", str(changed))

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

    def test_withdrawal_stream_is_atomic_and_idempotent(self):
        link = self.reader.save_memory(self.record)["link"]
        self.reader.withdraw_memory(**link)
        self.reader.withdraw_memory(**link)
        other = self.reader.pack_asset(dict(id="kept", items=self.record["items"], claims=self.record["claims"]))
        keep = self.reader.save_memory(other)["link"]
        with SourceStore(self.wb.home).connect() as db:
            self.assertEqual(db.execute("SELECT seq,id,revision,digest FROM memory_withdrawals").fetchall(),
                             [(1, "fit", 1, link["sha256"])])
            db.execute("""CREATE TRIGGER interrupt_log BEFORE INSERT ON memory_withdrawals
                          BEGIN SELECT RAISE(ABORT, 'write failed'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "write failed"):
            self.reader.withdraw_memory(**keep)
        self.assertEqual(self.reader.read_memory("kept")["link"], keep)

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
