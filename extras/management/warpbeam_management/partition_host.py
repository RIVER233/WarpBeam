"""Owner-side, single-task trial accounting. Separate from the source and management catalog."""
from contextlib import closing, contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path
from queue import Queue
import sqlite3
from threading import Thread
import time

from .catalog import CatalogError, fingerprint, require
from .partition import _authority, _compare, _remaining, _uint, _validate, ticket

_APP = 0x57425054
_SCHEMA = f"""
    BEGIN IMMEDIATE;
    PRAGMA application_id={_APP};
    PRAGMA user_version=1;
    CREATE TABLE budget(calls INTEGER, bytes INTEGER, ms INTEGER);
    CREATE TABLE attempt(
        request TEXT PRIMARY KEY, decision TEXT UNIQUE NOT NULL, state TEXT DEFAULT 'ready',
        reserved_bytes INTEGER, reserved_ms INTEGER, bytes_read INTEGER, elapsed_ms INTEGER,
        stamp TEXT, receipt TEXT);
"""


def _bounded(current, deadline):
    """The authority callback must be a thread-safe lookup with no side effects or source I/O."""
    def lookup(*args):
        result = Queue(maxsize=1)

        def query():
            try:
                result.put(current(*args))
            except Exception:
                result.put(None)

        Thread(target=query, daemon=True).start()
        return result.get(timeout=_remaining(deadline))
    return lookup


class TrialLedger:
    """One independently retained, owner-provisioned ledger per approved trial, across retries."""
    def __init__(self, path):
        self.path = Path(path).absolute()

    @classmethod
    def create(cls, path, approvals, *, max_calls, max_bytes, max_ms):
        """Provision once outside the read path. Never create or replenish a ledger on a retry."""
        for value in (max_calls, max_bytes, max_ms):
            _uint(value, 1)
        pins, runs, decisions = [], set(), set()
        for request, permit in approvals:
            key = ticket(request)
            _validate(request, permit)
            require(request.purpose == "isolated-comparison" and request.run not in runs
                    and permit.revision not in decisions, "invalid_approval")
            projection = (request.owner, request.source, request.expected)
            if pins:
                require(projection == first, "invalid_approval")
            else:
                first = projection
            runs.add(request.run)
            decisions.add(permit.revision)
            pins.append((key, fingerprint(asdict(permit))))
        require(pins, "invalid_approval")
        ledger = cls(path)
        os.close(os.open(ledger.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(ledger.path)) as db, db:
            db.executescript(_SCHEMA)
            db.execute("INSERT INTO budget VALUES(?,?,?)", (max_calls, max_bytes, max_ms))
            db.executemany("INSERT INTO attempt(request,decision) VALUES(?,?)", pins)
        return ledger

    @contextmanager
    def _db(self, *, write=False, timeout=2):
        try:
            require(self.path.is_file() and not self.path.is_symlink(), "invalid_ledger")
            with self.path.open("rb") as f:
                head = f.read(72)
            require(head[:16] == b"SQLite format 3\x00" and int.from_bytes(head[68:72], "big") == _APP,
                    "invalid_ledger")
            uri = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
            with closing(sqlite3.connect(uri, uri=True, timeout=timeout)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                require(db.execute("PRAGMA application_id").fetchone()[0] == _APP
                        and db.execute("PRAGMA user_version").fetchone()[0] == 1, "invalid_ledger")
                yield db
        except (OSError, sqlite3.Error):
            raise CatalogError("ledger_unavailable") from None

    def usage(self):
        """A reserved row with unknown actuals remains fully charged after any interruption."""
        with self._db() as db:
            rows = db.execute("""SELECT request,state,reserved_bytes,reserved_ms,bytes_read,elapsed_ms
                                 FROM attempt WHERE state!='ready' ORDER BY rowid""")
            return dict(remaining=dict(db.execute("SELECT * FROM budget").fetchone()),
                        attempts=[dict(row) for row in rows])

    def _reserve(self, request, permit, deadline):
        # Reserve the full approved file length and timeout before any data handle is opened.
        key, size, ms = ticket(request), request.source.size, request.timeout_ms
        with self._db(write=True, timeout=min(2, _remaining(deadline))) as db:
            row = db.execute("SELECT decision,state FROM attempt WHERE request=?", (key,)).fetchone()
            require(row and row["decision"] == fingerprint(asdict(permit)), "unavailable")
            require(row["state"] == "ready", "attempt_spent")
            changed = db.execute("""UPDATE budget SET calls=calls-1,bytes=bytes-?,ms=ms-?
                                     WHERE calls>0 AND bytes>=? AND ms>=?""", (size, ms, size, ms))
            require(changed.rowcount == 1, "trial_budget")
            db.execute("UPDATE attempt SET state='reserved',reserved_bytes=?,reserved_ms=? WHERE request=?",
                       (size, ms, key))
            _remaining(deadline)

    def compare(self, catalog, target, request, current):
        """Returns only a rechecked receipt. Failed attempts, including interrupted ones, stay spent."""
        started = time.monotonic()
        key = ticket(request)
        deadline = started + request.timeout_ms / 1000
        lookup = _bounded(current, deadline)
        permit = _authority(catalog, target, request, lookup, deadline)
        self._reserve(request, permit, deadline)
        count, stamp, receipt = 0, None, None

        def measure(size, before):
            nonlocal count, stamp
            count, stamp = size, fingerprint(before)

        try:
            receipt = _compare(catalog, target, request, lookup, started, deadline,
                               previous=permit, meter=measure)
        finally:
            # A failed commit leaves the existing reservation intact.
            with self._db(write=True) as db:
                state = "checked" if receipt else "failed"
                digest = fingerprint(receipt) if receipt else None
                changed = db.execute("""UPDATE attempt SET state=?,bytes_read=?,elapsed_ms=?,stamp=?,receipt=?
                                        WHERE request=? AND state='reserved'""",
                                     (state, count, int(1000*(time.monotonic()-started)), stamp, digest, key))
                require(changed.rowcount == 1, "invalid_ledger")
        return self._verify(catalog, target, request, lookup, receipt, deadline)

    def verify(self, catalog, target, request, current, receipt):
        """Recheck before delayed local display. A receipt is never a new authorization."""
        ticket(request)
        deadline = time.monotonic() + request.timeout_ms / 1000
        return self._verify(catalog, target, request, _bounded(current, deadline), receipt, deadline)

    def _verify(self, catalog, target, request, current, receipt, deadline):
        key = ticket(request)
        copy = json.loads(json.dumps(receipt))
        with self._db(timeout=min(2, _remaining(deadline))) as db:
            row = db.execute("SELECT * FROM attempt WHERE request=? AND state='checked'", (key,)).fetchone()
            require(row and row["receipt"] == fingerprint(copy), "unavailable")
        require(row["stamp"], "unavailable")
        permit = _authority(catalog, target, request, current, deadline, stamp=row["stamp"])
        require(row["decision"] == fingerprint(asdict(permit)), "unavailable")
        return copy
