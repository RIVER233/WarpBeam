"""Build a two-page fixture in memory. No pre-existing PDF or font file."""
import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path

from warpbeam.contracts import Event, SourceError
from warpbeam.store import SourceStore


def fixture(text, *, font=b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"):
    stream = b"BT /F1 12 Tf 10 100 Td (" + text + b") Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox [0 0 300 300] >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << >> >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >>",
        font,
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    entries = [b"0000000000 65535 f \n"]
    for index, obj in enumerate(objects, 1):
        entries.append(b"%010d 00000 n \n" % len(pdf))
        pdf.extend(b"%d 0 obj\n" % index + obj + b"\nendobj\n")
    offset = len(pdf)
    pdf.extend(b"xref\n0 7\n" + b"".join(entries))
    pdf.extend(b"trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n%d\n" % offset + b"%%EOF\n")
    return bytes(pdf)


class PdfTest(unittest.TestCase):
    def test_optional_pdf_and_page_origin(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = SourceStore(root)

            def ingest(text, revision):
                data = fixture(text)
                digest = hashlib.sha256(data).hexdigest()
                (root / digest).write_bytes(data)
                event = Event("source/1", "lab", "doc", "upsert", revision,
                              "application/pdf", digest)
                store.ingest(event, root)

            if importlib.util.find_spec("pypdf") is None:
                with self.assertRaisesRegex(SourceError, "pdf_unavailable"):
                    ingest(b"EF-204", 1)
                with self.assertRaisesRegex(SourceError, "missing"):
                    store.status("lab", "doc")
                return
            ingest(b"EF-204 42 MPa", 1)
            hit = store.search("EF-204")["results"][0]
            self.assertEqual(hit["page_start"], 2)
            with self.assertRaisesRegex(SourceError, "no_searchable_text"):
                ingest(b"", 2)
            result = store.resolve(hit["ref"])
            self.assertEqual(result["page_end"], 2)
            self.assertIn("42 MPa", result["text"])
