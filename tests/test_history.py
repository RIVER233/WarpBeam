import json
import tempfile
import unittest
from pathlib import Path

from warpbeam import WarpBeam, graph, graph_view, history, vault
from warpbeam.contracts import SourceError
from warpbeam.graph import Link, Span


class Delivery(unittest.TestCase):
    def test_review_change_then_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "snapshot"
            wb = WarpBeam(Path(tmp) / "library")
            for doc in ("A", "B"):
                wb.ingest_text("lab", doc, 1, "Private marker measured 23 degrees.")
            reader = wb.reader(wb.grant("researcher", "lab")["token"])
            refs = [r["ref"] for r in reader.search("measured")["results"]]
            items = [r["citation"] for r in reader.resolve_evidence(
                [dict(ref=ref, quote="23 degrees") for ref in refs])["results"]]
            asset = reader.pack_asset(dict(id="report", items=items, claims=[
                dict(id="value", text="23", by="author", requires=[0, 1]),
                dict(id="summary", text="interpretation", by="peer", requires=[], depends_on=["value"])]))
            edge = Link("measurement", "index", "mentions", refs[0], refs[0],
                        (Span(""), Span("measured")), "editor")
            key = graph.propose(wb.home, edge)
            graph.review(wb.home, key, "owner", "accepted")
            graph_view.register(wb.home, "report", [key])
            vault.transfer(wb.home, "backup", base)
            pin = history.delivery(base, asset, note="report")["pin"]

            def compare():
                return history.delivery(base, asset, note="report", home=wb.home, pin=pin)

            self.assertEqual(compare()["status"], "current")
            with self.assertRaisesRegex(SourceError, "delivery_mismatch"):
                history.delivery(base, asset, home=wb.home, pin=pin)
            graph.review(wb.home, key, "owner", "rejected", expected=1)
            self.assertEqual(compare()["status"], "needs_review")
            wb.ingest_text("lab", "A", 2, "Changed")
            result = compare()
            self.assertEqual(result["delivered"]["audit"]["current"], [0, 1])
            self.assertEqual(len(result["current"]["audit"]["current"]), 1)
            self.assertEqual(len(result["current"]["audit"]["review"]), 2)
            self.assertNotIn("Private marker", json.dumps(result))
