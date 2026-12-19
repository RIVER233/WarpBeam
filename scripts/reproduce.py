"""Offline storage benchmark and fault probes. Prints only portable measurements."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import systems
from warpbeam import __version__, access, retrieval
from warpbeam.store import SourceStore


def fingerprint():
    # No Git installation, paths, user names or machine IDs required.
    digest = hashlib.sha256()
    for path in sorted((ROOT / "src/warpbeam").rglob("*.py")):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def explain():
    """Capture the actual scoped copy SQL, never a statement from a user database."""
    with TemporaryDirectory() as tmp:
        store = SourceStore(Path(tmp))
        systems.seed(store, 1000)
        with store.connect() as db:
            config = {p: db.execute("PRAGMA " + p).fetchone()[0]
                      for p in ("journal_mode", "synchronous", "page_size")}
        with SourceStore(Path(tmp), readonly=True).connect() as db:
            db.execute("BEGIN")
            access.restrict_reads(db, [systems.doc(999)])
            db.execute("CREATE VIRTUAL TABLE temp.scoped USING fts5(tokens)")
            statements = []
            db.set_trace_callback(lambda sql: statements.append(sql)
                                  if sql.startswith("SELECT i.doc_id,i.digest,") else None)
            retrieval._copy_scoped(db, "manual")
            db.set_trace_callback(None)
            query, = statements
            systems.require(db.execute("SELECT count(*) FROM scoped").fetchone()[0] == 1)
            plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + query)]
    return dict(writer=config, allowed=1, documents=1000, sql=query, plan=plan)


def recovery():
    # Run in subprocesses so the exit probes also import the checkout.
    result = []
    for group, filename in (("tests/integration", "test_systems.py"), ("tests", "test_vault.py")):
        proc = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover",
                               "-s", group, "-p", filename, "-v"], cwd=ROOT,
                              env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
                              capture_output=True, text=True, timeout=120)
        names = [line.split()[0] for line in proc.stderr.splitlines()
                 if line.startswith("test_") and line.endswith(" ... ok")]
        if proc.returncode or not names or f"Ran {len(names)} tests" not in proc.stderr:
            raise RuntimeError(f"Run {filename} separately to inspect failure or skipped tests")
        result.extend(names)
    return result


def summarize(runs, races):
    rows = []
    for size in sorted({r["documents"] for r in runs}):
        group = [r for r in runs if r["documents"] == size]
        systems.require(len({r["read_sha256"] for r in group}) == 1)
        def ms(op, stat="p50"):
            return median(r["ms"][op][stat] for r in group)
        rows.append(dict(documents=size, load_docs_s=median(r["docs_per_second"] for r in group),
                         db_bytes=median(r["db_bytes"] for r in group),
                         search128_p50=ms("search_128"), search128_p95=ms("search_128", "p95"),
                         search128_p99=ms("search_128", "p99"), domain_p50=ms("search_domain"),
                         update_p50=ms("update"), audit64_p50=ms("audit_64"), fanout64_p50=ms("fanout_64")))
    return dict(medians=rows, before=sum(r["observed"]["before"] for r in races),
                after=sum(r["observed"]["after"] for r in races),
                post_commit=sum(r["writes"] for r in races))


def run(full):
    runs, races = [], []
    for trial in range(3 if full else 1):
        for size in ([1000, 10000, 100000] if full else [1000]):
            print(f"Round {trial+1}, {size} synthetic records", file=sys.stderr)
            with TemporaryDirectory() as tmp:
                runs.append(systems.workload(Path(tmp), size))
        for readers in (1, 4):
            with TemporaryDirectory() as tmp:
                races.append(systems.concurrent(Path(tmp), readers))
    return dict(version=__version__, source_sha256=fingerprint(), python=sys.version.split()[0],
                sqlite=sqlite3.sqlite_version, platform=sys.platform, explain=explain(),
                passed=recovery(), summary=summarize(runs, races), runs=runs, races=races)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="three fresh trials at 1k, 10k and 100k")
    args = parser.parse_args()
    data = run(args.full)
    print(json.dumps(data["summary"], indent=2), file=sys.stderr)
    print(json.dumps(data, indent=2))
