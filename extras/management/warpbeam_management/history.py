"""Optional owner-only pull of an already enabled managed publication log."""
import re

from warpbeam import source_history
from warpbeam.contracts import SourceError, identity

from .catalog import Catalog, CatalogError, fingerprint


def _cursor(db, key):
    row = db.execute("SELECT stream,applied,observed FROM feed WHERE binding=?", (key,)).fetchone()
    return tuple(row) if row else (None, 0, 0)


def _receipt(db, key, scope, entry):
    data = entry["receipt"]
    op, number, digest = data["operation"], data["revision"], data["sha256"]
    if (data["schema"] != "receipt/1" or data["domain"] != scope
            or op not in {"create", "restore", "update", "duplicate", "withdraw"}
            or type(number) is not int or not 0 < number < 2**63
            or not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)):
        raise CatalogError("invalid_receipt")
    doc, event = identity(data["doc_id"]), identity(data["id"])
    last = db.execute("""SELECT v.number,v.digest,v.operation FROM receipt r
                         JOIN revision v ON v.id=r.revision WHERE r.binding=? AND v.doc=?
                         ORDER BY r.position DESC LIMIT 1""", (key, doc)).fetchone()
    if last and (number != last["number"] + int(op != "duplicate")
                 or (op in {"withdraw", "duplicate"} and digest != last["digest"])
                 or op == "create" or (op == "restore") != (last["operation"] == "withdraw")):
        raise CatalogError("history_gap")
    if db.execute("SELECT 1 FROM receipt WHERE binding=? AND event=?", (key, event)).fetchone():
        raise CatalogError("history_fork")
    rev = Catalog._revision(db, key, scope, doc, number, digest,
                            "withdraw" if op == "withdraw" else "upsert")
    db.execute("INSERT INTO receipt VALUES(?,?,?,?,?)",
               (key, entry["position"], event, fingerprint(data), rev))
    if op != "duplicate":
        db.execute("""INSERT OR IGNORE INTO outbox(output,change)
                      SELECT e.output,? FROM use_edge e JOIN revision v ON v.id=e.input
                      WHERE v.binding=? AND v.domain=? AND v.doc=? AND v.number<?""",
                   (rev, key, scope, doc, number))


def sync_page(catalog, key, target):
    """Keep an overlap to detect a changed tail. No implicit history enable or export."""
    scope = catalog.check(key, target, "history")["scope"]
    with catalog._db() as db:
        prior = _cursor(db, key)
    stream, applied, observed = prior
    try:
        page = source_history.log(target.path, scope, after=max(0, applied - 1))
    except SourceError as exc:
        if str(exc) == "invalid_position":
            raise CatalogError("history_fork") from None
        raise
    end, entries = page["position"], list(page["entries"])
    if (page["domain"] != scope or stream is not None and page["stream"] != stream
            or end < observed or end < applied):
        raise CatalogError("history_fork")
    with catalog._db(write=True) as db:
        catalog._checked(db, key, target, "history")
        if prior != _cursor(db, key):
            raise CatalogError("cursor_changed")
        if applied:
            last = db.execute("SELECT fingerprint FROM receipt WHERE binding=? AND position=?",
                              (key, applied)).fetchone()
            if (not entries or not last or entries[0]["position"] != applied
                    or fingerprint(entries[0]["receipt"]) != last[0]):
                raise CatalogError("history_fork")
            entries.pop(0)
        if not entries and applied != end:
            raise CatalogError("history_gap")
        db.execute("INSERT OR IGNORE INTO feed VALUES(?,?,0,0)", (key, page["stream"]))
        for entry in entries:
            if type(entry["position"]) is not int or entry["position"] != applied + 1 or applied >= end:
                raise CatalogError("history_gap")
            _receipt(db, key, scope, entry)
            applied += 1
        db.execute("UPDATE feed SET applied=?,observed=? WHERE binding=?", (applied, end, key))
    return dict(applied=applied, observed=end, processed=len(entries), coverage="enabled_stream_only")


def pending(catalog, key):
    """Only the trusted owner may enumerate candidate runs. Re-audit before use."""
    with catalog._db() as db:
        rows = db.execute("""SELECT o.run,q.change FROM output o JOIN outbox q ON q.output=o.id
                             JOIN binding b ON b.id=o.binding WHERE b.id=? AND b.state='active'
                             AND q.acknowledged IS NULL ORDER BY o.run,q.change""", (key,))
        return [dict(r) for r in rows]


def acknowledge(catalog, key, run, change):
    """Acknowledge one local notification only. Never mark a claim valid."""
    with catalog._db(write=True) as db:
        updated = db.execute("""UPDATE outbox SET acknowledged=coalesce(acknowledged, CURRENT_TIMESTAMP)
                                WHERE change=? AND output IN
                                (SELECT o.id FROM output o JOIN binding b ON b.id=o.binding
                                 WHERE b.id=? AND b.state='active' AND o.run=?)""",
                             (change, key, run))
        if updated.rowcount != 1:
            raise CatalogError("unavailable")
    return {"status": "acknowledged"}
