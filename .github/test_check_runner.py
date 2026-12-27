"""Fault probes for the CI runner using tiny, disposable discovery trees."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "check.py"


class RunnerTest(unittest.TestCase):
    def run_suite(self, sources, expected, *markers):
        with tempfile.TemporaryDirectory() as tmp:
            tests = Path(tmp) / "tests"
            tests.mkdir()
            for i, source in enumerate(sources):
                (tests / f"test_{i}.py").write_text("import unittest\n" + source, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-IB", RUNNER, "--workers", "2"], cwd=tmp,
                text=True, capture_output=True, timeout=45)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, expected, output)
            for marker in markers:
                self.assertIn(marker, output)

    def test_fail_closed(self):
        ok = "class A(unittest.TestCase):\n    def test_ok(self): pass\n"
        skip = ok.replace("pass", "self.skipTest('optional')")
        failure = ok.replace("pass", "self.fail('injected fault')")
        drift = "import multiprocessing as mp\n" + ok + (
            "if mp.current_process().name != 'MainProcess':\n"
            "    A.test_other = A.test_ok\n    del A.test_ok\n")
        self.run_suite([], 1, "0 tests")
        self.run_suite([skip], 1, "1 tests, 1 skipped")
        self.run_suite([ok, skip], 0, "2 tests, 1 skipped", "optional")
        self.run_suite([failure, ok], 1, "test_0.A.test_ok", "injected fault", "2 tests")
        self.run_suite([ok, drift], 1, "Missing tests:", "test_1.A.test_ok", "test_other")


if __name__ == "__main__":
    unittest.main()
