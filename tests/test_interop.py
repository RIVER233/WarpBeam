import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest

from warpbeam import mcp
from warpbeam.interop import SourceMap
from warpbeam.sdk import StaleEvidenceError, UnauthorizedError, ValidationError, WarpBeam
from warpbeam.service import Service

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/external_hits.py"


class Interop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.wb = WarpBeam(self.home)
        self.body = "Trial 🌊中文"
        for doc in "ABC":
            self.wb.ingest_text("lab", doc, 1, self.body)
        self.grant = self.wb.grant("agent", "lab", documents=["A", "B"])
        self.reader = self.wb.reader(self.grant["token"])
        self.refs = {r["doc_id"]: r["ref"] for r in self.wb.search("Trial")["results"]}
        self.snapshot = self.reader.search("Trial")["snapshot_id"]
        self.span = dict(ref=self.refs["A"], start=6, end=9,
                         sha256=hashlib.sha256("🌊中文".encode()).hexdigest())

    def test_external_chunk(self):
        example = runpy.run_path(str(EXAMPLE))
        with tempfile.TemporaryDirectory() as tmp:
            found = example["demo"](tmp)
        self.assertEqual([r["text"] for r in found["results"][0]["evidence"]], ["🌊 20 °C", "No increase at 5 ms."])
        for chunk in ({"reference_id": "1", "file_path": "A"}, {"chunk_id": ""}):
            with self.assertRaisesRegex(ValueError, "missing_chunk_id"):
                example["lightrag_ids"]({"status": "success", "data": {"chunks": [chunk]}})

    def test_identity_ambiguity_and_no_partial_chunk(self):
        a, b = [self.span], [dict(self.span, ref=self.refs["B"])]
        bindings = [("a", a), ("a", a), ("b", b), ("shared", a), ("shared", b), ("shared", a),
                    ("bad", [self.span, dict(self.span, end=8)])]
        sources = SourceMap("i/1", self.snapshot, bindings)
        rows = sources.resolve(self.reader, "i/1", ["b", "shared", "missing", "a", "bad"])["results"]
        self.assertEqual([r["status"] for r in rows], ["located", "ambiguous", "unmapped", "located", "needs_review"])
        self.assertEqual([r["evidence"][0]["doc_id"] for r in (rows[0], rows[3])], ["B", "A"])
        self.assertNotIn("evidence", rows[-1])
        self.assertEqual(rows[-1]["issues"], [{"index": 1, "status": "span_mismatch"}])
        with self.assertRaisesRegex(ValidationError, "mixed_source"):
            SourceMap("i/1", self.snapshot, [("x", a + b)])
        with self.assertRaisesRegex(ValidationError, "wrong_index"):
            sources.resolve(self.reader, "i/2", ["a"])

    def test_scope_snapshot_and_lifecycle(self):
        sources = SourceMap("i", self.snapshot, [("a", [self.span])])
        db = self.home / "sources.sqlite"
        before = db.read_bytes()
        original = sources.resolve(self.reader, "i", ["a"])
        self.assertEqual(before, db.read_bytes())
        self.wb.ingest_text("lab", "C", 2, "hidden")
        self.assertEqual(sources.resolve(self.reader, "i", ["a"]), original)
        broad = self.wb.reader(self.wb.grant("wide", "lab")["token"])
        with self.assertRaisesRegex(StaleEvidenceError, "snapshot_changed"):
            sources.resolve(broad, "i", ["a"])
        for change in (lambda: self.wb.ingest_text("lab", "A", 2, "replacement"),
                       lambda: self.wb.withdraw("lab", "A", 3),
                       lambda: self.wb.ingest_text("lab", "A", 4, self.body)):
            change()
            with self.assertRaisesRegex(StaleEvidenceError, "snapshot_changed"):
                sources.resolve(self.reader, "i", ["a"])
            rows = self.reader.resolve_evidence([self.span, self.refs["B"]])["results"]
            self.assertEqual(rows[0], {"status": "stale"})
            self.assertEqual(rows[1]["text"], self.body)
        self.wb.revoke(self.grant["id"])
        for hit in ("a", "missing"):
            with self.assertRaises(UnauthorizedError):
                sources.resolve(self.reader, "i", [hit])

    def test_integrity_and_opt_in(self):
        for batch in ([], [self.span] * 65, [dict(self.span, start=True)]):
            with self.assertRaises(ValidationError):
                self.reader.resolve_evidence(batch)
        with self.wb._store.connect() as db:
            db.execute("UPDATE heads SET payload=? WHERE doc_id='A'", (b"tampered",))
        self.assertEqual(self.reader.resolve_evidence([self.span])["results"], [{"status": "unresolved"}])
        session = mcp.Session(Service(self.home), self.grant["token"])
        session.phase = "ready"

        def call(items):
            return session.dispatch(dict(jsonrpc="2.0", id=1, method="tools/call",
                                         params=dict(name="resolve_evidence", arguments={"items": items})))

        self.assertIn("error", call([self.span]))
        session.discovery = True
        visible = {"ref": self.refs["B"]}
        self.assertEqual(call([visible])["result"]["structuredContent"], self.reader.resolve_evidence([visible]))
        for ref in (self.refs["C"], self.refs["C"].replace(":C:", ":unknown:")):
            self.assertEqual(call([visible, {"ref": ref}])["result"]["structuredContent"], {"error": "denied"})
