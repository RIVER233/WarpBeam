"""The two originals have the very same 0.3.2 windows. Never guess by overlap."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, ingestion, retrieval, text_projection, vault
from warpbeam.contracts import Event, SourceError
from warpbeam.store import SourceStore


QUOTE = "uniqueXX"
ONCE = "a"*920 + QUOTE + "b"*572
TWICE = ONCE[:1000] + "\n\n" + ONCE[872:]
TABLE = "# head\n\n|a|b|\n|---|---|\n" + "|x|y|\n"*450


class Compatibility(unittest.TestCase):
    def test_wheel_032_projection(self):
        for text, digest in (
            (ONCE, "0febcee655e4dbbd8c1ebc6329f7ed07429708e43feb2bcc574df6cddc7a7bf1"),
            (TWICE, "0febcee655e4dbbd8c1ebc6329f7ed07429708e43feb2bcc574df6cddc7a7bf1"),
            ("  hello world "*200, "bd67a7143d337efd444d746cc8a997790ed50e9230443dd796c4e1cc479481d9"),
            (TABLE, "becda2fcd99bfafedc3b8a77578a9ecb4f09177ab0b24062b31e9c90c7bd7d55"),
        ):
            media = "text/markdown" if text.startswith("#") else "text/plain"
            self.assertEqual(retrieval.projection_digest(ingestion.extract(media, text.encode())), digest)


def body(parts):
    return "".join(row[3] for row in parts.blocks)


class Coordinates(unittest.TestCase):
    def test_identical_windows_have_different_origins(self):
        for text, expected in [(ONCE, [(920, 928), (920, 928)]),
                               (TWICE, [(920, 928), (1050, 1058)])]:
            parts = ingestion.extract("text/plain", text.encode())
            self.assertEqual(body(parts), text)
            self.assertEqual([parts.location(0, 920, 928), parts.location(1, 48, 56)], expected)
            self.assertIsNone(parts.location(0, -1, 2))
            self.assertIsNone(parts.location(0, 0, 1001))

    def test_normalized_text_preserves_whitespace_and_excludes_tail(self):
        for n in [999, 1000, 1001, 9000]:
            content = " \t" + "甲"*n + "😀e\u0301\r\n \r\n  word   boundary"*2 + "   \n"
            for media in ("text/plain", "text/markdown"):
                parts = ingestion.extract(media, ("\ufeff"+content+"References\nHidden").encode())
                self.assertEqual(body(parts), content.replace("\r\n", "\n"))
                self.assertEqual(parts.blocks[-1][2], "excluded")
                for i, p in enumerate(parts):
                    start, end = parts.location(i, 0, len(p.text))
                    self.assertEqual(body(parts)[start:end], p.text)

    def test_repeated_header_is_not_adjacent_to_later_rows(self):
        table = "Table 1\n\n"+TABLE.split("\n\n")[1]
        parts = ingestion.extract_from_markdown_pages([(2, table)])
        self.assertEqual(body(parts), table)
        self.assertEqual(len(parts), 3)
        for i, p in enumerate(parts):
            self.assertEqual(parts.location(i, 0, 7), (0, 7))
            self.assertEqual(parts.location(i, 8, 13), (9, 14))
            self.assertIsNone(parts.location(i, 0, len(p.text)))
        self.assertIsNone(parts.location(1, 8, len(parts[1].text)))
        self.assertGreater(parts.location(1, 24, 25)[0], 900)

    def test_html_slices_and_synthetic_separators(self):
        html = "<table><tr><th>x</th></tr>" + "\n".join(["<tr><td>r</td></tr>"]*420) + "</table>"
        parts = ingestion.extract_from_structured_blocks([
            dict(page=1, text="abc"), dict(page=1, type="table", text=html),
            dict(page=4, text="end")])
        self.assertEqual(body(parts), "abc\n\n"+html+"\fend")
        self.assertEqual(parts.location(2, 0, 7), (5, 12))
        self.assertIsNone(parts.location(2, 0, len(parts[2].text)))
        self.assertEqual(parts.location(len(parts)-1, 0, 3), (parts.size-3, parts.size))
        text_projection._validate(parts)

    def test_native_page_boundaries_and_gaps(self):
        with patch("warpbeam.ingestion.pages", return_value=[(1, "Tempera-\nture"), (2, ""), (3, "")]):
            parts = ingestion.extract("application/pdf", b"stub", inspection=[], gaps={3:"parse_limit"})
        self.assertEqual(body(parts), "Temperature\f\f")
        self.assertEqual([r[2] for r in parts.blocks], ["body","separator","blank","separator","parse_limit"])


class Persistence(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.wb = WarpBeam(tmp.name)
        self.wb.ingest_text("lab", "d", 1, ONCE)
        self.store = SourceStore(self.home)
        self.parts = ingestion.extract("text/plain", ONCE.encode())

    def test_rebuild_preserves_representation_and_replay(self):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            event = Event.parse(json.loads(db.execute("SELECT event FROM heads").fetchone()[0]))
            before = db.execute("SELECT * FROM representations").fetchall()
            self.assertEqual(len(before), 1)
            db.execute("CREATE TABLE parse_history(domain,doc_id)")
            db.execute("INSERT INTO parse_history VALUES('lab','d')")
            db.execute("UPDATE passages SET body='broken' WHERE ordinal=1")
            retrieval.rebuild_windows(db, event)
            self.assertEqual(db.execute("SELECT body FROM passages WHERE ordinal=1").fetchone()[0],
                             self.parts[1].text)
            self.assertEqual(db.execute("SELECT * FROM representations").fetchall(), before)
            self.assertEqual(db.execute("SELECT count(*) FROM parse_history").fetchone(), (1,))
            loaded = text_projection.load(db, ("lab","d",1), self.parts)
            self.assertEqual(loaded.location(1, 48, 56), (920,928))
            self.assertEqual(body(loaded), ONCE)
        vault.check(self.home/"sources.sqlite")

    def test_table_replay_and_legacy_fallback(self):
        from warpbeam.store import apply_locked
        from hashlib import sha256
        text = ("Table 1\n\n" + TABLE.split("\n\n")[1]).encode()
        event = Event("source/1","lab","table","upsert",1,"text/markdown",sha256(text).hexdigest())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            apply_locked(db, event, lambda: text)
            retrieval.rebuild_windows(db, event)
            text_projection.verify(db)
            for name in ("representations", "window_spans", "text_blocks"):
                db.execute(f"DROP TABLE {name}")
            self.assertIsNone(text_projection.load(db, ("lab","d",1)))
            text_projection.verify(db)
            self.assertFalse(text_projection.exists(db))

    def test_rollback_snapshot_detects_drift(self):
        state = self.parts.snapshot()
        state["blocks"][0] = (0, None, "body", TWICE)
        with self.assertRaisesRegex(SourceError, "index_mismatch"):
            text_projection.Extraction.restore(self.parts, state)

    def test_vault_rejects_mutations_and_orphans(self):
        for statement in ("UPDATE window_spans SET origin=origin+1",
                          "UPDATE text_blocks SET body='x'",
                          "DELETE FROM representations",
                          "UPDATE passages SET body='other'"):
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(statement)
                with self.assertRaisesRegex(SourceError, "index_mismatch"):
                    text_projection.verify(db)
                db.rollback()

    def test_failed_write_and_withdrawal(self):
        with patch("warpbeam.text_projection.save", side_effect=RuntimeError("injected")):
            with self.assertRaises(RuntimeError):
                self.wb.ingest_text("lab","d",2,TWICE)
        with self.store.connect() as db:
            self.assertEqual(body(text_projection.load(db, ("lab","d",1), self.parts)), ONCE)
        self.wb.ingest_text("lab","d",2,TWICE)
        self.wb.withdraw("lab","d",3)
        with self.store.connect() as db:
            for table in ("representations","text_blocks","window_spans"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone(), (0,))
