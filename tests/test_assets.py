import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from warpbeam import StaleEvidenceError, UnauthorizedError, ValidationError, WarpBeam, assets, inplace, mcp
from warpbeam.contracts import SourceError
from warpbeam.service import Service


class Assets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wb = WarpBeam(self.root / "db")
        self.wb.ingest_text("team", "note", 1, "Observation at 23 °C. Secret-marker.")
        grant = self.wb.grant("writer", "team", documents=["note"])
        self.token, self.key = grant["token"], grant["id"]
        self.reader = self.wb.reader(self.token)
        ref = self.reader.search("Observation")["results"][0]["ref"]
        item = self.reader.resolve_evidence([dict(ref=ref, quote="23 °C")])["results"][0]["citation"]
        self.draft = dict(id="trial", items=[item], claims=[
            dict(id="observation", text="Measured 23", unit="°C", by="A", requires=[0]),
            dict(id="summary", text="Within range", by="B", requires=[], depends_on=["observation"]),
        ])

    def test_replay_lineage_and_validation(self):
        first = self.reader.pack_asset(self.draft)
        self.assertEqual(first, self.reader.pack_asset(self.draft))
        revision = assets.revise(first)
        revision["claims"][0]["text"] = "Reported 23"
        second = self.reader.pack_asset(revision)
        self.assertEqual(assets.verify(second, parent=first), second["sha256"])
        self.assertEqual(self.reader.audit_asset(second)["status"], "current")
        with self.assertRaisesRegex(SourceError, "parent_mismatch"):
            assets.verify(second, parent=second)
        with self.assertRaisesRegex(ValidationError, "asset_mismatch"):
            self.reader.audit_asset(dict(first, claims=second["claims"]))
        for change in (dict(requires=[True]), dict(depends_on=["missing"]), dict(opposes="observation"),
                       dict(text="a"*50000), dict(token="hidden"), dict(text="\udfff")):
            claims = [dict(self.draft["claims"][0], **change)]
            with self.assertRaises(ValidationError):
                self.reader.pack_asset(dict(self.draft, claims=claims))
        self.draft["claims"][0]["depends_on"] = ["summary"]
        with self.assertRaisesRegex(ValidationError, "dependency_cycle"):
            self.reader.pack_asset(self.draft)
        self.wb.ingest_text("team", "note", 2, "New")
        result = self.reader.audit_asset(first)
        self.assertEqual(result["review"], [dict(id=k, indexes=[0]) for k in ("observation", "summary")])
        self.assertNotIn("Secret-marker", json.dumps([first, result]))

    def test_claim_basis_distinguishes_dissent_from_dependency(self):
        self.wb.ingest_text("team", "other", 1, "Contrast")
        grant = self.wb.grant("peer", "team", documents=["note", "other"])
        peer = self.wb.reader(grant["token"])
        ref = peer.search("Contrast")["results"][0]["ref"]
        other = peer.resolve_evidence([dict(ref=ref, quote="Contrast")])["results"][0]["citation"]
        original = self.draft["items"][0]
        record = peer.pack_asset(dict(id="study", items=[
            dict(original, derived=dict(inputs=[2], activity="read")), other, original],
            claims=self.draft["claims"] + [
                dict(id="objection", by="C", text="Check", requires=[1], opposes="summary"),
                dict(id="joint", by="D", text="Compare", requires=[], depends_on=["summary", "objection"])]))
        with self.assertRaises(UnauthorizedError):
            self.reader.audit_asset(record)
        self.wb.ingest_text("team", "other", 2, "Replacement")
        result = peer.audit_asset(record)
        self.assertEqual(result["basis"], dict(observation=[0, 2], summary=[0, 2], objection=[1], joint=[0, 1, 2]))
        self.assertEqual(result["review"], [dict(id=k, indexes=[1]) for k in ("objection", "joint")])
        self.assertEqual(result["current"], [0, 2])

    def test_mcp_and_revocation(self):
        session = mcp.Session(Service(self.wb.home), self.token, discovery=True)
        session.phase = "ready"

        def call(name, args):
            return session.dispatch(dict(jsonrpc="2.0", id=1, method="tools/call",
                                         params=dict(name=name, arguments=args)))["result"]["structuredContent"]

        record = call("pack_asset", self.draft)
        self.assertEqual(call("audit_asset", record)["current"], [0])
        record["items"][0]["sha256"] = "0"*64
        self.assertEqual(call("audit_asset", record), {"error": "asset_mismatch"})
        valid = self.reader.pack_asset(self.draft)
        raw = assets.dumps(valid)
        self.assertEqual(assets.loads(raw), valid)
        with self.assertRaises(SourceError):
            assets.loads(b'{"id":"another",' + raw[1:])
        self.wb.revoke(self.key)
        self.assertEqual(call("audit_asset", valid), {"error": "unauthorized"})

    @unittest.skipUnless(os.name == "posix", "descriptor-relative file access")
    def test_authorize_before_io_and_object_budget(self):
        path = self.root / "clip"
        path.write_bytes(b"data")
        pin = inplace.bind(self.wb.home, "lab", "clip", 1, self.root, "clip", media_type="video/mp4")["object"]
        (self.root / "note.md").write_text("Observation")
        inplace.bind(self.wb.home, "lab", "note", 1, self.root, "note.md")

        def reader(docs, budget):
            grant = self.wb.grant("peer", "lab", documents=docs, in_place=True, object_mib=budget)
            return self.wb.reader(grant["token"])

        peer = reader(["clip", "note"], 1)
        narrow = reader(["clip"], 1)
        small = reader(["clip", "note"], 0)
        ref = peer.search("Observation")["results"][0]["ref"]
        items = [{"object": pin}, {"object": pin}, {"ref": ref}]
        claim = dict(id="a", text="Observation", by="external", requires=[0, 1, 2])
        record = peer.pack_asset(dict(id="demo", items=items, claims=[claim]))
        with patch.object(inplace, "_read", wraps=inplace._read) as reads:
            with self.assertRaises(UnauthorizedError):
                narrow.audit_asset(record)
            reads.assert_not_called()
            self.assertEqual(small.audit_asset(record)["issues"],
                             [dict(index=i, status="over_budget") for i in (0, 1)])
            self.assertEqual(reads.call_count, 1)
            self.assertEqual(peer.audit_asset(record)["current"], [0, 1, 2])
            self.assertEqual(reads.call_count, 3)
        original = inplace._load

        def change(row, event):
            result = original(row, event)
            if event.doc_id == "clip":
                path.write_bytes(b"changed")
            return result

        with patch.object(inplace, "_load", side_effect=change):
            with self.assertRaisesRegex(StaleEvidenceError, "snapshot_changed"):
                peer.audit_asset(record)
        self.assertEqual(peer.audit_asset(record)["current"], [2])
        inplace.withdraw(self.wb.home, "lab", "clip", 2)
        self.assertEqual(peer.audit_asset(record)["issues"][0]["status"], "stale")
