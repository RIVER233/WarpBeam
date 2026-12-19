"""Offline owner workflow, grant boundaries, graph opt-in and edition regressions."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import WarpBeam, UnauthorizedError, ValidationError, mcp, pursuit
from warpbeam.contracts import SourceError
from warpbeam.library import Library, node, seed
from warpbeam.service import Service


class LibraryTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home, self.folder = self.root / "home", self.root / "files"
        self.folder.mkdir()
        self.lib = Library(self.home, "study", self.folder, self.root, True)
        self.wb = WarpBeam(self.home)

    def call(self, action, **args):
        return self.lib.dispatch(dict(action=action, **args))

    def test_scan_two_batches_and_partial_failure(self):
        for i in range(101):
            (self.folder / f"{i}.txt").write_text(f"Control sample {i}.")
        tickets = [x["ticket"] for x in self.call("scan")]
        self.assertEqual(len(tickets), 101)
        self.assertFalse(self.call("state")["docs"])
        with self.assertRaises(SourceError):
            self.call("publish", tickets=tickets)
        (self.folder / "0.txt").write_text("Changed after preview.")
        results = self.call("publish", tickets=tickets[:100]) + self.call("publish", tickets=tickets[100:])
        self.assertEqual([r.get("error") for r in results if "error" in r], ["attachment_changed"])
        self.assertEqual(len(self.call("state")["docs"]), 100)
        self.assertEqual(sum(i["operation"]=="duplicate" for i in self.call("scan")), 100)

    def test_duplicate_name_rename_and_stable_key(self):
        for directory in ("left","right"):
            folder = self.folder / directory
            folder.mkdir()
            (folder / "doc.txt").write_text(directory)
        files = self.call("scan")
        self.call("publish", tickets=[x["ticket"] for x in files])
        (self.folder / "left/doc.txt").rename(self.folder / "left/moved.txt")
        files = self.call("scan")
        new, = [r for r in files if r["operation"]=="create"]
        self.assertTrue(new["similar"])
        self.assertEqual(len(self.call("state")["docs"]), 2)
        with self.assertRaises(SourceError):
            self.call("upload", name="../doc.txt", content="")

    def test_paths_recheck_and_hidden_source(self):
        seed(self.lib)
        ids = {d["title"]: d["id"] for d in self.call("state")["docs"]}
        grant = self.wb.grant(
            "viewer", "study",
            documents=[ids["RFC6749-oauth2.txt"], ids["RFC9700-security-bcp.txt"], ids["RFC9110-http-token.txt"]],
        )
        reader = self.wb.reader(grant["token"])
        start = node("Authorization Grant")
        with self.assertRaises(UnauthorizedError):
            reader.evidence_paths(start)
        self.wb.enable_graph(grant["id"])
        paths = reader.evidence_paths(start)
        self.assertEqual(len(paths["paths"]), 1)
        self.assertNotIn(ids["RFC6750-bearer.txt"], str(paths))
        self.assertEqual(paths["contrasts"], [])
        all_paths = self.call("paths", start=start)
        self.assertEqual(len(all_paths["paths"]), 2)
        self.assertEqual(len(all_paths["contrasts"]), 1)
        self.assertEqual(all_paths["contrasts"][0]["comparison"], "different")
        for path in all_paths["paths"]:
            self.call("save", keys=[s["id"] for s in path["steps"]], versions=[1, 1])
        pending, = self.call("revise_demo")
        self.call("publish", tickets=[pending["ticket"]])
        reopened = Library(self.home, "study", self.folder, self.root)
        self.assertEqual(sorted(n["current"] for n in reopened.state()["notes"]), [False, True])
        self.assertEqual(len(reopened.dispatch(dict(action="paths", start=start))["paths"]), 1)
        self.wb.revoke(grant["id"])
        with self.assertRaises(UnauthorizedError):
            reader.evidence_paths(start)

    def test_mcp_graph_explicit_and_scoped(self):
        seed(self.lib)
        grant = self.wb.grant("viewer", "study")
        def request(enabled, tool="evidence_paths", **args):
            s = mcp.Session(Service(self.home), grant["token"], graph=enabled)
            s.phase = "ready"
            return s.dispatch(dict(id=1, jsonrpc="2.0", method="tools/call",
                                   params=dict(name=tool, arguments=args)))
        start = node("Authorization Grant")
        self.assertIn("error", request(False, start=start))
        self.assertTrue(request(True, start=start)["result"]["isError"])
        self.wb.enable_graph(grant["id"])
        data = request(True, start=start)["result"]["structuredContent"]
        self.assertEqual(len(data["neighbors"]), 1)
        self.assertEqual(len(data["paths"]), 2)
        self.assertTrue(request(True, start=start, limit=100)["result"]["isError"])
        cands = request(True, tool="discover_candidates", limit=10)["result"]["structuredContent"]
        self.assertEqual(cands["schema"], "candidates/1")
        self.assertTrue(any(c["signal"] == "citation" and c["bridge"] == "RFC 6749" for c in cands["candidates"]))
        listed = mcp.Session(Service(self.home), grant["token"], graph=True)
        listed.phase = "ready"
        tool_names = [t["name"] for t in listed.dispatch(dict(id=2, jsonrpc="2.0", method="tools/list", params={}))["result"]["tools"]]
        self.assertIn("investigate_evidence", tool_names)
        self.assertIn("investigate_evidence", [t["name"] for t in self.wb.reader(grant["token"]).tool_specs(include_graph=True)])

    def test_workbench_and_mcp_two_hop_investigate(self):
        self.wb.ingest_text("study", "rfc-a", 1, "RFC 4271 defines Border Gateway Protocol routing tables.")
        self.wb.ingest_text("study", "rfc-b", 1, "RFC 6480 defines RPKI origin validation extending RFC 4271.")
        self.wb.ingest_text("study", "rfc-c", 1, "RFC 8205 specifies BGPsec path signatures built on RFC 6480.")
        self.wb.ingest_text("study", "rfc-coffee", 1, "RFC 2324 describes Hyper Text Coffee Pot Control Protocol.")
        ref_a = self.call("passages", doc="rfc-a")[0]["ref"]
        ref_coffee = self.call("passages", doc="rfc-coffee")[0]["ref"]
        # Workbench default investigate uses 2-hop provenance expansion
        inv = self.call("investigate", ref=ref_a)
        self.assertEqual(inv["hops"], 2)
        self.assertEqual(inv["status"], "needs_review")
        by_doc = {r["doc_id"]: r for r in inv["results"]}
        self.assertEqual(by_doc["rfc-b"]["hops"], 1)
        self.assertEqual(by_doc["rfc-c"]["hops"], 2)
        self.assertEqual(len(by_doc["rfc-c"]["path"]), 2)
        # Unrelated zero-path distractor abstains cleanly
        inv_coffee = self.call("investigate", ref=ref_coffee)
        self.assertEqual(inv_coffee["status"], "insufficient_evidence")
        # MCP --graph investigate_evidence respects scoped allowlist (hiding bridge rfc-b hides rfc-c too)
        full_grant = self.wb.grant("full", "study")
        lim_grant = self.wb.grant("lim", "study", documents=["rfc-a", "rfc-c"])
        def call_mcp(token, enabled=True, **args):
            s = mcp.Session(Service(self.home), token, graph=enabled)
            s.phase = "ready"
            return s.dispatch(dict(id=1, jsonrpc="2.0", method="tools/call",
                                   params=dict(name="investigate_evidence", arguments=args)))
        self.assertIn("error", call_mcp(full_grant["token"], enabled=False, ref=ref_a))
        full_res = call_mcp(full_grant["token"], ref=ref_a, hops=2, limit=5)["result"]["structuredContent"]
        self.assertIn("rfc-c", [r["doc_id"] for r in full_res["results"]])
        lim_res = call_mcp(lim_grant["token"], ref=ref_a, hops=2, limit=5)["result"]["structuredContent"]
        self.assertNotIn("rfc-b", str(lim_res))
        self.assertEqual(lim_res["status"], "insufficient_evidence")
        # Withdrawing rfc-a makes the old ref fail closed in MCP
        self.wb.withdraw("study", "rfc-a", 2)
        self.assertTrue(call_mcp(full_grant["token"], ref=ref_a, hops=2)["result"]["isError"])

    def test_sdk_domain_and_rejected_bytes(self):
        with self.assertRaises(ValidationError):
            self.wb.ingest_text("study","bad",-1,"Rejected text")
        self.assertFalse((self.home/"objects").exists())
        self.wb.ingest_text("study","one",1,"Example text.")
        user = self.wb.reader(self.wb.grant("example","study")["token"])
        hit = user.search("Example", domain="study")["results"][0]
        self.assertTrue(user.read(hit["ref"],domain="study")["passages"])
        self.assertEqual(user.resolve(hit["ref"],domain="study")["text"],"Example text.")
        with self.assertRaises(UnauthorizedError):
            user.search("Example",domain="other")
        for claim in ({"id":"x"}, {"id":"x","requires":1}):
            with self.assertRaises(ValidationError):
                user.audit_report([hit["ref"]],[claim])

    def test_scoped_expansion(self):
        self.wb.ingest_text("study","one",1,"Example text.")
        self.wb.ingest_text("study","two",1,"\n\n".join("Item %d"%i for i in range(2000)))
        token = self.wb.grant("test","study")["token"]
        ref = self.wb.reader(token).search("Example")["results"][0]["ref"]
        with self.assertRaisesRegex(SourceError,"narrow_scope"):
            pursuit.search(self.home, token, dict(query="text"))
        hits = pursuit.search(self.home,token,dict(query="text",within=ref))["results"]
        self.assertEqual([h["ref"] for h in hits], [ref])

    def test_context_hierarchy_and_review(self):
        for i, pattern in enumerate(("{}", "# {}\n\n## Notices")):
            doc = "notice"+str(i)
            for revision, heading in enumerate(("全体分支机构","仅沿海分支机构"), 1):
                self.wb.ingest_text("study",doc,revision,pattern.format(heading)+"\n\nReport monthly.")
                ref = self.call("passages",doc=doc)[-1]["ref"]
                if revision == 1:
                    pin = self.call("pin",ref=ref,title="Monthly",author="test",date="2022-01-01")
            self.call("select",ref=ref,project=pin["project"],seq=1,author="test",
                      relation="revision",published="2023-01-01",effective="2023-01-01")
            args = dict(project=pin["project"],date="2024-01-01")
            diff = self.call("compare",**args)
            self.assertEqual(diff["items"][0]["change"], "context")
            self.assertEqual(diff["review"][0]["priority"], "first")
            self.call("decide", **args, ticket=diff["ticket"],author="test",decision="defer")
            with self.assertRaisesRegex(SourceError, "conflict"):
                self.call("decide", **args, ticket=diff["ticket"],author="test",decision="retain")

    def test_plain_text_unknown_context_flag(self):
        self.wb.ingest_text("study", "plain", 1, "Ordinary sentence without heading.")
        ref1 = self.call("passages", doc="plain")[0]["ref"]
        pin = self.call("pin", ref=ref1, title="Plain claim", author="test", date="2022-01-01")
        self.wb.ingest_text("study", "plain", 2, "Ordinary sentence without heading.")
        ref2 = self.call("passages", doc="plain")[0]["ref"]
        self.call("select", ref=ref2, project=pin["project"], seq=1, author="test",
                  relation="revision", published="2023-01-01", effective="2023-01-01")
        diff = self.call("compare", project=pin["project"], date="2024-01-01")
        self.assertEqual(diff["items"][0]["change"], "identical")
        self.assertTrue(diff["items"][0].get("context_unknown"))

    def test_markdown_assets_header_chunking_and_reader_api(self):
        md = (
            "# Mesoscopic Mortar Study\n\n"
            "This study introduces a Laguerre packing model.\n\n"
            "## Experimental Parameters\n\n"
            "Table 1: Mortar mix design parameters.\n\n"
            "| Mix ID | Sand Fraction (%) | Water-Cement Ratio | Strength (MPa) |\n"
            "| --- | --- | --- | --- |\n"
            "| M1 | 45.0 | 0.42 | 52.3 |\n"
            "| M2 | 52.0 | 0.38 | 61.8 |\n\n"
            "$$\n\\phi = \\frac{V_s}{V_t}\n$$\n\n"
            "Fig. 1: Cross-section of irregular sand particles generated by Laguerre tessellation.\n"
        )
        (self.folder / "mortar.md").write_text(md, encoding="utf-8")
        items = self.call("scan")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "ready")
        self.assertEqual(items[0]["media_type"], "text/markdown")
        self.call("publish", tickets=[items[0]["ticket"]])
        doc_id = self.call("state")["docs"][0]["id"]
        doc = self.call("document", doc=doc_id)
        self.assertEqual(doc["media_type"], "text/markdown")
        self.assertIn("Laguerre packing model", doc["raw_text"])
        asset_types = {a["asset_type"] for a in doc["assets"]}
        self.assertTrue({"table", "formula", "figure"} <= asset_types)
        table_asset = next(a for a in doc["assets"] if a["asset_type"] == "table")
        self.assertEqual(table_asset["headers"][:2], ["Mix ID", "Sand Fraction (%)"])
        self.assertTrue(any(o["section"] == "Experimental Parameters" for o in doc["outline"]))
        raw = self.call("raw_doc", doc=doc_id)
        self.assertEqual(raw["media_type"], "text/markdown")

    def test_pdf_note_unconfirmed_title_and_line_number_cleanup(self):
        from unittest.mock import patch
        from warpbeam.ingestion import clean_pdf_text

        noisy = (
            "Generation of Irregular Sand Particles 1\n"
            "2\n"
            "Wenjian He, Kai Li 3\n"
            "4\n"
            "Abstract 5\n"
            "This study presents a three -dimensional mesoscopic model. 6\n"
        )
        cleaned = clean_pdf_text(noisy)
        self.assertIn("three-dimensional", cleaned)
        self.assertNotIn("\n2\n", cleaned)
        self.assertNotIn("Particles 1", cleaned)

        good_pdf = self.folder / "ParaViewGettingStarted.pdf"
        good_pdf.write_bytes(b"%PDF-1.4\nstub")
        bad_pdf = self.folder / "scan_only.pdf"
        bad_pdf.write_bytes(b"%PDF-1.4\nempty")

        def fake_pages(media, payload):
            if b"empty" in payload:
                return [(1, "")]
            return [(1, "Cover Image Only\n\nParaView is an open-source visualization tool.")]

        with patch("warpbeam.ingestion.pages", side_effect=fake_pages), \
                patch("warpbeam.intake.pdf_title", return_value="Unmatched Embedded PDF Metadata Title"):
            items = self.call("scan")
        by_name = {i["name"]: i for i in items}
        self.assertEqual(by_name["ParaViewGettingStarted.pdf"]["status"], "ready")
        self.assertIn("unconfirmed_pdf_title", by_name["ParaViewGettingStarted.pdf"]["warnings"])
        self.assertEqual(by_name["scan_only.pdf"]["status"], "blocked")
        self.assertIn("no_searchable_text", by_name["scan_only.pdf"]["reasons"])

    def test_quick_accept_and_dismiss_inbox_candidates(self):
        self.wb.ingest_text("study", "rfc-a", 1, "RFC 4271 defines Border Gateway Protocol routing tables.")
        self.wb.ingest_text("study", "rfc-b", 1, "RFC 6480 defines RPKI origin validation extending RFC 4271.")
        cands = self.call("candidates", limit=5)["candidates"]
        self.assertTrue(cands)
        first = cands[0]
        accepted = self.call("quick_accept", candidate=first, author="owner")
        self.assertEqual(accepted["status"], "accepted")
        state = self.call("state")
        self.assertTrue(any(l["id"] == accepted["id"] and l["decision"] == "accepted" for l in state["links"]))
        key = "|".join([first["signal"], first["bridge"], first["source_ref"], first["target_ref"]])
        self.call("dismiss_candidate", key=key)
        self.assertIn(key, self.call("state")["dismissed"])
        self.call("restore_dismissed")
        self.assertEqual(self.call("state")["dismissed"], [])

    def test_pdf_render_page_and_bbox_coords(self):
        import importlib.util
        try:
            from integration.test_pdf import fixture
        except ImportError:
            from tests.integration.test_pdf import fixture

        if importlib.util.find_spec("pypdf") is None:
            return
        pdf_bytes = fixture(b"Laguerre packing 42 MPa")
        (self.folder / "paper.pdf").write_bytes(pdf_bytes)
        items = self.call("scan")
        self.call("publish", tickets=[items[0]["ticket"]])
        doc_id = self.call("state")["docs"][0]["id"]
        doc = self.call("document", doc=doc_id)
        self.assertEqual(doc["page_count"], 2)
        self.assertTrue(doc["passages"][0]["bbox"])
        rendered = self.call("render_page", doc=doc_id, page=2, highlight="Laguerre packing")
        if self.call("state")["capabilities"]["bbox_highlight"]:
            self.assertTrue(rendered["supported"])
            self.assertEqual(rendered["page"], 2)
            self.assertEqual(rendered["page_count"], 2)
            self.assertTrue(rendered["image_b64"])
            self.assertTrue(rendered["boxes"])
        else:
            self.assertFalse(rendered["supported"])

    def test_service_config_masking_and_clear(self):
        from unittest.mock import patch

        saved = self.call("save_parser", parser={
            "provider": "mineru", "base_url": "https://mineru.net", "api_key": "sk-parser-secret-1234", "mode": "vlm",
        })
        self.assertEqual(saved["parser"]["provider"], "mineru")
        self.assertTrue(saved["parser"]["has_api_key"])
        self.assertNotIn("sk-parser-secret-1234", str(saved))

        # dsh-style provider registry + multi-protocol + masked keys + live model discovery
        cfg = self.call("upsert_provider", provider={
            "id": "google", "name": "Google Gemini", "protocol": "google-generative-ai",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key": "AIza-test-gemini-9999", "models": ["gemini-4-hydrogen"],
        })
        self.assertEqual(cfg["bindings"]["proposal"], {"provider": "google", "model": "gemini-4-hydrogen"})
        self.assertNotIn("AIza-test-gemini-9999", str(cfg))
        self.assertNotIn("AIza-test-gemini-9999", str(self.call("state")))

        # Live model discovery probe (mocked Gemini /models response)
        with patch("warpbeam.services_config._http_json", return_value={
            "models": [{"name": "models/gemini-4-hydrogen", "supportedGenerationMethods": ["generateContent"]}]
        }):
            probed = self.call("fetch_models", probe={"id": "google"})
        self.assertEqual(probed["models"], ["gemini-4-hydrogen"])

        # Empty api_key preserves existing secret; clear_api_key wipes it
        again = self.call("save_parser", parser={"provider": "mineru", "api_key": ""})
        self.assertTrue(again["parser"]["has_api_key"])
        cleared = self.call("save_parser", parser={"provider": "mineru", "clear_api_key": True})
        self.assertFalse(cleared["parser"]["has_api_key"])

        # Deleting provider clears bound task roles cleanly
        after_del = self.call("delete_provider", id="google")
        self.assertEqual(after_del["providers"], [])
        self.assertEqual(after_del["bindings"]["proposal"]["provider"], "")

    def test_external_pdf_reparse_and_high_iq_proposals(self):
        import importlib.util
        import json
        from unittest.mock import patch
        try:
            from integration.test_pdf import fixture
        except ImportError:
            from tests.integration.test_pdf import fixture

        if importlib.util.find_spec("pypdf") is None:
            return
        (self.folder / "ogeo.pdf").write_bytes(fixture(b"Broken formula I = e sqrt m"))
        items = self.call("scan")
        self.call("publish", tickets=[items[0]["ticket"]])
        doc_id = self.call("state")["docs"][0]["id"]
        self.call("save_parser", parser={"provider": "mistral_ocr", "api_key": "sk-ocr-test", "mode": "mistral-ocr-latest"})
        self.call("upsert_provider", provider={
            "id": "google", "name": "Google Gemini", "protocol": "google-generative-ai",
            "base_url": "https://generativelanguage.googleapis.com/v1beta",
            "api_key": "AIza-test", "models": ["gemini-4-hydrogen", "gemini-flash-lite"],
        })
        self.call("save_bindings", bindings={
            "proposal": {"provider": "google", "model": "gemini-4-hydrogen"},
            "ingest": {"enabled": True, "provider": "google", "model": "gemini-flash-lite"},
        })
        fake_parsed = {
            "pages": [(2, "## Experimental Setup\n\nTable 2")],
            "blocks": [
                {"page": 2, "type": "title", "text": "## Experimental Setup", "bbox": [0.1, 0.08, 0.5, 0.12]},
                {
                    "page": 2, "type": "table", "bbox": [0.1, 0.15, 0.9, 0.4],
                    "text": "Table 2: Specimen Dimensions.\n<table><tr><th>Parameter</th><th>Value</th><th>Unit</th></tr><tr><td>Loading rate</td><td>0.01</td><td>m/s</td></tr></table>",
                },
                {
                    "page": 2, "type": "formula", "bbox": [0.2, 0.45, 0.8, 0.55],
                    "text": "$$\nI = \\dot{\\epsilon} \\sqrt{\\frac{m}{P d_{\\min}}} < 10^{-3}\n$$",
                },
                {
                    "page": 2, "type": "figure", "bbox": [0.15, 0.6, 0.85, 0.85],
                    "text": "Fig. 6: Three-point bending test geometry.",
                    "image_key": "fig6.png",
                },
                {
                    "page": 2, "type": "text", "bbox": [0.1, 0.88, 0.9, 0.95],
                    "text": "RFC 4271 reference note for cross-doc bridge.",
                },
            ],
            "media": {"fig6.png": ("image/png", b"\x89PNG\r\n\x1a\nstub-png-bytes")},
        }
        destination = "https://api.mistral.ai/v1/ocr"
        with patch("warpbeam.services_config.parse_pdf_external", side_effect=[[(1,"7319")],fake_parsed]):
            probe = self.call("probe_parser", confirm_sample=True, destination=destination)
            doc = self.lib.document(doc_id)
            args = dict(doc=doc_id, rev=doc["rev"], sha256=doc["sha256"])
            draft = self.call("preview_parse", **args, mode="external", confirm_file=True, **probe)
            rep = self.call("apply_parse", **args, ticket=draft["ticket"])
        self.assertEqual(rep["provider"], "mistral_ocr")
        self.assertEqual(rep["images"], 1)
        self.assertGreaterEqual(rep["assets"], 3)
        doc = self.call("document", doc=doc_id)
        self.assertEqual(doc["parsed_provider"], "mistral_ocr")
        self.assertTrue({"table", "formula", "figure"} <= {a["asset_type"] for a in doc["assets"]})
        tbl = next(a for a in doc["assets"] if a["asset_type"] == "table")
        self.assertEqual(tbl["headers"], ["Parameter", "Value", "Unit"])
        fig = next(a for a in doc["assets"] if a["asset_type"] == "figure")
        self.assertTrue(fig["has_image"])
        self.assertEqual(fig["bbox"], [0.15, 0.6, 0.85, 0.85])
        # On-demand single resource fetch returns the exact figure bytes without bloating document()
        res_fig = self.call("get_resource", ref=fig["ref"], include_image=True)
        self.assertTrue(res_fig["image_urls"][0].startswith("data:image/png;base64,"))

        # Add second doc via managed import to trigger candidate + high-IQ proposal + optional ingest concepts
        (self.folder / "rfc-bridge.txt").write_text("RFC 4271 defines BGP routing tables and baseline constraints.", encoding="utf-8")
        new_items = [i for i in self.call("scan") if i["operation"] == "create"]
        self.call("publish", tickets=[i["ticket"] for i in new_items])
        fake_prop = json.dumps({"items": [{
            "index": 0,
            "headline": "两份资料通过 RFC 4271 锚点存在边界条件对比",
            "why": "建议核验实验加载速率与规范前提是否一致。",
            "relation": "边界差异",
            "risk_note": "核对惯性数 I < 10^-3 条件",
        }]})
        with patch("warpbeam.services_config.call_provider_chat", return_value=fake_prop):
            res = self.call("ai_discover", limit=5)
        self.assertEqual(res["model"], "gemini-4-hydrogen")
        self.assertEqual(len(res["cards"]), 1)
        self.assertEqual(res["cards"][0]["risk_note"], "核对惯性数 I < 10^-3 条件")

        fake_concepts = json.dumps({"items": [{"i": 0, "terms": ["Laguerre tessellation", "inertial number"]}]})
        with patch("warpbeam.services_config.call_provider_chat", return_value=fake_concepts):
            ext = self.call("ai_extract_concepts", doc=doc_id)
        self.assertGreaterEqual(ext["added"], 1)
        # Ensure concept extraction NEVER wrote into approved graph_links
        self.assertEqual(self.call("state")["links"], [])

    def test_delete_doc_impact_withdraw_and_restore(self):
        (self.folder / "alpha.txt").write_text("Alpha defines K. K means stiffness.", encoding="utf-8")
        items = self.call("scan")
        self.call("publish", tickets=[items[0]["ticket"]])
        doc_id = self.call("state")["docs"][0]["id"]
        ref = self.call("passages", doc=doc_id)[0]["ref"]
        self.call("pin", title="Alpha claim", date="2026-01-01", author="owner", ref=ref)
        impact = self.call("delete_impact", doc=doc_id)
        self.assertEqual(impact["id"], doc_id)
        self.assertEqual(impact["pins"], 1)
        res = self.call("delete_doc", doc=doc_id)
        self.assertTrue(res["deleted"])
        self.assertEqual(self.call("state")["docs"], [])
        self.assertTrue(self.call("state")["pins"][0]["stale"])
        # Re-scanning the same file cleanly offers restore
        again = self.call("scan")
        self.assertEqual(again[0]["operation"], "restore")
        self.call("publish", tickets=[again[0]["ticket"]])
        self.assertEqual(len(self.call("state")["docs"]), 1)

    def test_paper_schema_mcp_progressive_disclosure_and_inbox_flow(self):
        md_a = (
            "# Laguerre Packing\n\n"
            "Table 1: Mix.\n\n| ID | Ratio |\n| --- | --- |\n| M1 | 0.42 |\n\n"
            "RFC 4271 provides the baseline constraint for packing stability."
        )
        md_b = "# Bending Fracture\n\nRFC 4271 baseline requires inertial number below 1e-3."
        md_secret = "# Secret Draft\n\nInternal confidential note."
        for fname, body in (("a.md", md_a), ("b.md", md_b), ("secret.md", md_secret)):
            (self.folder / fname).write_text(body, encoding="utf-8")
        items = self.call("scan")
        self.call("publish", tickets=[i["ticket"] for i in items])
        docs = {d["title"]: d["id"] for d in self.call("state")["docs"]}

        # Scoped reader sees ONLY a.md and b.md (never secret.md)
        grant = self.wb.grant("gemini-agent", "study", documents=[docs["a.md"], docs["b.md"]], suggest=True)
        self.wb.enable_graph(grant["id"])

        def mcp_call(tool, **args):
            s = mcp.Session(Service(self.home), grant["token"], graph=True, discovery=True)
            s.phase = "ready"
            return s.dispatch(dict(id=1, jsonrpc="2.0", method="tools/call", params=dict(name=tool, arguments=args)))["result"]

        # Step 1: list_documents returns compact Paper Schema cards with zero leak of secret.md
        listed = mcp_call("list_documents", limit=10)["structuredContent"]
        self.assertEqual(listed["schema"], "paper_schema/1")
        self.assertEqual(listed["count"], 2)
        self.assertNotIn(docs["secret.md"], str(listed))
        doc_a_card = next(d for d in listed["documents"] if d["doc_id"] == docs["a.md"])
        self.assertEqual(doc_a_card["asset_counts"]["table"], 1)
        tbl_ref = doc_a_card["assets"][0]["ref"]

        # Step 3: get_resource retrieves single table cleanly, fails closed on hidden doc
        res = mcp_call("get_resource", ref=tbl_ref, include_image=False)["structuredContent"]
        self.assertEqual(res["asset_type"], "table")
        self.assertEqual(res["headers"], ["ID", "Ratio"])
        self.assertTrue(mcp_call("get_resource", doc_id=docs["secret.md"], ordinal=0)["isError"])

        # Step 4: propose_finding rejects hallucinated quote & hidden ref, queues valid grounded proposal
        src_ref = self.call("passages", doc=docs["a.md"])[-1]["ref"]
        tgt_ref = self.call("passages", doc=docs["b.md"])[-1]["ref"]
        self.assertTrue(mcp_call(
            "propose_finding",
            headline="Fake", why="Hallucinated", source_ref=src_ref, verbatim_quote="this text does not exist",
        )["isError"])
        prop = mcp_call(
            "propose_finding",
            headline="Laguerre 填充与弯曲断裂共享 RFC 4271 基线约束",
            why="两者均依赖 RFC 4271，需核验准静态惯性数前提。",
            relation="边界对比",
            risk_note="核对 inertial number < 1e-3",
            source_ref=src_ref,
            target_ref=tgt_ref,
            verbatim_quote="RFC 4271 provides the baseline constraint for packing stability.",
            left_concept="Laguerre Packing",
            right_concept="Bending Fracture",
        )["structuredContent"]
        self.assertEqual(prop["status"], "pending_owner_review")
        # Proposal NEVER auto-entered approved graph_links
        self.assertEqual(self.call("state")["links"], [])
        self.assertEqual(len(self.call("state")["proposals"]), 1)

        # Owner 1-click accepts proposal into approved graph
        acc = self.call("accept_proposal", id=prop["id"], author="owner")
        self.assertEqual(acc["status"], "accepted")
        self.assertEqual(len(self.call("state")["links"]), 1)
        self.assertEqual(self.call("state")["proposals"], [])

        # One-click MCP setup helper produces a working scoped token
        setup = self.call("issue_mcp_setup", agent="dsh-agent", ttl=3600)
        s2 = mcp.Session(Service(self.home), setup["token"], graph=True, discovery=True)
        s2.phase = "ready"
        tlist = s2.dispatch(dict(id=2, jsonrpc="2.0", method="tools/list", params={}))["result"]["tools"]
        names = {t["name"] for t in tlist}
        self.assertTrue({"list_documents", "get_resource", "propose_finding", "investigate_evidence"} <= names)
