"""Optional DB4AI A4 exercise. Use the core's synthetic two-page PDF generator."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(HERE)]

from warpbeam import WarpBeam, assets
from warpbeam.contracts import Event
from warpbeam.store import SourceStore
from warpbeam_management import Catalog, Target
from warpbeam_management.impact import record_use, review_output


class PdfRules(unittest.TestCase):
    def test_unit_correction_without_source_change(self):
        make_pdf = runpy.run_path(str(ROOT / "tests/integration/test_pdf.py"))["fixture"]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            wb = WarpBeam(base / "study")
            data = make_pdf(b"Delay 23 us")
            digest = sha256(data).hexdigest()
            store = SourceStore(wb.home)
            store.apply_bytes(Event("source/1", "lab", "table", "upsert", 1, "application/pdf", digest), data)
            wb.ingest_text("lab", "other", 1, "Voltage 7 V.")
            token = wb.grant("analyst", "lab")["token"]
            with wb.reader(token) as reader:
                citations = []
                for term, quote in (("Delay", "23 us"), ("Voltage", "7 V")):
                    ref = reader.search(term)["results"][0]["ref"]
                    hit, = reader.resolve_evidence([dict(ref=ref, quote=quote)])["results"]
                    if term == "Delay":
                        self.assertEqual(hit["page"], 2)
                    citations.append(hit["citation"])
                asset = reader.pack_asset(dict(id="units", items=citations, claims=[
                    dict(id="latency", by="a", text="Reported delay", unit="ms", requires=[0]),
                    dict(id="voltage", by="a", text="Reported voltage", unit="V", requires=[1])]))
            original = assets.dumps(asset)
            catalog = Catalog.create(base / "catalog.db")
            key = catalog.register("example", host="local", kind="warpbeam", scope="lab",
                                   role="development", capabilities=["review"])["id"]
            target = Target(wb.home, "single-deployment")
            catalog.claim(key, target)
            args = (catalog, key, target, token, "run1", asset)
            before = dict(transform="v1", extractions={"table": "read-ms", "other": "basic"})
            record_use(*args, **before)
            self.assertEqual(review_output(*args, **before)["status"], "current")
            fixed = review_output(*args, transform="v1", extractions={"table": "read-us", "other": "basic"})
            self.assertEqual(fixed["evidence_status"], "current")
            self.assertEqual(fixed["review_claims"], ["latency"])
            self.assertEqual(catalog.affected(key, extraction="read-ms")[0]["run"], "run1")
            self.assertEqual(assets.dumps(asset), original)
            self.assertEqual(store.status("lab", "table")["sha256"], digest)


if __name__ == "__main__":
    unittest.main(verbosity=2)
