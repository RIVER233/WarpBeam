"""Run complete unittest discovery on one runner, optionally by module."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import cache
import io
import multiprocessing
import sys
import unittest


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


class RecordedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = []

    def startTest(self, test):
        super().startTest(test)
        self.started.append(test.id())


@cache
def groups():
    # One discovery per process. Each top-level suite is claimed only once,
    # so its setUpModule/tearDownModule and class fixtures stay together.
    return tuple(unittest.defaultTestLoader.discover("tests"))


def run_group(index):
    selected = groups()[index]
    log = io.StringIO()
    result = unittest.TextTestRunner(
        stream=log, verbosity=2, resultclass=RecordedResult
    ).run(selected)
    return result.wasSuccessful(), result.started, len(result.skipped), log.getvalue()


def main(workers):
    suite = unittest.defaultTestLoader.discover("tests")
    if workers == 1:
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        passed, total, skipped = result.wasSuccessful(), result.testsRun, len(result.skipped)
    else:
        expected = Counter(t.id() for t in cases(suite))
        actual = Counter()
        passed, skipped = True, 0
        with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
            order = sorted(enumerate(suite), key=lambda pair: -pair[1].countTestCases())
            jobs = {i: pool.submit(run_group, i) for i, _ in order}
            # Present complete logs in discovery order, regardless of completion order.
            for i in range(len(jobs)):
                ok, started, skips, log = jobs[i].result()
                sys.stderr.write(log)
                passed &= ok
                actual.update(started)
                skipped += skips
        total = actual.total()
        if expected != actual:
            print("Missing tests:", expected - actual, "extra:", actual - expected, file=sys.stderr)
            passed = False
    print(f"{total} tests, {skipped} skipped")
    return int(not passed or total <= skipped)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    sys.exit(main(parser.parse_args().workers))
