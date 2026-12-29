"""Physical pages of scoped, revision-bound PDF evidence."""
import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from warpbeam import (StaleEvidenceError, UnauthorizedError, ValidationError, WarpBeam,
                      WarpBeamError, ingestion, mcp, retrieval)
from warpbeam.contracts import Event
from warpbeam.service import Service
from warpbeam.store import SourceStore, apply_locked


class ReadPage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.store = SourceStore(self.home)
        self.wb = WarpBeam(self.home)
        self.grant = self.wb.grant("reader", "lab", documents=["paper", "empty", "notes"])
        self.reader = self.wb.reader(self.grant["token"])
        self.addCleanup(self.reader.close)

    def publish(self, doc="paper", revision=1, domain="lab", *, blocks=None):
        if blocks is None:
            blocks = [dict(page=1, text="Cover"),
                      dict(page=3, text="Printed p. 1"),
                      dict(page=3, type="table", text="Sample A 12 MPa", headers=["ID", "Stress"]),
                      dict(page=5, text="Final observation")]
        payload = str(blocks).encode()
        event = Event("source/1", domain, doc, "upsert", revision, "application/pdf",
                      hashlib.sha256(payload).hexdigest())
        passages = ingestion.extract_from_structured_blocks(blocks) if blocks else []
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            apply_locked(db, event, lambda: payload, prepared=passages)

    def test_follow_citation_across_distinct_pages_and_check_reverse_direction(self):
        self.publish(blocks=[dict(page=1, text="See the experiment [18]."),
                             dict(page=4, text="[18] A field study. doi:10.1234/field")])
        self.publish(doc="notes", blocks=[dict(page=1, text="A field study. doi:10.1234/field"),
                                          dict(page=6, text="Method [7]. doi:10.1234/method")])
        self.publish(doc="empty", blocks=[dict(page=1, text="Protocol. doi:10.1234/method"),
                                          dict(page=2, text="Only the red points meet the condition.")])
        self.wb.sync_candidates("lab")
        r = self.reader
        start = r.read_page("paper", 1)["passages"][0]["ref"]
        lexical = r.investigate(start, hops=0)
        self.assertFalse(any(hit["path"] for hit in lexical["results"]))
        target = next(h for h in r.investigate(start, hops=2)["results"] if h["doc_id"] == "empty")
        self.assertEqual((target["status"], target["hops"]), ("needs_review", 2))
        steps = target["path"]
        refs = [s[key] for s in steps for key in ("from_ref", "to_ref")]
        pages = r.resolve_evidence(refs)["results"]
        self.assertEqual([(v["doc_id"], v["page"]) for v in pages],
                         [("paper", 4), ("notes", 1), ("notes", 6), ("empty", 1)])
        self.assertNotIn("red points", target["text"])
        support, = r.read_page("empty", 2, ref=target["ref"])["passages"]
        self.assertIn("red points", support["snippet"])
        reverse = r.investigate(target["ref"], hops=1)["results"][0]["path"][0]
        self.assertEqual((reverse["from_ref"], reverse["to_ref"]), (refs[3], refs[2]))

    def test_physical_page_table_and_evidence(self):
        self.publish()
        with patch.object(retrieval, "read", side_effect=AssertionError("document scan")):
            first, mid, last = (self.reader.read_page("paper", n) for n in (1, 3, 5))
        self.assertEqual([p["ordinal"] for p in first["passages"]], [0])
        self.assertEqual([p["ordinal"] for p in mid["passages"]], [1, 2])
        self.assertEqual([p["ordinal"] for p in last["passages"]], [3])
        self.assertEqual(mid["passages"][0]["snippet"], "Printed p. 1")
        for batch in (first, mid, last):
            for hit in batch["passages"]:
                self.assertEqual((hit["page_start"], hit["page_end"]), (batch["page"], batch["page"]))
                self.assertEqual(self.reader.resolve(hit["ref"])["text"], hit["snippet"])
        table = mid["passages"][1]
        resource = self.reader.get_resource(ref=table["ref"])
        self.assertEqual((resource["page"], resource["headers"]), (3, ["ID", "Stress"]))
        verified = self.reader.resolve_evidence([table["ref"]], snapshot_id=mid["snapshot_id"])
        self.assertEqual(verified["results"][0]["text"], "Sample A 12 MPa")

    def test_continue_by_document_ordinal(self):
        self.publish(blocks=[dict(page=1, text="Cover")] +
                     [dict(page=2, text=f"Row {i}") for i in range(21)] +
                     [dict(page=3, text="Tail")])
        batch = self.reader.read_page("paper", 2)
        self.assertEqual(len(batch["passages"]), 20)
        self.assertEqual(batch["next_offset"], 21)
        ref = batch["passages"][0]["ref"]
        rest = self.reader.read_page("paper", 2, ref=ref, offset=batch["next_offset"])
        self.assertIsNone(rest["next_offset"])
        self.assertEqual([p["snippet"] for p in rest["passages"]], ["Row 20"])
        self.assertEqual(self.reader.read(ref, offset=21, limit=1)["passages"][0]["ref"],
                         rest["passages"][0]["ref"])
        self.assertEqual(self.reader.read_page("paper", 2, offset=22)["passages"], [])

    def test_no_index_no_page_and_no_text(self):
        payload = b"Unindexed original"
        event = Event("source/1", "lab", "paper", "upsert", 1, "application/pdf",
                      hashlib.sha256(payload).hexdigest())
        (self.home / event.sha256).write_bytes(payload)
        self.store.apply(event, self.home)
        self.assertEqual(self.reader.read_page("paper", 1)["passages"], [])
        self.publish(revision=2)
        self.publish(doc="empty", blocks=[])
        self.wb.ingest_text("lab", "notes", 1, "No page labels")
        for doc, page in (("paper", 2), ("paper", 6), ("empty", 1), ("notes", 1)):
            batch = self.reader.read_page(doc, page)
            self.assertEqual(batch["passages"], [])
            self.assertIsNone(batch["next_offset"])

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "requires PDF profile")
    def test_pdf_with_blank_first_page(self):
        from integration.test_pdf import fixture
        data = fixture(b"Printed page 1")
        event = Event("source/1", "lab", "paper", "upsert", 1, "application/pdf",
                      hashlib.sha256(data).hexdigest())
        self.store.apply_bytes(event, data)
        self.assertEqual(self.reader.read_page("paper", 1)["passages"], [])
        hit, = self.reader.read_page("paper", 2)["passages"]
        self.assertEqual((hit["ordinal"], hit["snippet"]), (0, "Printed page 1"))

    def test_replacement_withdrawal_and_revocation(self):
        self.publish()
        ref = self.reader.read_page("paper", 1)["passages"][0]["ref"]
        self.assertEqual(self.reader.read_page("paper", 5, ref=ref)["page"], 5)
        self.publish(revision=2, blocks=[dict(page=5, text="Replacement")])
        with self.assertRaises(StaleEvidenceError) as stale:
            self.reader.read_page("paper", 5, ref=ref)
        self.assertEqual(stale.exception.payload, {"error": "stale"})
        batch = self.reader.read_page("paper", 5)
        self.assertEqual(batch["revision"], 2)
        self.assertEqual(batch["passages"][0]["snippet"], "Replacement")
        self.wb.withdraw("lab", "paper", 3)
        with self.assertRaises(StaleEvidenceError):
            self.reader.read_page("paper", 5, ref=batch["passages"][0]["ref"])
        with self.assertRaisesRegex(ValidationError, "missing"):
            self.reader.read_page("paper", 5)
        self.wb.revoke(self.grant["id"])
        with self.assertRaisesRegex(UnauthorizedError, "unauthorized"):
            self.reader.read_page("paper", 5)

    def test_scope_legacy_ranges_and_tampered_text(self):
        self.publish()
        expected = self.reader.read_page("paper", 5)
        self.publish(doc="hidden")
        self.publish(domain="other")
        for domain, doc in (("lab", "hidden"), ("other", "paper")):
            with self.wb.reader(self.wb.grant("other", domain)["token"]) as other:
                ref = other.read_page(doc, 1)["passages"][0]["ref"]
            with self.assertRaisesRegex(UnauthorizedError, "denied"):
                self.reader.read_page("paper", 5, ref=ref)
        with self.assertRaisesRegex(UnauthorizedError, "denied"):
            self.reader.read_page("hidden", 1)
        for sql in ("UPDATE passage_ranges SET last_id=first_id", "DROP TABLE passage_ranges"):
            with self.store.connect() as db:
                db.execute(sql)
            self.assertEqual(self.reader.read_page("paper", 5), expected)
        with self.store.connect() as db:
            db.execute("UPDATE passages SET body='Altered' WHERE page=5")
        with self.assertRaisesRegex(WarpBeamError, "index_mismatch"):
            self.reader.read_page("paper", 5)
        with self.store.connect() as db:
            db.execute("DELETE FROM passages WHERE page=5")
        with self.assertRaisesRegex(WarpBeamError, "index_mismatch"):
            self.reader.read_page("paper", 5)

    def test_same_revision_reparse_invalidates_lost_anchor(self):
        self.publish()
        ref = self.reader.read_page("paper", 3)["passages"][0]["ref"]
        event = Event.parse(self.store.status("lab", "paper"))
        replacement = ingestion.extract_from_structured_blocks([dict(page=3, text="Updated OCR")])
        with self.store.connect() as db:
            retrieval.clear_index(db, ("lab", "paper"))
            retrieval.write_index(db, event, replacement)
        with self.assertRaisesRegex(ValidationError, "unresolved"):
            self.reader.read_page("paper", 3, ref=ref)
        self.assertEqual(self.reader.read_page("paper", 3)["passages"][0]["snippet"], "Updated OCR")

    def test_mcp_catalog_arguments_and_scope(self):
        self.publish()
        self.publish(doc="hidden")
        session = mcp.Session(Service(self.home), self.grant["token"], graph=True)
        session.phase = "ready"

        def request(method, **params):
            return session.dispatch(dict(jsonrpc="2.0", id=1, method=method, params=params))["result"]

        def call(**args):
            return request("tools/call", name="read_page", arguments=args)

        spec, = [t for t in self.reader.tool_specs(include_graph=True) if t["name"] == "read_page"]
        self.assertIn(spec, request("tools/list")["tools"])
        args = dict(doc_id="paper", page=3)
        self.assertEqual(call(**args)["structuredContent"], self.reader.read_page(**args))
        self.assertEqual(call(doc_id="hidden", page=1)["structuredContent"], {"error": "denied"})
        for bad in ({"page": 0}, {"page": True}, {"page": 2**53}, {"limit": 21}, {"offset": -1},
                    {"offset": False}, {"ordinal": 1}, {"domain": "other"}, {"ref": None}):
            with self.subTest(bad=bad):
                self.assertTrue(call(**(args | bad))["isError"])
        self.assertTrue(call(doc_id="paper")["isError"])
        session.graph = False
        self.assertNotIn(spec, request("tools/list")["tools"])
