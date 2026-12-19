import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CliTest(unittest.TestCase):
    def run_cli(self, *args, code=0):
        proc = subprocess.run([sys.executable, "-B", "-m", "warpbeam.cli", *args],
                              cwd=self.root, env=dict(os.environ, WARPBEAM_HOME="env"),
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, code, proc.stderr)
        self.assertNotIn(str(self.root), proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_doctor_and_config(self):
        self.assertTrue(self.run_cli("--home", "override", "doctor")["fts5"])
        self.assertTrue((self.root / "override").is_dir())
        self.assertFalse((self.root / "env").exists())
        self.assertTrue(self.run_cli("doctor")["writable"])
        (self.root / "file").touch()
        self.assertFalse(self.run_cli("--home", "file", "doctor", code=3)["writable"])

    def test_cli_evidence_and_exit_codes(self):
        samples = Path(__file__).resolve().parents[2] / "examples"
        self.run_cli("ingest", samples / "1-upsert.json")
        hit, = self.run_cli("search", "EF-204", "--limit", "1")["results"]
        self.assertIn("42 MPa", self.run_cli("resolve", hit["ref"])["text"])
        self.assertEqual(self.run_cli("resolve", hit["ref"], "--domain", "other", code=6),
                         {"schema": "resolve/1", "status": "denied", "http_status": 403})
        self.run_cli("source", "apply", samples / "2-upsert.json")
        self.assertEqual(self.run_cli("resolve", hit["ref"], code=5),
                         {"schema": "resolve/1", "status": "stale", "http_status": 409})
        self.assertEqual(self.run_cli("search", "EF-204")["results"], [])
        self.assertEqual(self.run_cli("ingest", samples / "2-upsert.json")["status"], "indexed")
        self.assertEqual(self.run_cli("resolve", "bad", code=2)["http_status"], 422)
        self.assertEqual(self.run_cli("search", "***", code=2)["error"], "invalid_query")
        self.assertEqual(self.run_cli("search", "EF-204", "--limit", "0", code=2)["error"],
                         "invalid_query")

    def test_errors_are_structured(self):
        self.assertEqual(self.run_cli("source", "status", "lab", "x", code=4)["error"], "missing")
        self.assertEqual(self.run_cli("ingest", "missing.json", code=4)["error"], "missing")
        (self.root / "folder").mkdir()
        self.assertEqual(self.run_cli("ingest", "folder", code=2)["error"], "invalid_event")
        (self.root / "bad").write_text('{"revision":1,"revision":2}')
        out = self.run_cli("source", "apply", "bad", code=2)
        self.assertEqual(out["error"], "invalid_event")

    def test_version_pretty_utf8_and_wheel_demo_modes(self):
        from warpbeam import __version__
        ver = subprocess.run([sys.executable, "-B", "-m", "warpbeam.cli", "--version"],
                             cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(ver.returncode, 0)
        self.assertEqual(ver.stdout.strip(), f"warpbeam {__version__}")

        walk = subprocess.run(
            [sys.executable, "-B", "-m", "warpbeam.cli", "--pretty", "demo", "--walkthrough"],
            cwd=self.root, env=dict(os.environ, WARPBEAM_HOME="env", PYTHONIOENCODING="utf-8"),
            capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(walk.returncode, 0, walk.stderr)
        self.assertNotIn(str(self.root), walk.stdout + walk.stderr)
        self.assertIn("\n  ", walk.stdout)
        self.assertIn("混凝土", walk.stdout)
        self.assertEqual(json.loads(walk.stdout)["schema"], "walkthrough/1")
        self.assertFalse((self.root / "env").exists())

        exported = self.run_cli("demo", "--export", "staged")
        self.assertEqual(exported["schema"], "demo-export/1")
        demo = self.run_cli("demo")
        self.run_cli("ingest", "staged/2-upsert.json")
        self.assertEqual(self.run_cli("resolve", demo["ref"], code=5),
                         {"schema": "resolve/1", "status": "stale", "http_status": 409})
        self.run_cli("source", "apply", "staged/3-withdraw.json")
        han = subprocess.run(
            [sys.executable, "-B", "-m", "warpbeam.cli", "--pretty", "search", "混凝土"],
            cwd=self.root, env=dict(os.environ, WARPBEAM_HOME="env", PYTHONIOENCODING="utf-8"),
            capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(han.returncode, 0, han.stderr)
        self.assertIn("混凝土", han.stdout)
        self.assertEqual(json.loads(han.stdout)["results"][0]["doc_id"], "EF-2040")
