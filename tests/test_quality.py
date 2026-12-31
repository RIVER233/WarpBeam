"""Owner-only PDF quality, transport, rollback and corpus-independent regressions."""
import base64
import hashlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import patch

from warpbeam import document_quality as q, ingestion, parse_results, services_config as sc
from warpbeam.contracts import SourceError
from warpbeam.library import Library


def archive(items, **extra):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("result_content_list.json", json.dumps(items))
        for name, data in extra.items():
            z.writestr(name,data)
    return buf.getvalue()


def encode(data):
    return base64.b64encode(data).decode()


class Blocks(unittest.TestCase):
    def test_short_repeated_text_is_advisory(self):
        notice = "© 2020 Example"
        report = q.summarize(2, [], {1: notice, 2: "  © 2020  Example "})
        self.assertEqual([row["flags"] for row in report["pages"]], [["repeated_text"]] * 2)
        self.assertEqual((report["covered"], report["ocr"]), (2, []))
        for rows in ([notice], [notice, "Body"], ["", ""], ["a" * 101] * 2):
            summary = q.summarize(len(rows), [], dict(enumerate(rows, 1)))
            self.assertFalse(any("repeated_text" in row["flags"] for row in summary["pages"]))

    def test_mineru_v2(self):
        source = b"fixture"
        sha = hashlib.sha256(source).hexdigest()
        def parse(pages, **extra):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("paper_origin.pdf", source)
                z.writestr("paper_content_list_v2.json", json.dumps(pages))
                for name, data in extra.items():
                    z.writestr(name, data)
            return parse_results.load(buf.getvalue(), sha, 2)

        spans = [dict(type="text", content="Dose "), dict(type="equation_inline", content="x")]
        table = dict(type="table", bbox=[100, 200, 500, 600],
                     content=dict(table_caption=spans, html="<td>10</td>", image_source=dict(path="a.png")))
        pages = [[], [dict(type="paragraph", content=dict(paragraph_content=spans)), table]]
        extra = {"a.png": b"\x89PNG\r\n\x1a\nfixture"}
        result = parse(pages, **extra)
        self.assertEqual(result["version"], "mineru-content-list/2")
        text, block = result["blocks"]
        self.assertEqual(text["text"], "Dose x")
        self.assertEqual(block, dict(type="table", page=2, text="Dose x\n<td>10</td>",
                                     image_key="a.png", bbox=[.1, .2, .5, .6]))
        with self.assertRaisesRegex(SourceError, "invalid_page"):
            parse(pages[1:], **extra)
        with self.assertRaisesRegex(SourceError, "missing_asset"):
            parse(pages)
        with self.assertRaisesRegex(SourceError, "invalid_asset_path"):
            table["content"]["image_source"]["path"] = "../a.png"
            parse(pages, **extra)
        legacy = json.dumps([dict(type="text", page_idx=0, text="legacy")])
        self.assertEqual(parse(pages, **{"paper_content_list.json": legacy})["blocks"][0]["text"], "legacy")

    def test_signed_upload_has_no_form_header(self):
        import urllib.request
        req = urllib.request.Request("https://example.org/signed", method="PUT", data=b"pdf")
        handler = sc._SignedUpload()
        urllib.request.build_opener(handler)
        handler.https_request(req)
        self.assertFalse(req.has_header("Content-type"))
        self.assertEqual(req.get_header("Content-length"), "3")

    def test_quota_racing_writers(self):
        from concurrent.futures import ThreadPoolExecutor
        from warpbeam import parse_usage as usage
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            usage.set_limits(home,"mineru",1,3)
            def run(k):
                try:
                    with usage.SourceStore(home).connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        usage.reserve(db,"mineru",("test",k,"cfg"),k,2)
                    return "reserved"
                except SourceError as error:
                    return str(error)
            with ThreadPoolExecutor(2) as pool:
                self.assertCountEqual(pool.map(run,["a","b"]),["reserved","parser_budget_exceeded"])
            self.assertEqual(usage.inventory(home,"mineru")["reserved_pages"],2)

    def test_numeric_columns(self):
        for raw in ("10\n11\n12\n13","A 10\nB 11\nC 12\nD 13","1\n2\n3\n4\n5\n6"):
            self.assertEqual(raw, ingestion.clean_pdf_text(raw))

    def test_html_rows_and_long_math(self):
        rows = [f"<tr><td>{i}</td><td>{i}.25 MPa</td></tr>" for i in range(200)]
        header = "<table><thead><tr><th>ID</th><th>Stress</th></tr></thead><tbody>"
        footer = "</tbody></table>"
        formula = "$$F="+"x+"*2200+"10 N$$"
        parts = ingestion.extract_from_structured_blocks([
            dict(type="table",page=7,text=header+"".join(rows)+footer),
            dict(type="formula",page=8,text=formula)])
        self.assertGreater(len(parts),2)
        self.assertEqual((parts[-1].page,parts[-1].text),(8,formula))
        rebuilt = []
        for p in parts[:-1]:
            self.assertEqual((p.page,p.headers),(7,("ID","Stress")))
            self.assertTrue(p.text.startswith(header) and p.text.endswith(footer))
            rebuilt += re.findall("<tr>.*?</tr>",p.text[len(header):-len(footer)])
        self.assertEqual(rebuilt,rows)
        md = ingestion.extract_from_markdown_pages([(8,formula)])
        self.assertEqual((len(md),md[0].text),(1,formula))

    def test_flags(self):
        parts = ingestion.extract_from_structured_blocks([
            dict(page=1,type="table",text="<table><tr><td>12</td><td>13</td></tr></table>"),
            dict(page=2,type="figure",text="Fig. 2: A, B"),dict(page=3,type="formula",text="F =")])
        result = q.summarize(4,parts,{1:"12",2:"Fig. 2",3:"F =",4:"\ufffd"})
        self.assertEqual([row["flags"] for row in result["pages"]],
                         [["missing_header"],["unbound_caption"],["broken_formula"],["garbled"]])

    def test_archive_rejections(self):
        sha = hashlib.sha256(b"pdf").hexdigest()
        item = dict(type="image",page_idx=0,img_path="fig.png")
        good = {"doc_origin.pdf":b"pdf"}
        for code, extra in [("invalid_asset_path",{"../fig.png":b"bad"}), ("source_mismatch",{}),
                            ("missing_asset",good), ("source_mismatch",{"doc_origin.pdf":b"other"})]:
            with self.subTest(code=code),self.assertRaisesRegex(SourceError,code):
                parse_results.load(archive([item],**extra),sha,1)
        blob = archive([item],**good)
        for k in ("LIMIT","EXPANDED"):
            with patch.object(parse_results,k,1),self.assertRaisesRegex(SourceError,"result_too_large"):
                parse_results.load(blob,sha,1)

    def test_transport_errors(self):
        for ex,code in [(TimeoutError(),"parser_timeout")]+[
                (urllib.error.HTTPError("https://example.invalid",status,"secret",{},None),error)
                for status,error in [(401,"parser_auth"),(403,"parser_auth"),(429,"parser_quota")]]:
            with patch("urllib.request.OpenerDirector.open",side_effect=ex),self.assertRaisesRegex(SourceError,"^"+code+"$"):
                sc.parse_pdf_external("sample.pdf",b"sample",dict(provider="mineru",api_key="dummy"))

    def test_ocr_dependencies(self):
        with patch("shutil.which",return_value=None),self.assertRaisesRegex(SourceError,"ocr_unavailable"):
            q.local_ocr(b"", "eng")
        with patch("shutil.which",return_value="bin"),patch.object(q,"_run",return_value=b"eng"),self.assertRaisesRegex(SourceError,"ocr_language_missing"):
            q.local_ocr(b"", "chi_sim")

    def test_ocr_chinese_words_keep_lines_numbers_and_units(self):
        words = [(1, "负"), (1, "泊"), (1, "松"), (1, "比"), (2, "强"), (2, "度"), (2, "13"), (2, "MPa")]
        tsv = "\n".join(f"5\t1\t1\t1\t{line}\t1\t0\t0\t0\t0\t97\t{w}" for line,w in words).encode()
        with patch.object(q, "_run", side_effect=[b"image", tsv]):
            text, _ = q._recognize("renderer", "ocr", "sample.pdf", 1, "chi_sim+eng")
        self.assertEqual(text, "负泊松比\n强度 13 MPa")


