"""Freshness, bounds and permission checks for paper evidence previews."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from warpbeam import WarpBeam, ValidationError, UnauthorizedError, mcp, intake
from warpbeam.service import Service


class Preview(TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name)
        self.wb = WarpBeam(self.home)
        self.wb.ingest_text("lab", "a", 1, "Alpha uses a masked objective. repeated term and repeated term")
        self.wb.ingest_text("lab", "b", 1, "Other uses Alpha as a baseline.")
        self.grant = self.wb.grant("client", "lab", documents=["a"])
        self.reader = self.wb.reader(self.grant["token"])
        self.session = mcp.Session(Service(self.home), self.grant["token"], graph=True)
        self.session.phase = "ready"
        self.edge = dict(doc_id="a", revision=1, subject="Alpha", relation="uses",
                         object="masking", quote="uses a masked objective")

    def rpc(self, method, **params):
        return self.session.dispatch(dict(jsonrpc="2.0", id=2, method=method, params=params))["result"]

    def test_mcp_freshness_and_read_only(self):
        args = dict(name="preview_relations", arguments={"relations":[self.edge]})
        def names():
            return {t["name"] for t in self.rpc("tools/list")["tools"]}
        self.assertFalse({"preview_relations", "evidence_paths"} & names())
        self.assertTrue(self.rpc("tools/call", **args)["isError"])
        self.wb.enable_graph(self.grant["id"])
        self.assertTrue({"preview_relations", "evidence_paths"} <= names())
        before = (self.home / "sources.sqlite").read_bytes()
        result = self.reader.preview_relations([self.edge])
        self.assertEqual(result, self.rpc("tools/call", **args)["structuredContent"])
        self.assertEqual(result["links"][0]["status"], "lead")
        self.assertFalse(result["persisted"])
        ev = result["evidence"]["E1"]
        self.assertEqual(ev["excerpt"]["start"], 6)
        self.assertIn("source_page", ev)
        self.assertEqual(self.reader.resolve(ev["source_ref"])["status"], "ok")
        self.assertEqual(self.reader.evidence_paths("Alpha", canvas=True)["links"], [])
        self.assertEqual(before, (self.home / "sources.sqlite").read_bytes())
        self.wb.ingest_text("lab", "a", 2, "Alpha uses a masked objective.")
        self.assertFalse(self.reader.preview_relations([self.edge])["links"])
        self.wb.revoke(self.grant["id"])
        with self.assertRaises(UnauthorizedError):
            self.reader.preview_relations([self.edge])

    def test_mixed_scope_ambiguity_and_duplicates(self):
        self.wb.enable_graph(self.grant["id"])
        hidden = dict(self.edge, doc_id="b", quote="uses Alpha as a baseline")
        preview = self.reader.preview_relations
        self.assertEqual(preview([hidden]), preview([dict(hidden, doc_id="absent")]))
        data = preview([self.edge, hidden, dict(self.edge, quote="repeated term"), self.edge])
        self.assertEqual(len(data["links"]), 1)
        self.assertEqual(data["evidence"]["E1"]["source_anchor"],
                         preview([hidden, self.edge])["evidence"]["E1"]["source_anchor"])
        self.assertEqual(data["evidence"]["E1"]["link_id"],
                         preview([hidden, self.edge])["evidence"]["E1"]["link_id"])
        self.assertEqual([r["reason"] for r in data["issues"]], ["not_found","ambiguous_quote","duplicate"])
        self.assertNotIn("baseline", str(data))
        self.assertFalse(preview([dict(self.edge, quote="invented text")])["links"])
        for bad in ([], [self.edge]*11, [dict(self.edge, revision=True)],
                    [dict(self.edge, quote="ab")], [dict(self.edge, extra=True)]):
            with self.assertRaises(ValidationError):
                preview(bad)


class Header(TestCase):
    def test_vault_reference_is_confined_to_official_origin(self):
        from warpbeam import services_config as sc
        from warpbeam.contracts import SourceError
        from unittest.mock import Mock
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sc.save_parser_config(root, dict(provider="mineru", credential="windows"))
            cfg = sc.load_config(root)["parser"]
            fake = Mock()
            fake.CredRead.return_value = {"CredentialBlob": "test-secret".encode("utf-16le")}
            with patch.dict("sys.modules", {"win32cred": fake}):
                self.assertEqual(sc._mineru_key(cfg), "test-secret")
                with self.assertRaisesRegex(SourceError, "invalid_parser_url"):
                    sc._mineru_key(dict(cfg, base_url="https://example.invalid"))
                self.assertEqual(fake.CredRead.call_count, 1)
            self.assertNotIn("test-secret", (root/"services.json").read_text())
            sc.save_parser_config(root, dict(base_url="https://example.invalid"))
            self.assertFalse(sc.load_config(root)["parser"]["credential"])

    def test_only_whole_header_lines_without_embedded_conflict(self):
        title = "Alpha model for language understanding"
        raw = "arXiv:1234.56789v2  [cs.CL]  26 Jul 2019\nAlpha model for\nlanguage understanding\nAuthor"
        with patch("warpbeam.ingestion.pages", return_value=[(1, raw)]):
            self.assertTrue(intake._pdf_header_title(b"", title.lower(), raw))
            self.assertFalse(intake._pdf_header_title(b"", "alpha model", raw))
            self.assertFalse(intake._pdf_header_title(b"", "language understanding", raw))
            self.assertFalse(intake._pdf_header_title(b"", "author", raw))
            self.assertFalse(intake._pdf_header_title(b"", "different title", raw))
