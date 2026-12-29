"""Owner-only two-source comparisons. Analysis never accepts SQL or a server DSN."""
import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time

from warpbeam.contracts import identity, unique_keys

from .catalog import Catalog, CatalogError, Target, fingerprint, now, read_plan, require
from .observe import _file, _sidecars, _stamp, _static
from .recovery import regular


@dataclass(frozen=True)
class Input:
    binding: str
    path: str
    instance: str
    format: str
    version: str
    partition: str
    sha256: str
    batch: str | None = None
    recovery_ref: str | None = None


@dataclass(frozen=True)
class Budget:
    max_bytes: int = 64 * 1024**2
    max_rows: int = 10000
    memory_mib: int = 32
    timeout_ms: int = 10000

    def __post_init__(self):
        for n, low, high in ((self.max_bytes, 1, 128 * 1024**2), (self.max_rows, 1, 20000),
                             (self.memory_mib, 1, 128), (self.timeout_ms, 1, 60000)):
            require(type(n) is int and low <= n <= high, "invalid_budget")


class InputError(CatalogError):
    """An owner-side failure at a known input position. Never include paths or data."""

    def __init__(self, code, input_index):
        super().__init__(code)
        self.input_index = input_index


@contextmanager
def _checking_input(index):
    try:
        yield
    except CatalogError as exc:
        raise InputError(str(exc), index) from None
    except (OSError, sqlite3.Error):
        raise InputError("unavailable", index) from None


def _remaining(deadline):
    left = deadline - time.monotonic()
    require(left > 0, "time_budget")
    return left


def _extract(path, fmt, remaining, deadline):
    if fmt == "pg_columns":
        # A bounded export of visible column counts in one approved schema.
        with path.open("rb") as file:
            raw = file.read(1024**2 + 1)
        require(len(raw) <= 1024**2, "byte_budget")
        data = json.loads(raw, object_pairs_hook=unique_keys)
        require(type(data) is list and all(type(r) is dict and set(r) == {"name", "columns"}
                                           for r in data), "invalid_export")
        rows = [(r["name"], r["columns"]) for r in data]
    else:
        _static(path, invalid="invalid_source")
        uri = path.as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
            db.set_progress_handler(lambda: time.monotonic() >= deadline, 500)
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            if fmt == "sqlite_columns":
                rows = db.execute("""SELECT name,ncol FROM pragma_table_list
                    WHERE schema='main' AND type='table' AND name NOT GLOB 'sqlite_*' LIMIT ?""",
                                  (remaining + 1,)).fetchall()
            else:
                require(db.execute("""SELECT 1 FROM pragma_table_list WHERE schema='main'
                        AND name='metrics' AND type='table'""").fetchone(), "missing_metrics")
                rows = db.execute("SELECT item_key,amount FROM main.metrics LIMIT ?", (remaining+1,)).fetchall()
        _sidecars(path)
    require(len(rows) <= remaining, "row_budget")
    result = {}
    for key, amount in rows:
        require(isinstance(key, str) and 0 < len(key.encode()) <= 256 and type(amount) is int
                and 0 <= amount <= 10**12, "invalid_metric")
        key = fingerprint(key)
        require(key not in result, "duplicate_key")
        result[key] = amount
    return sorted(result.items())


def _compute(engine, rows, budget, deadline):
    request = json.dumps(dict(engine=engine, memory=budget.memory_mib, rows=rows)).encode()
    cmd = [sys.executable, "-IB", Path(__file__).with_name("_analysis_worker.py")]
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    with tempfile.TemporaryDirectory() as tmp:
        env.update(HOME=tmp, TMPDIR=tmp, TEMP=tmp, TMP=tmp, OPENBLAS_NUM_THREADS="1")
        try:
            proc = subprocess.run(cmd, input=request, capture_output=True, cwd=tmp, env=env,
                                  timeout=_remaining(deadline))
        except subprocess.TimeoutExpired:
            raise CatalogError("time_budget") from None
    require(proc.returncode != 3, "engine_unavailable")
    require(proc.returncode != 5, "memory_budget")
    require(proc.returncode == 0, "engine_failed")
    return json.loads(proc.stdout, object_pairs_hook=unique_keys)


