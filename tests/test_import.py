"""Offline owner import safety checks."""
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from warpbeam import access, cli, intake, intake_queue as queue
from warpbeam.benchmark import build
from warpbeam.contracts import SourceError


class ImportCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.path = self.root / "data.txt"
        self.path.write_text("Blue report\nFindings", encoding="utf8")

    def call(self, *argv):
        with redirect_stdout(io.StringIO()) as out:
            code = cli.main(["--home", str(self.home), "import", *map(str, argv)])
        self.assertEqual(code, 0, out.getvalue())
        return json.loads(out.getvalue())


class Preflight(ImportCase):
    def test_frozen_cases(self):
        data = json.loads((Path(__file__).parent / "fixtures/import-cases.json").read_text())
        catalog = self.root / "batch.csv"
        files = []
        with catalog.open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["record_key", "file", "title", "doi", "study"])
            for key, text, title, doi, study in data["documents"]:
                path = self.root / (key + ".txt")
                files.append(path)
                path.write_text(text)
                writer.writerow([key, path.name, title, doi, study])
        result = self.call("preview", "--domain", "lab", "--catalog", catalog, *files)
        self.assertEqual({r["doc_id"]: r["status"] for r in result["items"]}, data["expected"])
        self.assertTrue(all(r["next"] for r in result["items"]))
        self.assertIn("shared_title", result["items"][0]["warnings"])
        self.assertIn("shared_study", result["items"][5]["warnings"])
        self.assertFalse(self.home.exists())
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_read_only(self):
        store = build(self.home, {"documents": {"D": "Blue old"}, "withdraw": []})
        access.grant(self.home, "test", "lab")
        before = store.search("Blue")
        db = self.home / "sources.sqlite"
        original = db.read_bytes()
        report = self.call("preview", "--domain", "lab", "--kind", "note", "--key", "D", self.path)
        self.assertEqual(report["items"][0]["status"], "ready")
        self.assertEqual(report["items"][0]["base"], 1)
        self.assertEqual(db.read_bytes(), original)
        self.assertEqual(store.search("Blue"), before)
        self.assertEqual(store.resolve(before["results"][0]["ref"])["status"], "ok")

    def test_publisher_banner_and_unconfirmed_title(self):
        path = self.root / "article.pdf"
        path.write_bytes(b"%PDF-stub")
        catalog = self.root / "batch.csv"
        catalog.write_text("record_key,file,title,doi\nR,article.pdf,Blue report,10.1234/one")
        def check(title, body):
            with patch("warpbeam.ingestion.pages", return_value=[(1, body)]), \
                    patch("warpbeam.intake.pdf_title", return_value=title):
                return intake.preview(self.home, "lab", [path], catalog)["items"][0]
        body = "Journal 10.1234/\none\nBlue report. Authors"
        self.assertEqual(check("blue report", body)["status"], "ready")
        self.assertEqual(check("orange report", body.replace("Blue", "Orange"))["status"], "blocked")
        self.assertNotEqual(check("blue report", body.replace("Blue", "Orange"))["status"], "ready")
        self.assertNotEqual(check("blue report", "Journal\nReferences\n" + body)["status"], "ready")

    def test_empty_pdf_and_mapping(self):
        pdf = self.root / "scan.pdf"
        pdf.write_bytes(b"%PDF-stub")
        with patch("warpbeam.ingestion.pages", return_value=[(1, "")]):
            self.assertEqual(intake.preview(self.home, "lab", [pdf])["items"][0]["status"], "blocked")
        catalog = self.root / "batch.csv"
        for name in ("../data.txt", "another.txt", str(self.path)):
            catalog.write_text("record_key,file\nD," + name)
            with self.assertRaisesRegex(SourceError, "invalid_mapping"):
                intake.preview(self.home, "lab", [self.path], catalog)


class Review(ImportCase):
    def test_owner_revision_and_split(self):
        first, = self.call("stage", "--domain", "lab", "--key", "A", self.path)["items"]
        key, plan = first["id"], first["plan"]
        with self.assertRaisesRegex(SourceError, "not_ready"):
            queue.decide(self.home, key, "approve", plan)
        self.call("defer", key, "--plan", plan)
        updated = self.call("revise", key, "--plan", plan, "--title", "Blue report",
                            "--reason", "checked cover", "--split", "B")
        self.assertEqual(updated["report"]["doc_id"], "B")
        with self.assertRaisesRegex(SourceError, "conflict"):
            queue.decide(self.home, key, "approve", plan)
        self.call("approve", updated["id"], "--plan", updated["plan"])
        detail = self.call("inspect", updated["id"])
        self.assertEqual(detail["parent"], key)
        self.assertIn("Blue report", detail["sample"])
        self.assertEqual(detail["state"], "approved")
        self.assertFalse((self.home / "sources.sqlite").exists())
        self.assertEqual(len(self.call("list")), 2)
        self.assertEqual(self.path.read_text(), "Blue report\nFindings")

    def test_attachment_and_visibility(self):
        store = build(self.home, {"documents": {"A": "public"}, "withdraw": []})
        access.grant(self.home, "reader", "lab")
        before = (self.home / "sources.sqlite").read_bytes()
        item, = queue.stage(self.home, "lab", [self.path], key="A")["items"]
        fixed = self.root / "new.txt"
        fixed.write_text("Orange report")
        next_item = queue.revise(self.home, item["id"], item["plan"], file=fixed,
                                 title="Blue report", reason="replacement")
        self.assertEqual(next_item["report"]["status"], "blocked")
        with self.assertRaisesRegex(SourceError, "not_ready"):
            queue.decide(self.home, next_item["id"], "approve", next_item["plan"])
        self.assertEqual(store.search("Orange")["results"], [])
        self.assertEqual(before, (self.home / "sources.sqlite").read_bytes())
        queue.decide(self.home, next_item["id"], "discard", next_item["plan"])
        self.assertNotIn("metadata", queue.inspect(self.home, next_item["id"]))
