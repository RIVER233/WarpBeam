"""Regression tests for release evidence, without shipping a historical wheel."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import verify_upgrade as upgrade
finally:
    sys.path.pop(0)


class UpgradeProbe(unittest.TestCase):
    def test_wrong_archive_fails_before_execution(self):
        with tempfile.TemporaryDirectory() as name:
            tmp = Path(name)
            wheel = tmp / "wrong.whl"
            wheel.write_bytes(b"wrong archive")
            with patch.object(subprocess, "check_output") as launch:
                with self.assertRaisesRegex(RuntimeError, "digest"):
                    upgrade.verify(wheel, tmp / "unused", tmp)
                launch.assert_not_called()

    def test_isolated_origin_and_version(self):
        with tempfile.TemporaryDirectory() as name:
            tmp = Path(name)
            wheel = tmp / "demo.whl"
            for version in ("0.1.0.dev3", "0.1.0rc1"):
                demo = {"version": version, "ref": "ef1:example"}
                with zipfile.ZipFile(wheel, "w") as z:
                    z.writestr("legacy/__init__.py", "")
                    z.writestr("legacy/cli.py", "import sys\n"
                               "assert sys.flags.isolated and sys.flags.no_site\n"
                               f"print({json.dumps(demo)!r})")
                with patch.object(upgrade, "DEV3_SHA256", upgrade.checksum(wheel)):
                    if version == "0.1.0.dev3":
                        self.assertEqual(upgrade.previous_demo(wheel, tmp), demo)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "version"):
                            upgrade.previous_demo(wheel, tmp)
