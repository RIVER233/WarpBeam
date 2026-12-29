"""Owner-only notebook withdrawal stream for an independently pinned recovery set."""
import json
import re

from warpbeam import memory, report
from warpbeam.store import SourceStore

from .catalog import require
from .recovery import verify


def _scope(db, domain, pin):
    require(db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_records'").fetchone(),
            "notebook_missing")
    for scope, in db.execute("SELECT DISTINCT scope FROM memory_records"):
        if memory._pin(scope) == pin and json.loads(scope)[1] == domain:
            return scope
    require(False, "notebook_missing")


def _events(db, scope):
    events = []
    pin = memory._pin(scope)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_withdrawals'").fetchone():
        rows = db.execute("""SELECT seq,id,revision,digest FROM memory_withdrawals
                             WHERE scope=? ORDER BY seq""", (scope,))
        for seq, uid, revision, digest in rows:
            head = memory._head(db, scope, uid)
            require(seq == len(events) + 1 and head and head[:2] == (revision, digest)
                    and head[2] is not None, "notebook_history_conflict")
            events.append(dict(seq=seq, action="withdraw_memory", scope=pin, id=uid,
                               revision=revision, sha256=digest))
    # Legacy tombstones have no trustworthy order. Do not invent events for them.
    closed, = db.execute("""SELECT count(*) FROM memory_records
                            WHERE scope=? AND withdrawn_by IS NOT NULL""", (scope,)).fetchone()
    require(closed == len(events), "notebook_history_incomplete")
    return events


def export_notebook(catalog, binding, target, bundle, pin, scope_pin):
    """Read the current source, never the backup. The owner must independently publish this."""
    meta, _ = verify(bundle, pin)
    require(hasattr(memory, "quarantine"), "notebook_upgrade_required")
    info = catalog.check(binding, target, "backup_all")
    require(info["kind"] == "warpbeam" and binding == meta["binding"]
            and (info["epoch"], info["scope"]) == (meta["epoch"], meta["domain"]), "wrong_decisions")
    with SourceStore(target.path, readonly=True).connect() as db:
        db.execute("BEGIN")
        scope = _scope(db, info["scope"], scope_pin)
        events = _events(db, scope)
    catalog.check(binding, target, "backup_all")
    return dict(pin=pin, binding=binding, epoch=info["epoch"], domain=info["scope"],
                scope=scope_pin, through=len(events), events=events)


def validate(journal):
    section = journal.get("notebook")
    require(isinstance(section, dict) and set(section) == {
        "pin", "binding", "epoch", "domain", "scope", "through", "events"
    } and type(section["epoch"]) is int and all(section[k] == journal[k]
        for k in ("pin", "binding", "epoch", "domain")), "wrong_notebook")
    events = section["events"]
    require(isinstance(section["scope"], str) and re.fullmatch("[0-9a-f]{64}", section["scope"])
            and isinstance(events, list) and type(section["through"]) is int
            and section["through"] == len(events), "notebook_gap")
    seen = set()
    for seq, event in enumerate(events, 1):
        require(isinstance(event, dict) and set(event) == {"seq", "action", "scope", "id", "revision", "sha256"}
                and type(event["seq"]) is int and event["seq"] == seq, "notebook_gap")
        require(event["scope"] == section["scope"], "wrong_notebook")
        require(event["action"] == "withdraw_memory" and isinstance(event["id"], str)
                and re.fullmatch(report.ID, event["id"]) and event["id"] not in seen
                and type(event["revision"]) is int and event["revision"] > 0
                and isinstance(event["sha256"], str) and re.fullmatch("[0-9a-f]{64}", event["sha256"]),
                "invalid_notebook_event")
        seen.add(event["id"])
    return section


def replay(home, journal, current):
    """Only for a managed quarantine. Apply a matching suffix atomically."""
    section = validate(journal)
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        require(db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_quarantine'").fetchone(),
                "quarantine_required")
        scope = _scope(db, journal["domain"], section["scope"])
        events = section["events"]
        prefix = _events(db, scope)
        require(prefix == events[:len(prefix)], "notebook_history_conflict")
        for event in events[len(prefix):]:
            head = memory._head(db, scope, event["id"])
            require(head and head[:2] == (event["revision"], event["sha256"]), "notebook_revision_conflict")
            memory._withdraw(db, scope, event, "managed-replay")
        require(_events(db, scope) == events, "notebook_history_conflict")
        current()
        db.execute("INSERT OR IGNORE INTO memory_quarantine(scope) VALUES(?)", (scope,))
    return len(events)
