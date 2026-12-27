"""Bounded owner observations, never a database version or a deletion signal."""
from contextlib import closing
import hashlib
import os
import sqlite3
from pathlib import Path

from .catalog import CatalogError, fingerprint, now


def _stamp(st):
    # Windows stat(path) and fstat(fd) can disagree about ctime after a rewrite.
    change = st.st_ctime_ns if os.name != "nt" else getattr(st, "st_birthtime_ns", None)
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, change


def _sidecars(path, code="sidecars"):
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            Path(str(path) + suffix).lstat()
        except FileNotFoundError:
            continue
        raise CatalogError(code)


def _static(path, *, sidecars="sidecars", invalid="invalid_database"):
    _sidecars(path, sidecars)
    with path.open("rb") as file:
        if file.read(16) != b"SQLite format 3\x00":
            raise CatalogError(invalid)


def _structure(path):
    # Only owner-declared, static snapshots. Never open a live database as immutable.
    _static(path)
    if sqlite3.sqlite_version_info < (3, 37):
        raise CatalogError("unsupported")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        steps = iter(range(1000))
        db.set_progress_handler(lambda: next(steps, None) is None, 1000)
        tables = db.execute("PRAGMA main.table_list").fetchall()
        if not tables or len(tables) > 512:
            raise CatalogError("schema_budget")
        schema = []
        for _, name, kind, count, wr, strict, *_ in sorted(tables):
            if kind != "table" or name.startswith("sqlite_"):
                continue
            cols = db.execute("""SELECT cid,name,type,"notnull",pk,hidden
                                 FROM pragma_table_xinfo(?) ORDER BY cid""", (name,)).fetchall()
            indexes = []
            for idx, unique, origin, partial in db.execute(
                    'SELECT name,"unique",origin,partial FROM pragma_index_list(?) ORDER BY name', (name,)):
                keys = db.execute("SELECT * FROM pragma_index_xinfo(?) ORDER BY seqno", (idx,)).fetchall()
                indexes.append((idx, unique, origin, partial, keys))
            schema.append((name, count, wr, strict, cols, indexes))
    _sidecars(path)
    return fingerprint(["ordinary-tables/1", schema])


def _file(path, before):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        if _stamp(os.fstat(source.fileno())) != before:
            raise CatalogError("unstable")
        remaining = before[2]
        while remaining:
            block = source.read(min(65536, remaining))
            if not block:
                raise CatalogError("unstable")
            digest.update(block)
            remaining -= len(block)
        if source.read(1) or _stamp(os.fstat(source.fileno())) != before:
            raise CatalogError("unstable")
    return digest.hexdigest()


def previous_complete(db, key, before=2**63-1):
    return db.execute("""SELECT fingerprint FROM observation
                         WHERE binding=? AND coverage='complete' AND seq<?
                         ORDER BY seq DESC LIMIT 1""", (key, before)).fetchone()


def observe(catalog, key, target, *, budget=32 * 1024**2):
    """One explicit file per binding. Compare only completed scans within this scope."""
    if type(budget) is not int or budget < 1:
        raise CatalogError("invalid_budget")
    info = catalog.describe(key)
    if info["state"] != "active" or "observe" not in info["capabilities"]:
        raise CatalogError("unavailable")
    coverage, reason, size, value = "unknown", None, None, None
    try:
        catalog.check(key, target, "observe")
        path = target.file(info["kind"])
        before = _stamp(path.stat())
        if before[2] > budget:
            raise CatalogError("size_budget")
        if info["kind"] == "sqlite":
            if info["role"] != "backup":
                raise CatalogError("snapshot_required")
            value = _structure(path)
        else:
            value = _file(path, before)
        if _stamp(path.stat()) != before:
            raise CatalogError("unstable")
        size, coverage = before[2], "complete"
    except CatalogError as exc:
        reason = str(exc)
    except (OSError, sqlite3.Error):
        reason = "unavailable"
    with catalog._db(write=True) as db:
        if catalog._row(db, key)["state"] != "active":
            raise CatalogError("unavailable")
        if coverage == "complete":
            catalog._checked(db, key, target, "observe")
        else:
            value = None
        prior = previous_complete(db, key)
        db.execute("""INSERT INTO observation(binding,seen,coverage,reason,size,fingerprint)
                      VALUES(?,?,?,?,?,?)""", (key, now(), coverage, reason, size, value))
    return dict(coverage=coverage, reason=reason, size=size, fingerprint=value,
                changed=(value != prior[0]) if prior and value is not None else None)
