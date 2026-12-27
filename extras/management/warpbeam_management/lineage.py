"""Owner-only lineage over committed P1/P4 records and explicit downstream receipts."""
import argparse
from collections import deque
import json
from pathlib import Path
import re
import sqlite3

from warpbeam.contracts import identity, unique_keys

from .analysis import _record
from .catalog import Catalog, CatalogError, fingerprint, now
from .recovery import require


# Apply individual statements inside Catalog's existing immediate transaction.
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS lineage_run(
        run TEXT PRIMARY KEY, scope TEXT NOT NULL, receipt TEXT NOT NULL,
        created TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS lineage_output(
        ref TEXT PRIMARY KEY, run TEXT NOT NULL REFERENCES lineage_run, kind TEXT NOT NULL,
        asset TEXT UNIQUE NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS lineage_producer ON lineage_output(run)",
    """CREATE TABLE IF NOT EXISTS lineage_edge(
        run TEXT NOT NULL REFERENCES lineage_run, binding TEXT REFERENCES binding,
        dataset TEXT, version TEXT, part TEXT, parent TEXT REFERENCES lineage_output)""",
    "CREATE INDEX IF NOT EXISTS lineage_source ON lineage_edge(binding,dataset,version,part)",
    "CREATE INDEX IF NOT EXISTS lineage_parent ON lineage_edge(parent)",
    """CREATE TABLE IF NOT EXISTS lineage_change(
        event TEXT PRIMARY KEY, binding TEXT NOT NULL REFERENCES binding,
        dataset TEXT NOT NULL, version TEXT NOT NULL, part TEXT, created TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS lineage_changed ON lineage_change(binding,dataset,version,part)",
    """CREATE TABLE IF NOT EXISTS lineage_notice(
        notice TEXT PRIMARY KEY, event TEXT NOT NULL REFERENCES lineage_change,
        ref TEXT NOT NULL REFERENCES lineage_output, acknowledged TEXT, UNIQUE(event,ref))""",
    "CREATE INDEX IF NOT EXISTS lineage_pending ON lineage_notice(acknowledged)",
)
_ACTION = {"index": "invalidate", "memory": "needs_review"}


def _init(db):
    for statement in _SCHEMA:
        db.execute(statement)


def _active(db, keys):
    scopes = set()
    for key in keys:
        row = Catalog._row(db, key)
        require(row["state"] == "active", "unavailable")
        scopes.add(row["scope"])
    require(len(scopes) == 1, "unavailable")
    return scopes.pop()


def _get(db, run):
    row = db.execute("SELECT * FROM lineage_run WHERE run=?", (identity(run),)).fetchone()
    require(row, "unavailable")
    data = json.loads(row["receipt"])
    require(_active(db, data["bindings"]) == row["scope"], "unavailable")
    return dict(**data, stale=bool(row["stale"]), recorded=row["created"])


def inspect_run(catalog, run):
    with catalog._db() as db:
        return _get(db, run)


def _output(kind, name, version, digest):
    require(kind in ("analysis", "report", "index", "memory") and
            isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest), "invalid_output")
    return dict(kind=kind, name=identity(name), version=identity(version), digest=digest)


def _changed(db, item):
    return db.execute("""SELECT 1 FROM lineage_change WHERE binding=? AND dataset=?
        AND version=? AND (part IS NULL OR ? IS NULL OR part=?)""",
        (item["binding"], item["dataset"], item["version"], item["partition"], item["partition"])).fetchone()


def _save(db, run, transform, origin, inputs, outputs, bindings, stale=False):
    scope = _active(db, bindings)
    require(0 < len(bindings) <= 64 and 0 < len(inputs) <= 256 and 0 < len(outputs) <= 16, "run_budget")
    for item in outputs:
        item["ref"] = fingerprint([scope, run, item])
    receipt = dict(run=identity(run), scope=scope, transform=identity(transform), origin=origin,
                   bindings=sorted(bindings), inputs=inputs, outputs=outputs)
    existing = db.execute("SELECT receipt FROM lineage_run WHERE run=?", (run,)).fetchone()
    if existing:
        require(json.loads(existing[0]) == receipt, "run_conflict")
        return dict(status="duplicate", **_get(db, run))
    require(not stale, "stale_input")
    db.execute("INSERT INTO lineage_run VALUES(?,?,?,?,0)", (run, scope, json.dumps(receipt), now()))
    for item in outputs:
        asset = fingerprint([scope, origin.get("binding"), item["kind"], item["name"], item["version"]])
        require(not db.execute("SELECT 1 FROM lineage_output WHERE asset=?", (asset,)).fetchone(),
                "output_conflict")
        db.execute("INSERT INTO lineage_output VALUES(?,?,?,?)", (item["ref"], run, item["kind"], asset))
    for item in inputs:
        if "parent" in item:
            db.execute("INSERT INTO lineage_edge(run,parent) VALUES(?,?)", (run, item["parent"]))
        else:
            pin = tuple(item[k] for k in ("binding", "dataset", "version", "partition"))
            require(not _changed(db, item), "stale_input")
            db.execute("INSERT INTO lineage_edge VALUES(?,?,?,?,?,NULL)", (run, *pin))
    return dict(status="recorded", **_get(db, run))


def capture(catalog, run, original, *, binding=None):
    """Import an existing P1 report (with binding) or P4 analysis. Never infer declared inputs."""
    identity(original)
    with catalog._db(write=True) as db:
        _init(db)
        if binding is not None:
            row = db.execute("SELECT * FROM output WHERE binding=? AND run=?",
                             (identity(binding), original)).fetchone()
            require(row, "unavailable")
            inputs = [dict(binding=binding, dataset=r["doc"], version=str(r["number"]), partition=None,
                           digest=r["digest"], locator=r["locator"], extraction=r["extraction"])
                      for r in db.execute("""SELECT v.*,e.locator,e.extraction FROM use_edge e
                        JOIN revision v ON v.id=e.input WHERE e.output=? ORDER BY e.ordinal LIMIT 257""",
                                          (row["id"],))]
            output = _output("report", row["name"], str(row["number"]), row["digest"])
            origin = dict(report=original, binding=binding)
            return _save(db, run, row["transform"], origin, inputs, [output], {binding})
        data = _record(db, original)
        require(data and data["schema"] == "analysis/1", "unavailable")
        inputs = []
        for item in data["inputs"]:
            part = item["partition"]
            inputs.append(dict(binding=item["binding"], dataset=item["format"], version=item["version"],
                               partition=None if part in ("all", "unknown") else part,
                               digest=item["sha256"], projection=item["projection"]))
        output = _output("analysis", original, "1", data["output"])
        return _save(db, run, data["rule"], dict(analysis=original, evidence=fingerprint(data)),
                     inputs, [output], {i["binding"] for i in inputs})


def derive(catalog, run, transform, inputs, outputs):
    """Owner's completed run. All outputs must share these exact consumed references."""
    require(isinstance(inputs, list) and 0 < len(inputs) <= 256 and len(set(inputs)) == len(inputs)
            and isinstance(outputs, list) and 0 < len(outputs) <= 16, "invalid_receipt")
    with catalog._db(write=True) as db:
        _init(db)
        bindings, stale, pins = set(), False, []
        for ref in inputs:
            row = db.execute("SELECT run FROM lineage_output WHERE ref=?", (identity(ref),)).fetchone()
            require(row, "unavailable")
            parent = _get(db, row["run"])
            bindings.update(parent["bindings"])
            stale |= parent["stale"]
            pins.append(dict(parent=ref, run=row["run"]))
        result = [_output(**output) for output in outputs]
        require(all(o["kind"] != "analysis" for o in result), "invalid_output")
        return _save(db, run, transform, dict(host=True), pins, result, bindings, stale)


def dependents(catalog, ref, *, limit=1000):
    """Reverse lookup starting at one immutable output, including indirect consumers."""
    require(type(limit) is int and 1 <= limit <= 10000, "invalid_budget")
    with catalog._db() as db:
        row = db.execute("SELECT run FROM lineage_output WHERE ref=?", (identity(ref),)).fetchone()
        require(row, "unavailable")
        _get(db, row["run"])
        rows = db.execute("SELECT run,1 FROM lineage_edge WHERE parent=? LIMIT ?", (ref, limit+1))
        hits, complete = _walk(db, rows, limit)
        return dict(hits=hits, coverage="registered_only" if complete else "incomplete")


def _walk(db, seeds, limit):
    # Bound visited edges including repeated paths. Never promote coarse evidence to exact.
    queue, hits, seen = deque(), {}, set()
    queue.extend((run, bool(exact), 0) for run, exact in seeds)
    while queue:
        if not limit:
            return list(hits.values()), False
        run, exact, depth = queue.popleft()
        limit -= 1
        if (run, exact) in seen or (run, True) in seen:
            continue
        seen.add((run, exact))
        data = _get(db, run)
        refs = [o["ref"] for o in data["outputs"]]
        first_depth = hits[run]["depth"] if run in hits else depth
        hits[run] = dict(run=run, depth=first_depth, match="exact" if exact else "possible", outputs=refs)
        if len(queue) > limit:
            return list(hits.values()), False
        for ref in refs:
            children = db.execute("SELECT run FROM lineage_edge WHERE parent=? ORDER BY rowid LIMIT ?",
                                  (ref, limit-len(queue)+1))
            queue.extend((child, exact, depth+1) for child, in children)
            if len(queue) > limit:
                return list(hits.values()), False
    return list(hits.values()), True


def impact(catalog, binding, dataset, version, partition=None, *, event=None, limit=1000):
    """Preview a superseded pin. A stable event ID additionally records the change and outbox."""
    require(type(limit) is int and 1 <= limit <= 10000, "invalid_budget")
    if partition in ("all", "unknown"):
        partition = None
    pin = (identity(binding), identity(dataset), identity(version),
           identity(partition) if partition is not None else None)
    with catalog._db(write=event is not None) as db:
        _active(db, [binding])
        if event is not None:
            identity(event)
            _init(db)
            old = db.execute("SELECT binding,dataset,version,part FROM lineage_change WHERE event=?",
                             (event,)).fetchone()
            if old:
                require(tuple(old) == pin, "event_conflict")
                return dict(status="duplicate")
        elif not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lineage_run'").fetchone():
            return dict(status="preview", hits=[], coverage="registered_only")
        whole_doc = Catalog._row(db, binding)["kind"] == "warpbeam" and partition is None
        seeds = db.execute("""SELECT run,(part=? OR ?) FROM lineage_edge
            WHERE binding=? AND dataset=? AND version=? AND (part IS NULL OR ? IS NULL OR part=?)
            LIMIT ?""", (partition, whole_doc, *pin, partition, limit+1))
        hits, complete = _walk(db, seeds, limit)
        if event is not None:
            require(complete, "incomplete")
            db.execute("INSERT INTO lineage_change VALUES(?,?,?,?,?,?)", (event, *pin, now()))
            for hit in hits:
                db.execute("UPDATE lineage_run SET stale=1 WHERE run=?", (hit["run"],))
                db.execute("""INSERT INTO lineage_notice
                    SELECT lower(hex(randomblob(16))),?,ref,NULL FROM lineage_output
                    WHERE run=? AND kind IN ('index','memory')""", (event, hit["run"]))
        return dict(status="recorded" if event is not None else "preview", hits=hits,
                    coverage="registered_only" if complete else "incomplete")


def alternative(catalog, run, changed, other, *, independent=False):
    """A business-declared alternative is at most a candidate for fresh review."""
    with catalog._db() as db:
        inputs = _get(db, run)["inputs"]
        require(all(type(i) is int and 0 <= i < len(inputs) for i in (changed, other)), "invalid_input")
        a, b = inputs[changed], inputs[other]
        if independent is not True or "parent" in a or "parent" in b:
            return "needs_review"
        if ((a["binding"], a["dataset"]) == (b["binding"], b["dataset"])
                or a["digest"] == b["digest"]
                or "projection" in a and a["projection"] == b.get("projection")):
            return "needs_review"
        return "candidate" if not _changed(db, b) else "needs_review"


def pending(catalog, kind):
    """Private owner queue. Only opaque-version references, never a grant or a source payload."""
    require(kind in _ACTION, "unavailable")
    with catalog._db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lineage_notice'").fetchone():
            return []
        rows = db.execute("""SELECT n.notice,n.ref,o.run FROM lineage_notice n JOIN lineage_output o USING(ref)
                             WHERE n.acknowledged IS NULL AND o.kind=? ORDER BY n.rowid""", (kind,))
        result = []
        for notice, ref, run in rows:
            try:
                _get(db, run)
            except CatalogError:
                continue
            result.append(dict(notice=notice, ref=ref, action=_ACTION[kind]))
            if len(result) == 100:
                break
        return result


def acknowledge(catalog, kind, notice):
    """Owner confirms a durable consumer receipt. Never clears stale or updates the source."""
    require(kind in _ACTION, "unavailable")
    with catalog._db(write=True) as db:
        row = db.execute("""SELECT o.run FROM lineage_notice n JOIN lineage_output o USING(ref)
                            WHERE n.notice=? AND o.kind=?""", (identity(notice), kind)).fetchone()
        require(row, "unavailable")
        _get(db, row["run"])
        db.execute("UPDATE lineage_notice SET acknowledged=coalesce(acknowledged,?) WHERE notice=?",
                   (now(), notice))
    return dict(status="acknowledged")


def main():
    cli = argparse.ArgumentParser(prog="warpbeam-lineage")
    commands = dict(capture=capture, derive=derive, inspect=inspect_run, impact=impact,
                    dependents=dependents, pending=pending, ack=acknowledge)
    cli.add_argument("action", choices=commands)
    cli.add_argument("--catalog", type=Path, required=True)
    cli.add_argument("--plan", type=Path, required=True)
    args = cli.parse_args()
    try:
        with args.plan.open("rb") as f:
            raw = f.read(65537)
        require(len(raw) <= 65536, "invalid_plan")
        plan = json.loads(raw, object_pairs_hook=unique_keys)
        result = commands[args.action](Catalog(args.catalog), **plan)
    except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError, sqlite3.Error) as exc:
        print(json.dumps(dict(error=str(exc) if isinstance(exc, CatalogError) else "unavailable")))
        return 2
    print(json.dumps(result))
    return 5 if isinstance(result, dict) and result.get("coverage") == "incomplete" else 0


if __name__ == "__main__":
    raise SystemExit(main())