def _authorize(db, catalog, inputs):
    scope = None
    epochs = []
    for i, source in enumerate(inputs):
        with _checking_input(i):
            target = Target(source.path, source.instance)
            row = catalog._checked(db, source.binding, target, "analyze")
            kind = "file" if source.format == "pg_columns" else "sqlite"
            require(row["role"] == "backup" and row["kind"] == kind
                    and scope in (None, row["scope"]), "unavailable")
        scope = row["scope"]
        epochs.append(row["epoch"])
    return epochs


def _record(db, run):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_run'").fetchone():
        row = db.execute("SELECT evidence FROM analysis_run WHERE run=?", (run,)).fetchone()
        if row:
            return json.loads(row[0], object_pairs_hook=unique_keys)


def partition_key(part):
    return None if part in ("all", "unknown") else part


def _pin(item):
    return (item["binding"], item["format"], item["version"],
            partition_key(item["partition"]) or "", item["sha256"])


def check_pins(db, inputs, deadline=None):
    # Build once for pre-existing catalogs. A NULL digest quarantines only an ambiguous pin.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_pin'").fetchone():
        db.execute("""CREATE TABLE analysis_pin(
            binding TEXT, dataset TEXT, version TEXT, part TEXT, digest TEXT,
            PRIMARY KEY(binding,dataset,version,part)) WITHOUT ROWID""")
        for row, in db.execute("SELECT evidence FROM analysis_run"):
            if deadline is not None:
                _remaining(deadline)
            for item in json.loads(row, object_pairs_hook=unique_keys)["inputs"]:
                db.execute("""INSERT INTO analysis_pin VALUES(?,?,?,?,?)
                              ON CONFLICT DO UPDATE SET digest=NULL WHERE digest<>excluded.digest""", _pin(item))
    for item in inputs:
        pin = _pin(item)
        db.execute("INSERT OR IGNORE INTO analysis_pin VALUES(?,?,?,?,?)", pin)
        require(db.execute("""SELECT 1 FROM analysis_pin WHERE binding=? AND dataset=? AND version=?
                              AND part=? AND digest=?""", pin).fetchone(), "version_conflict")


