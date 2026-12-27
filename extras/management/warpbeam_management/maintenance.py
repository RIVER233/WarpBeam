"""One owner-approved action: copy a verified recovery set into a fresh private slot."""
import argparse
from dataclasses import asdict, dataclass
import errno
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import time

from warpbeam.contracts import identity, unique_keys

from .catalog import Catalog, CatalogError, Target, fingerprint, now
from .recovery import directory, regular, require, space, verify


@dataclass(frozen=True)
class Job:
    binding: str
    home: str
    instance: str
    bundle: str
    pin: str
    root: str
    worker: str
    expires: int
    max_bytes: int = 64 * 1024**2


def _init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mirror_gate(
        id INTEGER PRIMARY KEY CHECK(id=1), stopped INTEGER NOT NULL, generation INTEGER NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO mirror_gate VALUES(1,0,0)")
    db.execute("""CREATE TABLE IF NOT EXISTS mirror_job(
        operation TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE, binding TEXT NOT NULL REFERENCES binding,
        destination TEXT NOT NULL, plan TEXT NOT NULL, approved INTEGER NOT NULL,
        started TEXT, finished TEXT, state TEXT NOT NULL, reason TEXT)""")


def switch(catalog, stopped):
    """An explicit stop invalidates outstanding approvals even after resume."""
    require(type(stopped) is bool, "invalid_switch")
    with catalog._db(write=True) as db:
        _init(db)
        db.execute("UPDATE mirror_gate SET stopped=?,generation=generation+1 WHERE stopped<>?",
                   (stopped, stopped))
        return dict(db.execute("SELECT stopped,generation FROM mirror_gate").fetchone())


def _root(path):
    path = Path(path)
    require(path.is_absolute() and directory(path), "invalid_directory")
    stat = path.stat()
    require(stat.st_ino, "invalid_directory")
    return fingerprint([os.path.normcase(str(path)), stat.st_dev, stat.st_ino])


def _source(db, cat, job):
    return cat._checked(db, identity(job.binding), Target(job.home, job.instance), "backup_all")


def _gate(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mirror_gate'").fetchone():
        return 0
    stopped, generation = db.execute("SELECT stopped,generation FROM mirror_gate WHERE id=1").fetchone()
    require(not stopped, "stopped")
    return generation


def _baseline(db, binding, destination):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mirror_job'").fetchone():
        return 0
    # Only two operations with disjoint bindings AND destinations may overlap.
    count, blocked = db.execute("""SELECT count(*),max(state IN ('pending','rollback_failed'))
        FROM mirror_job WHERE started IS NOT NULL AND (binding=? OR destination=?)""",
                                (binding, destination)).fetchone()
    require(not blocked, "conflict")
    return count


def _files(root, budget):
    require(directory(root) and directory(root / "parts") and directory(root / "native"), "invalid_set")
    paths = [root / "recovery.json"]
    for folder in ("native", "parts"):
        for p in (root / folder).iterdir():
            require(len(paths) < 520, "size_budget")
            paths.append(p)
    files = {}
    total = 0
    for path in paths:
        require(regular(path), "invalid_file")
        size = path.stat().st_size
        total += size
        require(total <= budget, "size_budget")
        files[path.relative_to(root)] = size
    return files


def _verify(job, root, row):
    files = _files(root, job.max_bytes)
    meta, missing = verify(root, job.pin)
    require(not missing and meta["binding"] == job.binding and meta["epoch"] == row["epoch"]
            and meta["domain"] == row["scope"], "wrong_set")
    return files


def _deadline(job):
    require(type(job.expires) is int and 0 < job.expires - time.time() <= 3600, "expired")


def _prepare(cat, job):
    _deadline(job)
    require(type(job.max_bytes) is int and 0 < job.max_bytes <= 128 * 1024**2, "size_budget")
    bundle, root, home = map(Path, (job.bundle, job.root, job.home))
    origin, destination = _root(bundle), _root(root)
    require(home.is_absolute() and directory(home) and not any(
        root.is_relative_to(p) or p.is_relative_to(root) for p in (bundle, home, cat.path)),
        "unsafe_layout")
    with cat._db() as db:
        row = _source(db, cat, job)
        generation = _gate(db)
        baseline = _baseline(db, job.binding, destination)
    files = _verify(job, bundle, row)
    plan = dict(action="mirror/1", worker=identity(job.worker), host=row["host"], binding=job.binding,
                epoch=row["epoch"], scope=row["scope"], pin=job.pin, request=fingerprint(asdict(job)),
                origin=origin, destination=destination, generation=generation, baseline=baseline,
                expires=job.expires, max_bytes=job.max_bytes, bytes=sum(files.values()), files=len(files))
    return plan, files


def plan(cat, job):
    data, _ = _prepare(cat, job)
    return dict(plan=data, digest=fingerprint(data))


def _guard(db, cat, job, data, before=False):
    _source(db, cat, job)
    require(_gate(db) == data["generation"], "approval_invalidated")
    require(_root(job.root) == data["destination"] and _root(job.bundle) == data["origin"], "target_changed")
    if before:
        require(_baseline(db, job.binding, data["destination"]) == data["baseline"], "conflict")
    _deadline(job)


def approve(cat, job, digest):
    """Trusted owner only. The exact reviewed digest is required, never generated as part of apply."""
    data, _ = _prepare(cat, job)
    require(fingerprint(data) == digest, "plan_changed")
    with cat._db(write=True) as db:
        _init(db)
        _guard(db, cat, job, data, True)
        db.execute("""INSERT OR IGNORE INTO mirror_job
            (operation,digest,binding,destination,plan,approved,state) VALUES(?,?,?,?,?,?,'approved')""",
                   (secrets.token_hex(16), digest, job.binding, data["destination"], json.dumps(data),
                    int(time.time())))
        return dict(db.execute("SELECT operation,state FROM mirror_job WHERE digest=?", (digest,)).fetchone())


def _job(db, op):
    row = db.execute("SELECT * FROM mirror_job WHERE operation=?", (identity(op),)).fetchone()
    require(row, "unavailable")
    return row


def status(cat, op):
    with cat._db() as db:
        row = _job(db, op)
        return {k: row[k] for k in ("operation", "digest", "state", "reason", "approved", "started", "finished")}


def _finish(db, op, state, reason=None):
    count = db.execute("""UPDATE mirror_job SET state=?,reason=?,finished=?
                         WHERE operation=? AND state='pending'""", (state, reason, now(), op)).rowcount
    require(count == 1, "conflict")


def _copy_file(source, dest, size):
    # Never follow a growing file past its approved size.
    require(regular(source), "source_changed")
    with source.open("rb") as src, dest.open("xb") as dst:
        while size:
            chunk = src.read(min(size, 256 * 1024))
            require(chunk, "source_changed")
            dst.write(chunk)
            size -= len(chunk)
        require(not src.read(1), "source_changed")
        dst.flush()
        os.fsync(dst.fileno())


def _move(source, dest):
    require(directory(source) and not os.path.lexists(dest), "slot_conflict")
    source.rename(dest)


def _reason(exc):
    if isinstance(exc, CatalogError):
        return str(exc)
    if (isinstance(exc, OSError) and exc.errno == errno.ENOSPC
            or getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL):
        return "disk_full"
    return "io_or_verification_failed"


def apply(cat, job, op):
    with cat._db() as db:
        row = _job(db, op)
        require(row["state"] == "approved", "already_claimed")
        require(json.loads(row["plan"])["request"] == fingerprint(asdict(job)), "plan_changed")
    data, files = _prepare(cat, job)
    root = Path(job.root)
    slot = root / op
    stage, ready = slot / "stage", slot / "verified"
    with cat._db(write=True) as db:
        row = _job(db, op)
        require(json.loads(row["plan"])["generation"] == data["generation"], "approval_invalidated")
        require(row["state"] == "approved" and row["digest"] == fingerprint(data), "conflict")
        require(time.time() >= row["approved"], "clock_changed")
        _guard(db, cat, job, data, True)
        require(not os.path.lexists(slot), "slot_conflict")
        db.execute("UPDATE mirror_job SET state='pending',started=? WHERE operation=?", (now(), op))
    # The operation is now durably claimed. Never retry it, including after a lost reply.
    created = False
    published = False
    try:
        space(root, data["bytes"])
        with cat._db() as db:
            _guard(db, cat, job, data)
        slot.mkdir(mode=0o700)
        stage.mkdir(mode=0o700)
        created = True
        for name in ("native", "parts"):
            (stage / name).mkdir()
        for name, size in files.items():
            with cat._db() as db:
                _guard(db, cat, job, data)
            _copy_file(Path(job.bundle) / name, stage / name, size)
        _verify(job, stage, data)
        require(_verify(job, Path(job.bundle), data) == files, "source_changed")
        # Serialize the final fence and rename with stop, freeze and other publishers.
        with cat._db(write=True) as db:
            require(_job(db, op)["state"] == "pending", "conflict")
            _guard(db, cat, job, data)
            _move(stage, ready)
            published = True
            _finish(db, op, "verified")
    except (OSError, ValueError, sqlite3.Error) as exc:
        if published or os.path.lexists(ready):
            return status(cat, op)
        state = "blocked"
        if created:
            try:
                require(_root(root) == data["destination"], "target_changed")
                _move(stage, slot / "quarantine")
                state = "rolled_back"
            except (OSError, CatalogError):
                state = "rollback_failed"
        with cat._db(write=True) as db:
            _finish(db, op, state, _reason(exc))
    return status(cat, op)


def reconcile(cat, job, op):
    """After a lost acknowledgement, check only the exact published slot. Never publish from stage."""
    with cat._db() as db:
        row = _job(db, op)
        data = json.loads(row["plan"])
        require(data["request"] == fingerprint(asdict(job)) and fingerprint(data) == row["digest"],
                "plan_changed")
        if row["state"] != "pending":
            return status(cat, op)
        _source(db, cat, job)
    root = Path(job.root)
    require(_root(root) == data["destination"], "target_changed")
    slot = root / op
    if not directory(slot) or {p.name for p in slot.iterdir()} != {"verified"}:
        return status(cat, op)
    _verify(job, slot / "verified", data)
    with cat._db(write=True) as db:
        _source(db, cat, job)
        require(_root(root) == data["destination"], "target_changed")
        if _job(db, op)["state"] == "pending":
            _finish(db, op, "verified", "reconciled")
    return status(cat, op)


def main():
    parser = argparse.ArgumentParser(prog="warpbeam-maintenance")
    parser.add_argument("--catalog", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("plan", "approve", "apply", "status", "reconcile", "stop", "resume"):
        command = commands.add_parser(action)
        if action in ("plan", "approve", "apply", "reconcile"):
            command.add_argument("--job", type=Path, required=True)
        if action == "approve":
            command.add_argument("--digest", required=True)
        if action in ("apply", "status", "reconcile"):
            command.add_argument("--operation", required=True)
    args = parser.parse_args()
    cat = Catalog(args.catalog)
    try:
        if args.action in ("stop", "resume"):
            result = switch(cat, args.action == "stop")
        elif args.action == "status":
            result = status(cat, args.operation)
        else:
            with args.job.open("rb") as src:
                raw = src.read(8193)
            require(len(raw) <= 8192, "invalid_job")
            job = Job(**json.loads(raw, object_pairs_hook=unique_keys))
            if args.action == "plan":
                result = plan(cat, job)
            elif args.action == "approve":
                result = approve(cat, job, args.digest)
            else:
                result = (apply if args.action == "apply" else reconcile)(cat, job, args.operation)
    except (ValueError, OSError, TypeError, KeyError, OverflowError, RecursionError, sqlite3.Error) as exc:
        print(json.dumps(dict(error=str(exc) if isinstance(exc, CatalogError) else "unavailable")))
        return 2
    print(json.dumps(result))
    return 5 if result.get("state") in ("pending", "rollback_failed", "rolled_back", "blocked") else 0


if __name__ == "__main__":
    sys.exit(main())