@unittest.skipUnless(importlib.util.find_spec("pypdf"),"requires PDF profile")
class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root/"docs"
        self.folder.mkdir()
        self.lib = Library(self.root/"home","test",self.folder,self.root)
        self.data = q.sample()
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.dest = "https://mineru.net"

    def call(self, action, **kw):
        return self.lib.dispatch(dict(action=action,**kw))

    def publish(self):
        (self.folder/"sample.pdf").write_bytes(self.data)
        item, = self.call("scan")
        doc, = self.call("publish",tickets=[item["ticket"]])
        return dict(doc=doc["doc_id"],rev=1,sha256=self.sha)

    def imported(self, args, **patches):
        result = dict(schema="paper_schema/1",source_sha256=self.sha,
                      blocks=[dict(type="formula",text="F = 12 N",page=1)])
        result.update(patches)
        return self.call("preview_parse",**args,mode="import",content=encode(json.dumps(result).encode()))

    def test_batch_states_and_zero_evidence(self):
        from pypdf import PdfWriter
        from integration.test_pdf import fixture
        for encrypted in [False,True]:
            writer = PdfWriter()
            writer.add_blank_page(200,200)
            if encrypted:
                writer.encrypt("dummy")
            writer.write(self.folder/("encrypted.pdf" if encrypted else "scan.pdf"))
        (self.folder/"mixed.pdf").write_bytes(fixture(b"searchable"))
        (self.folder/"valid.pdf").write_bytes(self.data)
        (self.folder/"broken.pdf").write_bytes(b"%PDF-1.4\nbroken")
        rows = {i["name"]:i for i in self.call("scan")}
        self.assertEqual(rows["encrypted.pdf"]["reasons"],["encrypted_pdf"])
        self.assertEqual(rows["broken.pdf"]["reasons"],["invalid_pdf"])
        self.assertEqual(rows["mixed.pdf"]["quality"]["ocr"],[1])
        self.assertEqual(rows["valid.pdf"]["quality"]["status"],"text")
        self.assertEqual(rows["scan.pdf"]["quality"]["status"],"pending_ocr")
        self.call("publish",tickets=[i["ticket"] for i in rows.values() if i["status"]=="ready"])
        docs = self.lib.state()["docs"]
        self.assertEqual(len(docs),3)
        scan, = [d for d in docs if d["pending_ocr"]]
        self.assertEqual(self.lib.document(scan["id"])["passages"],[])
        self.assertEqual(len(self.lib.store.search("searchable")["results"]),1)
        from warpbeam import projection, passage_index
        from test_projection import Encoder
        self.assertEqual(projection.sync(self.lib.home,"test",Encoder())["indexed"],2)
        passage_index.sync(self.lib.home,"test",Encoder())
        with self.lib.store.connect() as db:
            self.assertNotIn(scan["id"],projection._heads(db,"test"))
            db.execute("DELETE FROM passages WHERE page=2")
            with self.assertRaisesRegex(SourceError,"index_integrity"):
                list(projection._texts(db,projection._heads(db,"test")))

    def test_preview_cancel_rollback_and_stale_reference(self):
        a = self.publish()
        def representation():
            with self.lib.store.connect() as db:
                return db.execute("SELECT representation_id FROM representations").fetchone()[0]

        initial = representation()
        self.assertIn("7319",self.call("original_page",**a,page=1)["text"])
        ref = self.lib.document(a["doc"])["passages"][0]["ref"]
        draft = self.imported(a)
        self.assertIn("7319",draft["changes"][0]["before"])
        self.call("cancel_parse",**a,ticket=draft["ticket"])
        with self.assertRaisesRegex(SourceError,"conflict"):
            self.call("apply_parse",**a,ticket=draft["ticket"])
        self.assertTrue(self.lib.store.search("7319")["results"])
        draft = self.imported(a)
        self.call("apply_parse",**a,ticket=draft["ticket"])
        with self.assertRaisesRegex(SourceError,"unresolved"):
            self.call("get_resource",ref=ref)
        self.assertFalse(self.lib.store.search("7319")["results"])
        self.assertNotEqual(initial, representation())
        self.call("rollback_parse",**a,id=draft["id"])
        self.assertEqual(initial, representation())
        self.assertTrue(self.call("get_resource",ref=ref))
        self.assertTrue(self.lib.store.search("7319")["results"])
        with self.assertRaisesRegex(SourceError,"conflict"):
            self.call("rollback_parse",**a,id=draft["id"])

    def test_reparse_invalidates_anchors_and_candidate_cache(self):
        from warpbeam import WarpBeam, candidates, llm_extract
        args = self.publish()
        wb = WarpBeam(self.lib.home)
        grant = wb.grant("reader", "test", memory="notes", memory_write=True)
        with wb.reader(grant["token"]) as reader:
            ref = reader.search("7319")["results"][0]["ref"]
            item = dict(anchor=reader.locate_evidence(ref, quote="7319")["anchor"])
            claims = [dict(id="value", requires=[0])]
            asset = reader.pack_asset(dict(id="note", items=[item], claims=[
                dict(claims[0], text="Original", by="reader")]))
            reader.save_memory(asset)
            draft = self.imported(args, blocks=[dict(type="text", page=1, text="ABC is a calibration test at 73 ms.")])
            config = llm_extract.LLMConfig(base_url="http://127.0.0.1:0/v1", api_key="test", model="mock")

            def reparse(*unused):
                self.call("apply_parse", **args, ticket=draft["ticket"])
                return '{"concepts":[]}'

            with self.assertRaisesRegex(SourceError, "conflict"):
                candidates.sync_llm_concepts(wb.home, "test", config, transport=reparse)
            issues = [dict(index=0, status="representation_changed")]
            self.assertEqual(reader.audit_report([item], claims)["issues"], issues)
            changed = reader.read_memory("note")
            self.assertEqual(changed["audit"]["issues"], issues)
            self.assertNotIn("asset", changed)
            with self.lib.store.connect() as db:
                self.assertFalse(db.execute("SELECT 1 FROM candidate_llm_docs").fetchone())
                self.assertTrue(db.execute("SELECT 1 FROM candidate_signals WHERE quote LIKE '%73 ms%'").fetchone())
            self.call("rollback_parse", **args, id=draft["id"])
            with self.lib.store.connect() as db:
                self.assertFalse(db.execute("SELECT 1 FROM candidate_signals WHERE quote LIKE '%73 ms%'").fetchone())
            self.assertEqual(reader.read_memory("note")["asset"], asset)

    def test_approved_text_does_not_repeat_windows(self):
        a = self.publish()
        body = "a"*920 + "uniqueXX" + "b"*572
        draft = self.imported(a, blocks=[dict(page=1, type="text", text=body)])
        self.call("apply_parse", **a, ticket=draft["ticket"])
        with self.lib.store.connect() as db:
            markdown, = db.execute("SELECT markdown FROM parsed_documents").fetchone()
            self.assertEqual(markdown, "<!-- page:1 -->\n" + body)
            self.assertEqual(db.execute("SELECT count(*) FROM passages").fetchone(), (2,))

    def test_unlinked_page_images_are_candidates(self):
        a = self.publish()
        draft = self.imported(a,blocks=[dict(page=1,type="figure",text="Fig. 2: Panels A and B")])
        self.call("apply_parse",**a,ticket=draft["ticket"])
        ref = self.lib.document(a["doc"])["assets"][0]["ref"]
        with patch("warpbeam.parser_adapter.extract_page_figures",return_value=["one","two"]):
            result = self.call("get_resource",ref=ref,include_image=True)
        self.assertEqual(result["image_match"],"candidate")
        self.assertEqual(result["image_urls"],["one","two"])

    def test_ocr_mixed_pages_retry_and_preserve_native(self):
        from integration.test_pdf import fixture
        self.data = fixture(b"Original 13")
        self.sha = hashlib.sha256(self.data).hexdigest()
        a = self.publish()
        def fake(cmd, data=None):
            if "--list-langs" in cmd:
                return b"eng"
            if "--version" in cmd:
                return b"tesseract test"
            if "-scale-to" in cmd:
                self.assertEqual(cmd[cmd.index("-f")+1],"1")
                return cmd[cmd.index("-scale-to")+1].encode()
            return b"5\t1\t1\t1\t1\t1\t0\t0\t0\t0\t"+(b"65\tKN" if data==b"2200" else b"96\tkN")
        with patch.object(q,"_run",side_effect=fake),patch("shutil.which",return_value="binary"):
            draft = self.call("preview_parse",**a,mode="ocr",language="eng")
        self.assertEqual(draft["changes"],[dict(page=1,before="",after="kN")])
        self.call("apply_parse",**a,ticket=draft["ticket"])
        self.assertEqual([p["text"] for p in self.lib.document(a["doc"])["passages"]],["kN","Original 13"])

    def test_pdf_reads_each_page_once_per_independent_review(self):
        from integration.test_pdf import fixture
        from pypdf import PageObject

        data = fixture(b"Particle load 42 MPa")
        path = self.folder / "paper.pdf"
        path.write_bytes(data)
        method = PageObject.extract_text
        seen = []

        def record(page, *args, **kwargs):
            seen.append(page.page_number)
            return method(page, *args, **kwargs)

        with patch.object(PageObject, "extract_text", record):
            item, = self.lib.inbox.preview([(path, path.name)])
            self.assertEqual(seen, [0, 1])
            self.assertEqual(item["quality"]["ocr"], [1])
            doc, = self.lib.inbox.confirm([item["ticket"]])
            self.assertEqual(seen, [0, 1, 0, 1])
            self.assertEqual(doc["revision"], 1)

        part, = ingestion.extract(q.PDF, data)
        self.assertEqual((part.page, part.text, part.page_size), (2, "Particle load 42 MPa", (300, 300)))
        self.assertEqual(part.chunk_id, ingestion.chunk_digest(2, 0, part.text))
        self.assertIsNotNone(part.bbox)
        structured, = ingestion.extract_from_structured_blocks(
            [dict(page=2, type="text", text=part.text)], raw_pdf=data)
        self.assertEqual((part.bbox, part.page_size), (structured.bbox, structured.page_size))

        path.write_bytes(fixture(b"New revision for review"))
        again, = self.lib.inbox.preview([(path, path.name)])
        self.assertEqual(again["status"], "ready")
        path.write_bytes(fixture(b"Changed after preview"))
        rejected, = self.lib.inbox.confirm([again["ticket"]])
        self.assertEqual(rejected["error"], "attachment_changed")
        self.assertEqual(self.lib.store.search("Particle")["results"][0]["revision"], 1)

    def test_native_pdf_extraction_error_is_not_an_empty_page(self):
        from pypdf import PageObject
        with patch.object(PageObject, "extract_text", side_effect=ValueError("bad stream")):
            with self.assertRaisesRegex(SourceError, "invalid_pdf"):
                q.inspect_pdf(self.data)

    def test_limit_stops_owner_extraction_and_allows_pinned_repair(self):
        from integration.test_pdf import fixture
        from pypdf import PageObject
        from pypdf.errors import LimitReachedError

        self.data = fixture(b"never extracted")
        self.sha = hashlib.sha256(self.data).hexdigest()
        with patch.object(PageObject, "extract_text", side_effect=LimitReachedError("limit")) as failed:
            with self.assertRaisesRegex(SourceError, "invalid_pdf"):
                ingestion.extract(q.PDF, self.data)
            a = self.publish()
            self.assertEqual(failed.call_count, 3)  # strict, independent preview and confirmation
            before = self.lib.document(a["doc"])
            self.assertFalse(before["passages"])
            self.assertEqual([r["flags"] for r in before["quality"]["pages"]],
                             [["parse_limit"], ["not_extracted"]])
            self.assertEqual(before["quality"]["ocr"], [1, 2])
            with self.assertRaisesRegex(SourceError, "source_mismatch"):
                self.imported(a, source_sha256="bad")
            draft = self.imported(a, blocks=[dict(type="text", page=2, text="Verified reading")])
            self.assertEqual(failed.call_count, 3)
            self.call("apply_parse", **a, ticket=draft["ticket"])
            self.assertEqual(self.lib.store.search("Verified")["results"][0]["page_start"], 2)
            self.call("rollback_parse", **a, id=draft["id"])
            self.assertEqual(self.lib.document(a["doc"])["quality"], before["quality"])
            self.assertFalse(self.lib.store.search("Verified")["results"])
            call, _ = self.offline_cli(a["doc"])
            self.assertTrue(call("inspect")["indexed"])

    def test_confirmed_positions_used_only_for_matching_repair(self):
        from integration.test_pdf import fixture
        from pypdf import PageObject

        self.data = fixture(b"Concrete load")
        self.sha = hashlib.sha256(self.data).hexdigest()
        a = self.publish()
        block = dict(type="text", page=2, text="Concrete calibration")
        expected, = ingestion.extract_from_structured_blocks([block], self.data)
        with patch.object(PageObject, "extract_text", side_effect=AssertionError) as extract:
            self.imported(a, blocks=[block])
            extract.assert_not_called()
            self.assertEqual(self.lib.parsing.draft[4], [expected])
        self.assertIsNone(self.lib.inbox.confirmed_runs)
        self.lib.inbox.confirmed_runs = (a["doc"], 0, self.sha, {2: (1, 1, [])})
        self.imported(a, blocks=[block])
        self.assertEqual(self.lib.parsing.draft[4], [expected])
        self.assertIsNone(self.lib.inbox.confirmed_runs)

    def test_unmapped_cid_is_reviewable_and_reversible(self):
        from integration.test_pdf import fixture
        font = (b"<< /Type /Font /Subtype /Type0 /BaseFont /Example /Encoding /Identity-H "
                b"/DescendantFonts [<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Example "
                b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> >>] >>")
        codes = b"\x05\x61\x06\x45"
        self.data = fixture(codes, font=font)
        self.sha = hashlib.sha256(self.data).hexdigest()
        parts, report = q.inspect_pdf(self.data)
        self.assertTrue(parts)
        self.assertEqual(report["pages"][1]["flags"], ["unmapped_cid"])
        self.assertEqual(report["ocr"], [1,2])
        other = fixture(codes, font=font.replace(b"(GB1)", b"(Identity)"))
        self.assertEqual(q.inspect_pdf(other)[1]["ocr"], [1])
        self.assertFalse(ingestion._unmapped_gb1({"/Encoding": "/Identity-H", "/ToUnicode": object()}))
        a = self.publish()
        before = self.lib.document(a["doc"])["passages"]
        with patch("shutil.which", return_value="bin"), patch.object(q, "_run", return_value=b"chi_sim"):
            with patch.object(q, "_recognize", side_effect=[("", -1), ("Latin only", 98)]):
                with self.assertRaisesRegex(SourceError, "ocr_failed"):
                    self.call("preview_parse", **a, mode="ocr", language="chi_sim")
            self.assertEqual(self.lib.document(a["doc"])["passages"], before)
            with patch.object(q, "_recognize", side_effect=[("", -1), ("负泊松比材料", 72)]):
                draft = self.call("preview_parse", **a, mode="ocr", language="chi_sim")
        self.assertIn("low_confidence", draft["quality"]["pages"][1]["flags"])
        self.call("apply_parse", **a, ticket=draft["ticket"])
        self.assertEqual(self.lib.store.search("负泊松比")["results"][0]["page_start"], 2)
        self.call("rollback_parse", **a, id=draft["id"])
        self.assertEqual(self.lib.document(a["doc"])["passages"], before)

    def test_invalid_import_keeps_index(self):
        a = self.publish()
        for changes,code in [({"schema":"wrong"},"unsupported_schema"),({"source_sha256":"bad"},"source_mismatch"),
                              ({"blocks":[dict(type="text",page=2,text="wrong")]},"invalid_page"),
                              ({"blocks":[dict(type="figure",page=1,text="Fig",image_key="file")]},"missing_asset")]:
            with self.assertRaisesRegex(SourceError,code):
                self.imported(a,**changes)
        self.assertTrue(self.lib.store.search("7319")["results"])

    def test_zip_assets_survive_rollback_and_withdraw_cleanup(self):
        a = self.publish()
        png = b"\x89PNG\r\n\x1a\nstub"
        blob = archive([dict(type="image",page_idx=0,img_path="assets/a.png",image_caption=["Fig 3"])],
                       **{"x_origin.pdf":self.data,"assets/a.png":png})
        d = self.call("preview_parse",**a,mode="import",content=encode(blob))
        self.call("apply_parse",**a,ticket=d["ticket"])
        ref = self.lib.document(a["doc"])["assets"][0]["ref"]
        draft = self.imported(a)
        self.call("apply_parse",**a,ticket=draft["ticket"])
        self.call("rollback_parse",**a,id=draft["id"])
        res = self.call("get_resource",ref=ref,include_image=True)
        self.assertEqual(res["image_match"],"bound")
        self.assertTrue(res["image_urls"][0].endswith(encode(png)))
        self.lib.delete_doc(a["doc"])
        with self.lib.store.connect() as db:
            self.assertFalse(db.execute("SELECT * FROM parse_history").fetchall())

    def offline_cli(self, doc):
        from warpbeam.cli import parser, run
        path = self.root / "parsed.json"
        path.write_text(json.dumps(dict(schema="paper_schema/1", source_sha256=self.sha,
                                        blocks=[dict(type="text", text="A verified sentence.", page=1)])))
        def call(action, *options):
            return run(parser().parse_args(["--home", str(self.lib.home), "quota", action,
                "--domain", "test", "--doc", doc, "--revision", "1", "--sha256", self.sha, *options]))[0]
        return call, ("--result-file", str(path))

    def test_offline_cli_review_and_rollback(self):
        call, args = self.offline_cli(self.publish()["doc"])
        preview = call("local", *args)
        with self.assertRaisesRegex(SourceError, "conflict"):
            call("local", *args, "--apply-digest", "wrong")
        native = call("inspect")
        self.assertIsNone(native["parse_id"])
        self.assertEqual(native["quality"]["covered"], 1)
        with patch.object(q, "inspect_pdf", side_effect=SourceError("pdf_unavailable")):
            self.assertIsNone(call("inspect")["quality"])
        call("local", *args, "--apply-digest", preview["digest"])
        key = call("inspect")["parse_id"]
        self.assertTrue(key)
        call("rollback", "--parse-id", key)
        self.assertEqual(call("inspect"), native)

    def test_source_only_pdf_rollback_allows_same_revision_ingest(self):
        from warpbeam import WarpBeam
        from warpbeam.contracts import Event
        (self.folder / self.sha).write_bytes(self.data)
        event = Event("source/1", "test", "paper", "upsert", 1, q.PDF, self.sha)
        for neighbour in (False, True):
            with self.subTest(indexed_neighbour=neighbour):
                self.lib = Library(self.root / str(neighbour), "test", None, self.root)
                store = self.lib.store
                wb = WarpBeam(self.lib.home)
                if neighbour:
                    wb.ingest_text("test", "note", 1, "Existing note")
                store.apply(event, self.folder)
                call, args = self.offline_cli(event.doc_id)
                draft = call("local", *args)
                call("local", *args, "--apply-digest", draft["digest"])
                if neighbour:  # 0.2.0 snapshots did not store the prior index state.
                    with store.connect() as db:
                        db.execute("UPDATE parse_history SET previous=json_remove(previous,'$.indexed')")
                call("rollback", "--parse-id", call("inspect")["parse_id"])
                self.assertFalse(call("inspect")["indexed"])
                self.assertEqual(store.ingest(event, self.folder), "indexed")
                hit, = store.search("7319")["results"]
                self.assertIn("7319", store.resolve(hit["ref"])["text"])
                self.assertEqual(wb.sync_candidates("test")["indexed"], 1)

    def test_docling_owner_requires_matching_destination_and_budget(self):
        from warpbeam.cli import parser, run
        src = self.publish()
        def call(*args):
            return run(parser().parse_args(["--home", str(self.lib.home), *args]))[0]
        call("parser-config", "docling")
        command = ("quota", "--provider", "docling", "prepare", "--domain", "test",
                   "--doc", src["doc"], "--revision", "1", "--sha256", self.sha,
                   "--max-pages", "1", "--confirm-upload")
        with patch.object(sc, "parse_pdf_external", return_value=[(1, "Locally parsed page")]) as parse:
            with self.assertRaisesRegex(SourceError, "confirmation_required"):
                call(*command)
            with self.assertRaisesRegex(SourceError, "confirmation_required"):
                call(*command, "--destination", "https://example.invalid")
            call("quota", "--provider", "docling", "set", "--jobs", "1", "--pages", "1")
            args = (*command, "--destination", "http://127.0.0.1:5001")
            self.assertFalse(call(*args)["cache_hit"])
            self.assertTrue(call(*args)["cache_hit"])
            self.assertEqual(parse.call_count, 1)

    def test_owner_budget_and_retry(self):
        from warpbeam import parse_usage
        a = self.publish()
        self.call("save_parser",parser=dict(provider="mineru",api_key="fake"))
        req = dict(a,mode="external",confirm_file=True,destination=self.dest,max_pages=1)
        quota = dict(provider="mineru",jobs=1,pages=1)
        with patch.object(sc,"parse_pdf_external") as send:
            with self.assertRaisesRegex(SourceError,"parser_budget_required"):
                self.lib.parsing.preview(req,owner_mode="once")
            self.call("set_parser_quota",**dict(quota,pages=0))
            with self.assertRaisesRegex(SourceError,"parser_budget_exceeded"):
                self.lib.parsing.preview(req,owner_mode="once")
            self.assertEqual(self.call("parse_cache_status",**a)["state"],"miss")
            self.call("set_parser_quota",**quota)
            send.assert_not_called()
        def upload(name,data,cfg):
            self.assertIsNone(cfg["_resume_batch"])
            mark=cfg["_checkpoint"]
            mark("uploading","batch-1")
            mark("uploaded")
            raise SourceError("parser_timeout")
        with patch.object(sc,"parse_pdf_external",side_effect=upload):
            with self.assertRaisesRegex(SourceError,"parser_timeout"):
                self.lib.parsing.preview(req,owner_mode="once")
        self.lib = Library(self.lib.home,"test",self.folder,self.root)
        with patch.object(sc,"parse_pdf_external") as send:
            with self.assertRaisesRegex(SourceError,"parse_in_progress"):
                self.lib.parsing.preview(req,owner_mode="once")
            with self.assertRaisesRegex(SourceError,"parser_budget_exceeded"):
                self.call("probe_parser",confirm_sample=True,destination=self.dest)
            send.assert_not_called()
        blob=archive([dict(page_idx=0,type="text",text="7319")],**{"sample_origin.pdf":self.data+b"\n"})
        with self.assertRaisesRegex(SourceError,"source_mismatch"):
            parse_results.load(blob,self.sha,1)
        def download(name,data,cfg):
            self.assertEqual(cfg["_resume_batch"],"batch-1")
            cfg["_checkpoint"]("downloaded",None,blob)
            raise SourceError("interrupted")
        with patch.object(sc,"parse_pdf_external",side_effect=download):
            with self.assertRaisesRegex(SourceError,"interrupted"):
                self.call("resume_parser",**req)
        self.lib = Library(self.lib.home,"test",self.folder,self.root)
        with patch.object(sc,"parse_pdf_external") as send:
            result=self.call("resume_parser",**req)
            self.call("apply_parse",**a,ticket=result["ticket"])
            reused=self.lib.parsing.preview(req,owner_mode="once")
            self.assertTrue(reused["cache_hit"])
            self.assertTrue(self.call("apply_parse",**a,ticket=reused["ticket"])["unchanged"])
            send.assert_not_called()
        s=parse_usage.inventory(self.lib.home,"mineru")
        self.assertEqual((s["reserved_jobs"],s["upload_attempts"],s["cache_hits"],s["completed"]),(1,1,1,1))
        with self.lib.store.connect() as db:
            db.execute("UPDATE external_parse_cache SET result=?", (b"corrupt",))
        with patch.object(sc,"parse_pdf_external") as send:
            with self.assertRaisesRegex(SourceError,"cache_corrupt"):
                self.lib.parsing.preview(req,owner_mode="once")
            send.assert_not_called()
        self.lib.delete_doc(a["doc"])
        s=parse_usage.inventory(self.lib.home,"mineru")
        self.assertEqual((s["cache_entries"],s["jobs_left"]),(0,0))

    def test_cached_restart_and_withdrawal(self):
        a = self.publish()
        self.call("save_parser", parser=dict(provider="mineru", api_key="dummy"))
        with patch.object(sc, "parse_pdf_external", side_effect=[[(1,"7319")], [(1,"Result 123")]]) as invoke:
            probe = self.call("probe_parser", confirm_sample=True, destination=self.dest)
            req = dict(a, mode="external", confirm_file=True, **probe)
            first = self.call("preview_parse", **req)
            self.assertFalse(first["cache_hit"])
            self.call("cancel_parse", **a, ticket=first["ticket"])
            self.assertTrue(self.call("preview_parse", **req)["cache_hit"])
            self.lib = Library(self.lib.home, "test", self.folder, self.root)
            restored = self.call("preview_parse", **a, mode="cached")
            self.assertTrue(restored["cache_hit"])
            self.assertEqual(restored["changes"], first["changes"])
            self.call("apply_parse", **a, ticket=restored["ticket"])
            self.assertEqual(self.call("parse_cache_status", **a)["hits"], 2)
            self.call("save_parser", parser=dict(provider="mineru", mode="pipeline"))
            with self.assertRaisesRegex(SourceError, "cache_miss"):
                self.call("preview_parse", **a, mode="cached")
            self.assertEqual(invoke.call_count, 2)
            self.lib.delete_doc(a["doc"])
            with self.lib.store.connect() as db:
                self.assertFalse(db.execute("SELECT result FROM external_parse_cache").fetchall())
            with self.assertRaisesRegex(SourceError, "conflict"):
                self.call("preview_parse", **a, mode="cached")

    def test_uncertain_request_never_silently_repeats(self):
        a = self.publish()
        self.call("save_parser", parser=dict(provider="mineru", api_key="dummy"))
        with patch.object(sc, "parse_pdf_external", side_effect=[[(1,"7319")], SourceError("parser_timeout")]) as invoke:
            probe = self.call("probe_parser", confirm_sample=True, destination=self.dest)
            req = dict(a, mode="external", confirm_file=True, **probe)
            with self.assertRaisesRegex(SourceError, "parser_timeout"):
                self.call("preview_parse", **req)
            with self.assertRaisesRegex(SourceError, "parse_in_progress_or_uncertain"):
                self.call("preview_parse", **req)
            status = self.call("parse_cache_status", **a)
            self.assertEqual(status["state"], "unresolved")
            with self.assertRaisesRegex(SourceError, "confirmation_required"):
                self.call("forget_parse_cache", **a, ticket=status["ticket"])
            cleared = self.call("forget_parse_cache", **a, confirm_forget=True, ticket=status["ticket"])
            self.assertEqual(cleared["state"], "miss")
            self.assertEqual(invoke.call_count, 2)

    def test_denied_put_releases_only_rejected_reservation(self):
        a=self.publish()
        self.call("save_parser",parser=dict(provider="mineru",api_key="dummy"))
        self.call("set_parser_quota",provider="mineru",jobs=1,pages=1)
        req=dict(a,mode="external",destination=self.dest,confirm_file=True,max_pages=1)
        response=dict(data=dict(batch_id="test",file_urls=["https://example.invalid/signed"]))
        with patch.object(sc,"_parser_json",return_value=response), \
             patch.object(sc,"_parser_open",side_effect=SourceError("parser_auth")) as put:
            with self.assertRaisesRegex(SourceError,"parser_upload_rejected"):
                self.lib.parsing.preview(req,owner_mode="once")
            self.assertEqual(put.call_count,1)
        s=self.call("parser_quota",provider="mineru")
        self.assertEqual((s["rejected"],s["reserved_jobs"],s["pages_left"]),(1,0,1))
        self.assertEqual(self.call("parse_cache_status",**a)["state"],"miss")

    def test_mineru_probe_and_consent(self):
        self.call("save_parser",parser=dict(provider="mineru",api_key="dummy",auto_on_import=True))
        requests = []
        def fake(req, timeout):
            requests.append(req)
            if req.get_method()=="POST":
                response = dict(data=dict(batch_id="test",file_urls=["https://example.invalid/signed"]))
            elif req.get_method()=="PUT":
                r = io.BytesIO()
                r.status = 200
                return r
            elif req.full_url.endswith("/zip"):
                return io.BytesIO(archive([dict(type="text",page_idx=0,text="7319")]))
            else:
                response = dict(data=dict(extract_result=[dict(state="done",full_zip_url="https://example.invalid/zip")]))
            return io.BytesIO(json.dumps(response).encode())
        with patch.object(sc,"_parser_open",side_effect=fake):
            from integration.test_pdf import fixture
            self.data = fixture(b"private")
            self.sha = hashlib.sha256(self.data).hexdigest()
            a = self.publish()
            for action in ("preview_parse","reparse_doc","probe_parser"):
                with self.assertRaisesRegex(SourceError,"confirmation_required"):
                    self.call(action,mode="external",**a)
            self.assertFalse(requests)
            probe = self.call("probe_parser",confirm_sample=True,destination=self.dest)
            self.assertEqual(len(requests),4)
            self.assertEqual(requests[1].data,q.sample())
            self.assertNotIn(b"private",requests[1].data)
            self.assertIsNone(requests[1].get_header("Authorization"))
            for args in [dict(a,rev=2),dict(a,sha256="wrong")]:
                with self.assertRaisesRegex(SourceError,"conflict"):
                    self.call("preview_parse",mode="external",confirm_file=True,**args,**probe)
            self.assertEqual(len(requests),4)
            self.call("preview_parse",mode="external",confirm_file=True,**a,**probe)
            self.assertEqual(requests[5].data,self.data)
            self.call("save_parser",parser=dict(provider="mineru",api_key="different"))
            with self.assertRaisesRegex(SourceError,"confirmation_required"):
                self.call("preview_parse",mode="external",confirm_file=True,**a,**probe)
            self.assertEqual(len(requests),8)