def analyze(catalog, run, inputs, *, rule, unit, engine="sqlite", budget=Budget(), review=False):
    """Compare two owner-approved frozen inputs. Review never replaces previous evidence."""
    identity(run)
    identity(rule)
    identity(unit)
    deadline = time.monotonic() + budget.timeout_ms / 1000
    require(engine in ("sqlite", "duckdb") and len(inputs) == 2
            and inputs[0].binding != inputs[1].binding, "invalid_request")
    formats = {s.format for s in inputs}
    require(formats == {"sqlite_metrics"} or formats <= {"sqlite_columns", "pg_columns"}
            and unit == "columns", "incompatible_input")
    with catalog._db(timeout=min(2, _remaining(deadline))) as db:
        epochs = _authorize(db, catalog, inputs)
        prior = _record(db, run)
    if review:
        require(prior is not None and [s.binding for s in inputs] ==
                [row["binding"] for row in prior["inputs"]], "unavailable")
    total = 0
    stamps = []
    for i, source in enumerate(inputs):
        with _checking_input(i):
            path = Path(source.path)
            require(path.is_absolute() and path.resolve() == path and regular(path)
                    and not any(c in str(path) for c in "*?[]"), "invalid_file")
            if source.format != "pg_columns":
                _sidecars(path)
            stamps.append(_stamp(path.stat()))
            size = stamps[-1][2]
            if review and source.sha256 == prior["inputs"][i]["sha256"]:
                require(size == prior["inputs"][i]["size"], "input_changed")
            total += size
    require(total <= budget.max_bytes, "byte_budget")
    rows, evidence = [], []
    for i, (source, epoch, stamp) in enumerate(zip(inputs, epochs, stamps)):
        _remaining(deadline)
        with _checking_input(i):
            path = Path(source.path)
            require(_file(path, stamp) == source.sha256, "input_changed")
            try:
                data = _extract(path, source.format, budget.max_rows - sum(map(len, rows)), deadline)
            except sqlite3.Error:
                _remaining(deadline)
                raise CatalogError("invalid_source") from None
        rows.append(data)
        evidence.append(dict(binding=source.binding, epoch=epoch, format=source.format,
                             version=identity(source.version), partition=identity(source.partition),
                             batch=identity(source.batch) if source.batch is not None else None,
                             recovery_ref=identity(source.recovery_ref) if source.recovery_ref is not None else None,
                             sha256=source.sha256, size=stamp[2], rows=len(data), projection=fingerprint(data)))
    computed = _compute(engine, rows, budget, deadline)
    result = computed["result"]
    a, b = inputs
    batch = "unknown" if None in (a.batch, b.batch) else "same_label" if a.batch == b.batch else "different"
    record = dict(schema="analysis/1", template="compare/1", query=computed["query"], engine=engine,
                  engine_version=computed["version"], inputs=evidence, rule=rule, unit=unit,
                  batch=batch, business_consistency="unproven", identical_bytes=a.sha256 == b.sha256,
                  output=fingerprint(result))
    for i, (source, stamp) in enumerate(zip(inputs, stamps)):
        with _checking_input(i):
            path = Path(source.path)
            if source.format != "pg_columns":
                _sidecars(path)
            require(_stamp(path.stat()) == stamp and _file(path, stamp) == source.sha256, "input_changed")
    _remaining(deadline)
    with catalog._db(write=not review, timeout=min(2, _remaining(deadline))) as db:
        require(_authorize(db, catalog, inputs) == epochs, "unavailable")
        _remaining(deadline)
        previous = _record(db, run)
        if review:
            require(prior == previous, "unavailable")
            changes = [i for i in range(2) if previous["inputs"][i] != evidence[i]]
            conditions = [k for k in ("template", "query", "engine", "engine_version", "rule", "unit")
                          if previous[k] != record[k]]
            return dict(status="reproduced" if record == previous else "needs_review",
                        changed_inputs=changes, changed_conditions=conditions,
                        output_matches=record["output"] == previous["output"],
                        batch=batch, business_consistency="unproven")
        if previous is None:
            db.execute("""CREATE TABLE IF NOT EXISTS analysis_run(
                run TEXT PRIMARY KEY, created TEXT NOT NULL, evidence TEXT NOT NULL)""")
        if previous is not None:
            require(previous == record, "run_conflict")
        check_pins(db, evidence, deadline)
        if previous is None:
            db.execute("INSERT INTO analysis_run VALUES(?,?,?)", (run, now(), json.dumps(record, sort_keys=True)))
        _remaining(deadline)
    return dict(status="recorded" if previous is None else "duplicate", run=run, result=result, **record)


def main():
    cli = argparse.ArgumentParser(prog="warpbeam-analysis")
    cli.add_argument("action", choices=("run", "review"))
    cli.add_argument("--catalog", type=Path, required=True)
    cli.add_argument("--run", required=True)
    cli.add_argument("--plan", type=Path, required=True)
    args = cli.parse_args()
    try:
        plan = read_plan(args.plan)
        sources = [Input(**row) for row in plan.pop("inputs")]
        limits = Budget(**plan.pop("budget", {}))
        result = analyze(Catalog(args.catalog), args.run, sources, review=args.action == "review",
                         budget=limits, **plan)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError, sqlite3.Error) as exc:
        print(json.dumps(dict(error=str(exc) if isinstance(exc, CatalogError) else "unavailable")))
        return 2
    print(json.dumps(result))
    return 5 if result["status"] == "needs_review" else 0


if __name__ == "__main__":
    sys.exit(main())
