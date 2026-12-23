"""Reproducible single-host workloads on synthetic document-control records."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter_ns

if __name__ == "__main__" and "--installed" not in sys.argv:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from warpbeam import __version__, access, audit, report
from warpbeam.contracts import Event
from warpbeam.contracts.evidence import Reference
from warpbeam.ingestion import extract
from warpbeam.service import Service
from warpbeam.store import SourceStore, apply_locked


def require(condition):
    if not condition:
        raise RuntimeError("unexpected systems result")


def doc(i):
    return f"PROC-{i:06d}"


def record(i, revision=1):
    body = f"Fictional records policy {doc(i)}. Edition {revision}. Retain the review log for {i%7+1} cycles.".encode()
    event = Event("source/1", "manual", doc(i), "upsert", revision, "text/plain", sha256(body).hexdigest())
    return event, body


def anchor(i, revision=1):
    event, body = record(i, revision)
    passage, = extract(event.media_type, body)
    return str(Reference(event.source_id, event.doc_id, revision, event.sha256, passage.chunk_id))


def seed(store, size):
    start = perf_counter_ns()
    for base in range(0, size, 250):
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for i in range(base, min(base + 250, size)):
                event, body = record(i)
                require(apply_locked(db, event, lambda: body) == "applied")
    return round((perf_counter_ns()-start)/1e6, 3)


def measure(fn, count):
    fn(0)
    times = []
    for i in range(1, count+1):
        start = perf_counter_ns()
        fn(i)
        times.append(round((perf_counter_ns()-start)/1e6, 4))
    ordered = sorted(times)
    stats = {f"p{p}": ordered[ceil(count*p/100)-1] for p in ([50, 95, 99] if count >= 100 else [50])}
    return dict(stats, maximum=max(times), samples=times)


def workload(home, size):
    store = SourceStore(home)
    elapsed = seed(store, size)
    metrics = {}
    db_size = (home/"sources.sqlite").stat().st_size
    wal = home/"sources.sqlite-wal"
    if wal.exists():
        db_size += wal.stat().st_size
    result = dict(documents=size, load_ms=elapsed, docs_per_second=round(size*1000/elapsed, 1),
                  db_bytes=db_size, ms=metrics)
    with store.connect() as db:
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
        for name in ("heads", "indexed", "passages"):
            require(db.execute(f"SELECT count(*) FROM {name}").fetchone()[0] == size)
    service = Service(home, pool=True)
    try:
        ids = [doc(i) for i in range(size-128, size)]
        refs = [anchor(i) for i in range(size-128, size)]
        signatures = {}
        for width, count in ((8, 10), (None, 5), (128, 100)):
            token = access.grant(home, "reader", "manual", documents=ids[-width:] if width else None)["token"]

            def search(i):
                idx = -1 - i % (width or 128)
                page, status, code = service.agent_call(token, "search", {"query":ids[idx]})
                require(status == 200 and code == 0)
                hit, = page["results"]
                require(hit["ref"] == refs[idx])
                return page

            name = str(width or "domain")
            metrics["search_"+name] = measure(search, count)
            signatures[name] = search(0)
    finally:
        service.close()

    result["read_sha256"] = sha256(json.dumps(signatures, sort_keys=True).encode()).hexdigest()
    items = [dict(ref=r) for r in refs[-64:]]
    for n in (1, 8, 32, 64):
        def verify(i):
            checked = audit.check(home, token, {"items":items[:n]})
            require(checked["status"] == "current" and
                    checked["snapshot_id"] == signatures["128"]["snapshot_id"])
        metrics[f"audit_{n}"] = measure(verify, 10)

    # Prepare source objects outside the timer. One ingest and durable commit per call.
    changes = [record(size-1, i) for i in range(2, 14)]
    for event, body in changes:
        (home/event.sha256).write_bytes(body)

    def update(i):
        require(store.ingest(changes[i][0], home) == "applied")

    metrics["update"] = measure(update, 11)
    require(store.resolve(refs[-1])["status"] == "stale")
    require(store.resolve(refs[-2])["status"] == "ok")
    for n in (1, 8, 32, 64):
        claims = [dict(id=f"c{i}", requires=[0, 1] if i < n else [0]) for i in range(64)]
        def check(i):
            response = report.check(home, token, dict(items=items[-2:], claims=claims))
            require(response["review"] == [dict(id=f"c{k}", indexes=[1]) for k in range(n)])
        metrics[f"fanout_{n}"] = measure(check, 10)
    return result


def concurrent(home, readers, rounds=25):
    """Race independent connections at each revision boundary, with a stable control."""
    store = SourceStore(home)
    seed(store, 128)
    token = access.grant(home, "check", "manual", documents=[doc(0), doc(1)])["token"]
    seen = {"before": 0, "after": 0}
    write_ms, read_ms = [], []
    with ThreadPoolExecutor(max_workers=readers+1) as pool:
        for rev in range(1, rounds+1):
            gate = Barrier(readers+1, timeout=10)
            items = [{"ref": anchor(0, rev)}, {"ref": anchor(0, rev+1)}, {"ref": anchor(1)}]
            event, body = record(0, rev+1)
            (home/event.sha256).write_bytes(body)

            def write():
                gate.wait()
                start = perf_counter_ns()
                require(store.ingest(event, home) == "applied")
                return round((perf_counter_ns()-start)/1e6, 4)

            def read():
                gate.wait()
                start = perf_counter_ns()
                checked = audit.check(home, token, dict(items=items))
                elapsed = round((perf_counter_ns()-start)/1e6, 4)
                issue, = checked["issues"]
                require(issue["status"] == "stale" and issue["index"] in (0, 1))
                return ("after" if issue["index"] == 0 else "before"), elapsed

            writer = pool.submit(write)
            clients = [pool.submit(read) for _ in range(readers)]
            write_ms.append(writer.result())
            for client in clients:
                outcome, elapsed = client.result()
                seen[outcome] += 1
                read_ms.append(elapsed)
            require(audit.check(home, token, dict(items=items))["issues"] == [dict(index=0, status="stale")])
    return dict(readers=readers, writes=rounds, observed=seen, read_ms=read_ms, write_ms=write_ms)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[1000])
    parser.add_argument("--installed", action="store_true", help="use installed package or explicit PYTHONPATH")
    args = parser.parse_args()
    runs, races = [], []
    for size in args.sizes:
        if not 128 <= size <= 100000:
            parser.error("size must be between 128 and 100000")
        with TemporaryDirectory() as path:
            runs.append(workload(Path(path), size))
            print(size, runs[-1]["load_ms"], "ms loaded", file=sys.stderr)
    for readers in (1, 4):
        with TemporaryDirectory() as path:
            races.append(concurrent(Path(path), readers))
    print(json.dumps(dict(version=__version__, python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
                          platform=sys.platform, runs=runs, races=races), indent=2))
