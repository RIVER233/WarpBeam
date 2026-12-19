"""Reject accidental empty or completely skipped test runs."""
import sys
import unittest

suite = unittest.defaultTestLoader.discover("tests")
result = unittest.TextTestRunner(verbosity=2).run(suite)
print(f"{result.testsRun} tests, {len(result.skipped)} skipped")
sys.exit(int(not result.wasSuccessful() or result.testsRun <= len(result.skipped)))
