"""Local PaddleOCR-VL adapter contracts without installing the optional stack."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from warpbeam import paddle_vl, parse_results
from warpbeam.contracts import SourceError


class PaddleVL(unittest.TestCase):
    def test_page_order_types_and_location(self):
        rows = [("doc_title", "Paper"), ("paragraph_title", "Results"), ("text", "See below"),
                ("display_formula", "x=2"), ("table", "<table>3</table>"), ("text", "")]
        result = dict(width=100, height=200, parsing_res_list=[
            SimpleNamespace(label=label, content=text, bbox=[10, 20, 50, 100])
            for label, text in rows
        ])
        blocks = paddle_vl.page_blocks(result, 2)
        self.assertEqual([b["type"] for b in blocks], ["title", "title", "text", "formula", "table"])
        self.assertEqual(blocks[-1]["text"], rows[-2][1])
        for block in blocks:
            self.assertEqual(block["page"], 2)
            self.assertEqual(list(block["bbox"]), [.1, .1, .5, .5])

    def test_import_preserves_engine_and_checks_source(self):
        paper = dict(schema="paper_schema/1", source_sha256="a" * 64,
                     blocks=[dict(page=1, type="text", text="Example")])
        self.assertEqual(parse_results.paper(paper, "a" * 64)["version"], "paper_schema/1")
        paper["engine"] = "PaddleOCR-VL-1.8"
        data = json.dumps(paper).encode()
        parsed = parse_results.load(data, "a" * 64, 1)
        self.assertIn(paper["engine"], parsed["version"])
        accelerated = dict(paper, engine="PaddleOCR-VL-1.8+vllm")
        self.assertEqual(parse_results.paper(accelerated, "a" * 64)["version"],
                         "paper_schema/1+PaddleOCR-VL-1.8+vllm")
        with self.assertRaisesRegex(SourceError, "source_mismatch"):
            parse_results.load(data, "b" * 64, 1)

    def test_existing_output_refused_before_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "paper.pdf"
            source.write_bytes(b"original")
            with self.assertRaises(FileExistsError):
                paddle_vl.export(source, source, Path(tmp), "gpu:0")
            self.assertEqual(source.read_bytes(), b"original")

    def test_missing_weights_leave_no_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, output = root / "paper.pdf", root / "result.json"
            source.write_bytes(b"original")
            with self.assertRaisesRegex(FileNotFoundError, "Missing local weights"):
                paddle_vl.export(source, output, root, "gpu:0")
            self.assertFalse(output.exists())
