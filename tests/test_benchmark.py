import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from warpbeam import benchmark as b
from warpbeam.contracts import SourceError
from warpbeam.store import SourceStore


class Benchmark(unittest.TestCase):
    def test_demo_replay_and_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            store = SourceStore(home)
            ref = b.demo(home)["ref"]
            self.assertEqual(b.demo(home)["ref"], ref)
            self.assertIn("42 MPa", store.resolve(ref)["text"])
            self.assertFalse(store.search("retired")["results"])
            with store.connect() as db:
                db.execute("UPDATE heads SET revision=5")
            with self.assertRaisesRegex(SourceError, "occupied"):
                b.demo(home)
            with store.connect() as db:
                self.assertEqual(db.execute("SELECT min(revision) FROM heads").fetchone()[0], 5)

    def test_metrics_and_gold(self):
        metrics = b.score(["x", "b", "a"], {"a", "b"})
        self.assertAlmostEqual(metrics["mrr"], .5)
        self.assertAlmostEqual(metrics["ndcg10"], .6934264, places=6)
        self.assertEqual(b.score(["x"]*5 + ["a"], {"a"})["recall5"], 0)
        data = b.dataset()
        data["cases"][0]["gold"][0][1] = "nonexistent"
        with patch.object(b, "dataset", return_value=data):
            with self.assertRaisesRegex(SourceError, "invalid_gold:id"):
                b.evaluate()
        data["cases"] = []
        with patch.object(b, "dataset", return_value=data):
            with self.assertRaises(SourceError):
                b.evaluate()

    def test_isolated_and_reproducible(self):
        with patch("socket.socket.connect", side_effect=AssertionError):
            first = b.evaluate()
            second = b.evaluate()
        for key in ("snapshot_id", "dataset_sha256", "summary"):
            self.assertEqual(first[key], second[key])
        self.assertGreater(first["summary"]["answerable"], 0)
        self.assertEqual(first["summary"]["false_hits"], 0)
        self.assertIn("paraphrase", first["summary"]["misses"])
        json.dumps(first, allow_nan=False)

    def test_export_examples_matches_repo_and_rejects_occupied(self):
        samples = Path(__file__).resolve().parents[1] / "examples"
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "exported"
            summary = b.export_examples(dest)
            self.assertEqual(summary["schema"], "demo-export/1")
            self.assertEqual(summary["files"],
                             ["1-upsert.json", "2-upsert.json", "3-withdraw.json", "mixed.json"])
            self.assertEqual(summary["objects"], 3)
            for name in summary["files"]:
                self.assertEqual((dest / name).read_bytes(), (samples / name).read_bytes())
            for obj in (samples / "objects").iterdir():
                self.assertEqual((dest / "objects" / obj.name).read_bytes(), obj.read_bytes())
            # Repeat export into the same untouched directory is idempotent.
            self.assertEqual(b.export_examples(dest), summary)
            (dest / "extra.txt").write_text("nope", encoding="utf-8")
            with self.assertRaisesRegex(SourceError, "target_occupied"):
                b.export_examples(dest)
            (dest / "extra.txt").unlink()
            (dest / "2-upsert.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(SourceError, "target_occupied"):
                b.export_examples(dest)

    def test_walkthrough_replays_lifecycle_and_regression(self):
        with patch("socket.socket.connect", side_effect=AssertionError):
            report = b.walkthrough()
        self.assertEqual(report["schema"], "walkthrough/1")
        self.assertGreater(report["total_ms"], 0)
        init, rep, wd = report["steps"]
        self.assertEqual([s["step"] for s in report["steps"]], ["init", "replace", "withdraw"])
        self.assertIn("42 MPa", init["text"])
        self.assertIn("46 MPa", rep["text"])
        self.assertEqual(rep["previous_ref_resolve"],
                         {"schema": "resolve/1", "status": "stale", "http_status": 409})
        self.assertEqual(wd["ef204_hits"], 0)
        self.assertEqual(wd["previous_ref_resolve"],
                         {"schema": "resolve/1", "status": "stale", "http_status": 409})
        self.assertEqual(wd["remaining_han_hit"]["doc_id"], "EF-2040")
        reg = report["ranking"]["regression_example"]
        self.assertEqual(reg["id"], "han")
        self.assertEqual(reg["lexical_rank"], 1)
        self.assertEqual(reg["h2_rank"], 2)
        self.assertEqual(reg["h2_recall10"], 1.0)
        self.assertLess(reg["h2_ndcg10"], reg["lexical_ndcg10"])
        self.assertIn("han", report["ranking"]["pairs"]["h2"]["regressed"])
