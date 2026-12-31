import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from warpbeam import StaleEvidenceError, UnauthorizedError, ValidationError, WarpBeam, inplace, mcp
from warpbeam.contracts import SourceError
from warpbeam.interop import SourceMap
from warpbeam.service import Service


@unittest.skipUnless(os.name == "posix", "descriptor-relative file access")
class LocalFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "private"
        self.root.mkdir()
        self.wb = WarpBeam(self.root.parent / "store")
        self.note = self.root / "original.md"
        self.body = "Trial 🌊 20 °C.\n\nPrivate-marker-279 at 5 ms."
        self.note.write_text(self.body)
        self.legacy = self.wb.reader(self.wb.grant("old", "lab")["token"])
        self.bind()
        self.grant = self.wb.grant("reader", "lab", documents=["A"], in_place=True)
        self.reader = self.wb.reader(self.grant["token"])
        self.search = self.reader.search("Trial")
        self.ref = self.search["results"][0]["ref"]
        self.span = dict(ref=self.ref, start=6, end=13,
                         sha256=hashlib.sha256("🌊 20 °C".encode()).hexdigest())

    def bind(self, relative="original.md", version=1, doc="A", domain="lab"):
        return inplace.bind(self.wb.home, domain, doc, version, self.root, relative)

    def test_text_projection_is_ephemeral(self):
        from warpbeam import text_projection
        from warpbeam.store import SourceStore
        with SourceStore(self.wb.home, readonly=True).connect() as db:
            with inplace.view(db, dict(domain="lab", documents=["A"])) as (memory, gaps):
                self.assertFalse(gaps)
                parts = text_projection.load(memory, ("lab","A",1))
                self.assertEqual("".join(row[3] for row in parts.blocks), self.body)
            self.assertFalse(text_projection.exists(db))

    def test_snapshot_requires_explicit_identical_rebind(self):
        from warpbeam import lifecycle, vault
        self.assertTrue(lifecycle.health(self.wb.home)["ok"])
        backup = self.root.parent / "backup"
        other = self.root.parent / "restored"
        vault.transfer(self.wb.home, "backup", backup)
        raw = (backup / "sources.sqlite").read_bytes()
        self.assertNotIn(str(self.root).encode(), raw)
        self.assertNotIn(self.note.name.encode(), raw)
        vault.transfer(other, "restore", backup)
        self.assertEqual(inplace.status(other, "lab", "A")["status"], "unbound")
        wb = WarpBeam(other)
        with self.assertRaises(UnauthorizedError):
            wb.reader(self.grant["token"]).search("Trial")
        grant = wb.grant("peer", "lab", documents=["A"], in_place=True)
        peer = wb.reader(grant["token"])
        self.assertEqual(peer.search("Trial")["gaps"], [dict(doc_id="A", reason="unbound")])
        wrong = self.root / "wrong.md"
        wrong.write_text("Other edition")
        with self.assertRaisesRegex(SourceError, "conflict"):
            inplace.bind(other, "lab", "A", 1, self.root, wrong.name)
        inplace.bind(other, "lab", "A", 1, self.root, self.note.name)
        self.assertEqual(peer.resolve(self.ref)["status"], "ok")
        self.assertEqual(self.reader.search("Trial"), self.search)

    def test_scope_storage_and_hosted_coexistence(self):
        self.assertEqual(self.bind()["status"], "duplicate")
        self.assertEqual(self.legacy.search("Trial")["results"], [])
        with self.assertRaises(ValidationError):
            self.wb.grant("wide", "lab", in_place=True)
        with self.assertRaises(UnauthorizedError):
            self.wb.ingest_text("lab", "A", 1, self.body)
        self.wb.ingest_text("other", "A", 1, "Trial independent.")
        with self.assertRaisesRegex(SourceError, "domain_in_use"):
            self.bind(domain="other")
        self.assertEqual(self.wb.search("Trial")["results"][0]["domain"], "other")
        self.bind(doc="B")
        self.bind(domain="hidden")
        self.assertEqual(self.reader.search("Trial"), self.search)
        for hidden in (":hidden:A:", ":lab:B:", ":lab:unknown:"):
            with self.assertRaises(UnauthorizedError):
                self.reader.resolve_evidence([self.span, self.ref.replace(":lab:A:", hidden)])
        before = self.note.stat()
        database = self.wb.home / "sources.sqlite"
        original = database.read_bytes()
        self.assertNotIn(b"Private-marker-279", original)
        found = self.reader.resolve_evidence([self.span])
        self.assertEqual(found["results"][0]["text"], "🌊 20 °C")
        self.assertNotIn(str(self.root), json.dumps(found))
        self.assertEqual(len(self.reader.read(self.ref)["passages"]), 2)
        self.assertEqual(database.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [self.note])
        self.assertEqual(self.note.read_text(), self.body)
        self.assertEqual(before.st_ctime_ns, self.note.stat().st_ctime_ns)
        self.wb.revoke(self.grant["id"])
        with patch.object(inplace, "_read", side_effect=AssertionError):
            with self.assertRaises(UnauthorizedError):
                self.reader.resolve_evidence([self.span])

    def test_quote_to_reusable_citation(self):
        ref = self.ref
        items = [dict(ref=ref, quote="🌊 20 °C"), dict(ref=ref, quote="missing")]
        found, absent = self.reader.resolve_evidence(items)["results"]
        self.assertEqual(found["citation"], self.span)
        self.assertEqual(absent, {"status": "quote_missing"})
        self.assertEqual(self.reader.audit_evidence([found["citation"]])["status"], "current")
        with self.assertRaises(ValidationError):
            self.reader.audit_evidence(items)
        self.note.write_text("Trial 🌊🌊🌊")
        self.bind(version=2)
        repeated = dict(ref=self.reader.search("Trial")["results"][0]["ref"], quote="🌊🌊")
        a, b = self.reader.resolve_evidence([repeated, dict(repeated, start=7)])["results"]
        self.assertEqual(a, {"status": "quote_ambiguous"})
        self.assertEqual(b["citation"]["end"], 9)

    def test_move_copy_replacement_and_restore(self):
        sources = SourceMap("build1", self.search["snapshot_id"], [("unit", [self.span])])
        copy = self.root / "copy.md"
        copy.write_text(self.body)
        with self.assertRaisesRegex(SourceError, "conflict"):
            self.bind(copy.name)
        folder = self.root / "sub"
        folder.mkdir()
        moved = self.note.rename(folder / "new.md")
        self.assertEqual(self.reader.search("Trial")["gaps"], [{"doc_id": "A", "reason": "missing"}])
        self.assertEqual(self.reader.resolve_evidence([self.ref])["results"], [{"status": "missing"}])
        offline = self.root.rename(self.root.parent / "offline")
        self.assertEqual(self.reader.search("Trial")["gaps"][0]["reason"], "unavailable")
        offline.rename(self.root)
        self.assertEqual(self.bind("sub/new.md")["status"], "relocated")
        self.assertEqual(inplace.status(self.wb.home, "lab", "A")["status"], "current")
        self.assertEqual(sources.resolve(self.reader, "build1", ["unit"])["results"][0]["status"], "located")
        copy.replace(moved)
        self.assertEqual(self.reader.search("Trial")["gaps"][0]["reason"], "changed")
        with self.assertRaises(StaleEvidenceError):
            sources.resolve(self.reader, "build1", ["unit"])
        moved.write_text("Trial replacement-secret")
        self.assertEqual(self.reader.search("Trial")["results"], [])
        self.assertEqual(self.reader.resolve_evidence([self.ref])["results"], [{"status": "stale"}])
        self.bind("sub/new.md", 2)
        self.assertNotIn("replacement-secret", str(self.reader.audit_evidence([self.ref])))
        newer = self.reader.search("Trial")["results"][0]["ref"]
        self.assertEqual(inplace.withdraw(self.wb.home, "lab", "A", 3)["status"], "withdrawn")
        self.assertEqual(self.reader.search("Trial")["gaps"][0]["reason"], "withdrawn")
        self.bind("sub/new.md", 4)
        self.assertEqual(self.reader.resolve_evidence([newer])["results"], [{"status": "stale"}])
        self.assertEqual(self.reader.search("Trial")["results"][0]["revision"], 4)

    def test_path_boundaries_and_read_race(self):
        outside = self.root.parent / "other.md"
        outside.write_text("Trial replacement-secret")
        (self.root / "link.md").symlink_to(outside)
        (self.root / "out").symlink_to(self.root.parent)
        for path in ("../other.md", outside, "link.md", "out/other.md"):
            with self.assertRaises(SourceError):
                self.bind(path, doc="B")
        (self.root / "hard.md").hardlink_to(outside)
        with self.assertRaisesRegex(SourceError, "invalid_file"):
            self.bind("hard.md", doc="B")

        def swap(*args):
            outside.replace(self.note)
            return extract(*args)

        extract = inplace.extract
        with patch.object(inplace, "extract", side_effect=swap):
            with self.assertRaisesRegex(StaleEvidenceError, "snapshot_changed"):
                self.reader.resolve_evidence([self.span])
        self.assertEqual(self.reader.search("Trial")["results"], [])

    def test_mcp_discovery_and_claim_impact(self):
        self.bind(doc="B")
        grant = self.wb.grant("agent", "lab", documents=["A", "B"], in_place=True)
        session = mcp.Session(Service(self.wb.home), grant["token"], discovery=True, graph=True)
        session.phase = "ready"

        def call(method, **params):
            return session.dispatch(dict(id=1, jsonrpc="2.0", method=method, params=params))["result"]

        names = {s["name"] for s in call("tools/list")["tools"]}
        self.assertTrue({"resolve_evidence", "audit_report", "search"} <= names)
        self.assertTrue(names.isdisjoint({"check_candidate", "submit_candidates", "evidence_links"}))
        b = dict(self.span, ref=self.ref.replace(":A:", ":B:"))
        args = dict(items=[self.span, b], claims=[dict(id="both", requires=[0, 1]), dict(id="one", requires=[0])])
        self.assertEqual(call("tools/call", name="audit_report", arguments=args)["structuredContent"]["status"], "current")
        inplace.withdraw(self.wb.home, "lab", "B", 2)
        result = call("tools/call", name="audit_report", arguments=args)["structuredContent"]
        self.assertEqual(result["review"], [dict(id="both", indexes=[1])])
        self.assertEqual(result["issues"], [dict(index=1, status="stale")])
