"""Run the actual CLI dispatch against a synthetic host-provided knowledge record."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, assets
from warpbeam_management.cli import main


class CommandLine(unittest.TestCase):
    def test_local_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            catalog, home, asset = base / "catalog", base / "library", base / "report.json"

            def invoke(*command, code=0, token=""):
                out = io.StringIO()
                args = ["warpbeam-management", "--catalog", str(catalog), *map(str, command)]
                with patch.object(sys, "argv", args), redirect_stdout(out), \
                        patch.dict(os.environ, WARPBEAM_TOKEN=token):
                    self.assertEqual(main(), code)
                self.assertNotIn(str(base), out.getvalue())
                if token:
                    self.assertNotIn(token, out.getvalue())
                return json.loads(out.getvalue())

            invoke("init")
            card = invoke("register", "library", "--role", "development", "--host", "test",
                          "--kind", "warpbeam", "--scope", "lab", "--capability", "review")
            self.assertFalse(home.exists())
            key = card["id"]
            wb = WarpBeam(home)
            wb.ingest_text("lab", "one", 1, "Observed delay of 23 ms.")
            grant = wb.grant("analyst", "lab")
            token = grant["token"]
            with wb.reader(token) as reader:
                ref = reader.search("delay")["results"][0]["ref"]
                report = reader.pack_asset(dict(id="timing", items=[dict(ref=ref)], claims=[
                    dict(id="speed", by="analyst", text="Check time", requires=[0])]))
            asset.write_bytes(assets.dumps(report))
            where = [key, "--path", home, "--instance", "fixture-1"]
            use = [*where, "--run", "run1", "--asset", asset, "--transform", "v1", "--rule", "one=r1"]
            self.assertEqual(invoke("claim", *where)["state"], "active")
            self.assertEqual(invoke("check", *where)["state"], "active")
            self.assertEqual(invoke("record", *use, token=token)["status"], "recorded")
            self.assertEqual(invoke("review", *use, token=token)["status"], "current")
            self.assertEqual(invoke("affected", key, "--doc", "one")[0]["run"], "run1")
            self.assertEqual(invoke("review", *use, code=2), {"status": "unavailable"})
            self.assertEqual(invoke("sync", *where, code=2), {"error": "unavailable"})
            wb.withdraw("lab", "one", 2)
            self.assertEqual(invoke("review", *use, token=token, code=5)["review_claims"], ["speed"])
            invoke("freeze", key)
            self.assertEqual(invoke("review", *use, token=token, code=2), {"status": "unavailable"})
