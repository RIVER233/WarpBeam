"""Owner-only review queue. Separate from published, agent-visible data."""
from contextlib import closing, contextmanager
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

from .contracts import SourceError, identity
from . import intake
from .store import SourceStore


@contextmanager
def queue(home):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "intake.sqlite"
    if path.is_symlink():
        raise SourceError("invalid_queue")
    if not path.exists():
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS candidates(
            id TEXT PRIMARY KEY, batch TEXT, path TEXT, metadata TEXT, body BLOB,
            report TEXT, state TEXT, plan TEXT, parent TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS history(
            item TEXT, action TEXT, at INTEGER, reason TEXT)""")
        yield db


def _event(db, key, state, reason=""):
    if not isinstance(reason, str) or len(reason) > 500:
        raise SourceError("invalid_reason")
    db.execute("UPDATE candidates SET state=? WHERE id=?", (state, key))
    db.execute("INSERT INTO history VALUES(?,?,?,?)", (key, state, int(time.time()), reason))


def _item(db, key):
    row = db.execute("SELECT * FROM candidates WHERE id=?", (identity(key),)).fetchone()
    if row is None:
        raise SourceError("missing")
    return row


def fingerprint(key, report):
    return intake.sha(intake.canonical([key, report]).encode())


def _insert(db, batch, candidate, parent=None):
    key = secrets.token_hex(16)
    report = candidate.report
    plan = fingerprint(key, report)
    db.execute("INSERT INTO candidates VALUES(?,?,?,?,?,?,?,?,?)",
               (key, batch, str(candidate.path), intake.canonical(candidate.metadata),
                candidate.payload, intake.canonical(report), "pending", plan, parent))
    _event(db, key, "pending")
    return dict(id=key, plan=plan, report=report)


def stage(home, *args, **kwargs):
    items = intake.prepare(home, *args, **kwargs)
    batch = secrets.token_hex(16)
    with queue(home) as db:
        staged = [_insert(db, batch, c) for c in items]
    return dict(schema="stage/1", batch=batch, items=staged)


def listing(home, batch=None):
    with queue(home) as db:
        rows = db.execute("""SELECT id,batch,state,plan,parent,report FROM candidates
                             WHERE ? IS NULL OR batch=? ORDER BY rowid""", (batch, batch))
        return [dict(dict(r), report=json.loads(r["report"])) for r in rows]


def inspect(home, key):
    with queue(home) as db:
        row = _item(db, key)
        history = [dict(r) for r in db.execute(
            "SELECT action,at,reason FROM history WHERE item=? ORDER BY rowid", (key,))]
        result = dict(id=key, batch=row["batch"], state=row["state"], plan=row["plan"],
                      report=json.loads(row["report"]), parent=row["parent"], history=history)
        if row["body"] is not None:
            result["metadata"] = json.loads(row["metadata"])
            if result["report"].get("projection"):
                passages = intake.extract(result["report"]["media_type"], row["body"])
                result["sample"] = passages[0].text[:500]
        return result


def _editable(home, db, key):
    row = _item(db, key)
    if row["state"] == "approved":
        # A process can exit after publishing but before the queue records the ACK.
        with SourceStore(home, readonly=True).connect() as src:
            if (src.execute("SELECT 1 FROM sqlite_master WHERE name='import_receipts'").fetchone()
                    and src.execute("SELECT 1 FROM import_receipts WHERE id=?", (key,)).fetchone()):
                raise SourceError("already_published")
    return row


def decide(home, key, action, plan, reason=""):
    with queue(home) as db:
        row = _editable(home, db, key)
        if (row["plan"] != plan or row["state"] in ("discarded", "published")
                or (row["state"] == "superseded" and action != "discard")):
            raise SourceError("conflict")
        report = json.loads(row["report"])
        if action == "approve":
            if row["state"] != "pending" or report["status"] != "ready":
                raise SourceError("not_ready")
            state = "approved"
        elif action == "defer":
            state = "deferred"
        elif action == "discard":
            state = "discarded"
            db.execute("UPDATE candidates SET path=NULL,metadata=NULL,body=NULL WHERE id=?", (key,))
        else:
            raise SourceError("invalid_action")
        _event(db, key, state, reason)
    return dict(id=key, state=state)


def revise(home, key, plan, *, file=None, title=None, doi=None, split=None, reason):
    """Replace one pending mapping. Re-evaluate the original file on every retry."""
    if not reason.strip():
        raise SourceError("reason_required")
    with queue(home) as db:
        row = _editable(home, db, key)
        old = json.loads(row["report"])
        if (row["plan"] != plan or row["state"] not in ("pending", "approved", "deferred")
                or old["operation"] == "withdraw"):
            raise SourceError("conflict")
        if not file and not row["path"]:
            raise SourceError("reattach_required")
        path = (file or Path(row["path"])).absolute()
        meta = json.loads(row["metadata"])
        # A metadata-only edit or reattachment must keep the reviewed subdirectory.
        if file and not intake.matches_file(path, meta["file"]):
            meta["file"] = intake.disk_name(path)
        for field, value in (("title", title), ("doi", doi)):
            if value is not None:
                meta[field] = value
        if split is not None:
            if identity(split) == meta["record_key"]:
                raise SourceError("conflict")
            meta["record_key"] = split
        with SourceStore(home, readonly=True).connect() as sources:
            sources.execute("BEGIN")
            updated = intake.candidate(sources, old["domain"], old["kind"], path, meta,
                                       intake.read_file(path), inbox=split is None and old.get("inbox", False))
        if split and updated.report["base"]:
            raise SourceError("conflict")
        _event(db, key, "superseded", reason)
        return _insert(db, row["batch"], updated, key)
