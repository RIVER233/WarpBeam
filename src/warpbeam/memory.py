"""Opt-in local storage for sealed knowledge records. No inference or graph writes."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing

from . import access, assets, report
from .contracts import SourceError
from .store import SourceStore

SEARCH, READ, SAVE, WITHDRAW = "search_memory", "read_memory", "save_memory", "withdraw_memory"


def _tool(name, description, schema, *, write=False):
    return dict(name=name, description=description, inputSchema=schema,
                annotations=dict(readOnlyHint=not write, destructiveHint=name == WITHDRAW, openWorldHint=False))


_ID = assets._ID
TOOLS = (
    _tool(SEARCH, "Scan this notebook's latest claims, conditions and IDs by literal substring. "
          "Returns up to 20 revision pointers without checking sources. Use read_memory before reuse.",
          assets._record({"query": dict(type="string", maxLength=256), "after": _ID}, "after")),
    _tool(READ, "Read a saved interpretation and audit its sources locally. May stream originals up to "
          "object_mib. Defaults to latest. audit.status=current checks citations only. "
          "needs_review withholds claim text. Inspect audit.review and current_items.",
          assets._record({"id": _ID, "revision": assets._NUMBER}, "revision")),
    _tool(SAVE, "Check and persist a pack_asset result in the library SQLite notebook. May stream originals "
          "up to object_mib. duplicate skips the source audit. Call read_memory before reuse. "
          "To revise, pack with the latest link as parent. No approval or graph write.",
          assets._record({"asset": assets.SEALED_SCHEMA}), write=True),
    _tool(WITHDRAW, "Hide every revision of this ID from notebook readers. Supply the current link. "
          "Retains history and backups. Cannot reuse the ID.", assets._record(assets._LINK), write=True),
)
NAMES = tuple(t["name"] for t in TOOLS)


def options(command):
    command.add_argument("--memory", metavar="NAME", help="read one scoped evidence notebook")
    command.add_argument("--memory-write", action="store_true", help="also save, revise and withdraw records")


def quarantine(db):
    """Mark a verified managed copy as pending. Do not carry admission across restores."""
    db.execute("CREATE TABLE IF NOT EXISTS memory_quarantine(scope TEXT PRIMARY KEY)")
    db.execute("DELETE FROM memory_quarantine")


def enable(db, key, name, write):
    # Managed restores start in quarantine. A drill can admit a single exact
    # read scope. Native Vault snapshots keep their point-in-time semantics.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_quarantine'").fetchone():
        domain, digest = db.execute("SELECT domain,digest FROM grants WHERE id=?", (key,)).fetchone()
        scope = _partition(name, domain, digest.startswith("files:"), access.scope(db, key, digest))
        if write or not db.execute("SELECT 1 FROM memory_quarantine WHERE scope=?", (scope,)).fetchone():
            raise SourceError("denied")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_access(
        grant_id TEXT PRIMARY KEY, notebook TEXT NOT NULL, writable INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_records(
        scope TEXT, id TEXT, revision INTEGER, digest TEXT NOT NULL, record BLOB NOT NULL,
        writer TEXT NOT NULL, withdrawn_by TEXT, PRIMARY KEY(scope,id,revision)) WITHOUT ROWID""")
    db.execute("INSERT INTO memory_access VALUES(?,?,?)", (key, name, write))


def policy(db, key):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_access'").fetchone():
        return db.execute("SELECT notebook,writable FROM memory_access WHERE grant_id=?", (key,)).fetchone()


def catalog(home, token):
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token, allow_files=True)
        rights = policy(db, grant["id"])
    if not rights:
        return ()
    return TOOLS if rights[1] else TOOLS[:2]


def _scope(db, grant, action):
    rights = policy(db, grant["id"])
    if not rights or grant["role"] != "reader" or (action in (SAVE, WITHDRAW) and not rights[1]):
        raise SourceError("denied")
    # Exact allowlists partition even IDs and conflict responses across grants.
    return _partition(rights[0], grant["domain"], bool(grant.get("in_place")), grant["documents"])


def _partition(name, domain, in_place, documents):
    return json.dumps([name, domain, in_place, documents])


def _pin(scope):
    return hashlib.sha256(("notebook/1:" + scope).encode()).hexdigest()


def scope_pin(home, token):
    """Identify this reader's notebook partition without exporting its allowlist or grant."""
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token, allow_files=True)
        scope = _scope(db, grant, READ)
        return _pin(scope)


def _valid_id(value):
    return isinstance(value, str) and re.fullmatch(report.ID, value)


def _search(db, scope, args):
    query, after = args.get("query"), args.get("after", "")
    if (args.keys() - {"query", "after"} or not isinstance(query, str) or len(query) > 256
            or ("after" in args and not _valid_id(after))):
        raise SourceError("invalid_arguments")
    query = query.casefold()
    rows = db.execute("""SELECT id,revision,digest,record FROM memory_records m
        WHERE scope=? AND id>? AND withdrawn_by IS NULL AND revision=(
            SELECT max(revision) FROM memory_records WHERE scope=m.scope AND id=m.id)
        ORDER BY id""", (scope, after))
    hits = []
    for uid, revision, digest, raw in rows:
        record, _ = _load(raw, uid, revision, digest)
        if query in uid.casefold() or any(query in claim.get(k, "").casefold()
                for claim in record["claims"] for k in ("id", "text", "condition", "unit")):
            if len(hits) == 20:
                return dict(items=hits, after=hits[-1]["id"])
            hits.append(dict(id=uid, revision=revision, sha256=digest))
    return dict(items=hits, after=None)


def _load(raw, uid, revision, digest):
    record, dependencies = assets._decode(raw)
    if (record["id"], record["revision"], record["sha256"]) != (uid, revision, digest):
        raise SourceError("asset_mismatch")
    return record, dependencies


def verify_history(db):
    previous = None
    for scope, uid, revision, digest, raw, closed in db.execute(
            "SELECT scope,id,revision,digest,record,withdrawn_by FROM memory_records ORDER BY scope,id,revision"):
        record, _ = _load(raw, uid, revision, digest)
        if previous and previous[:2] == (scope, uid):
            if previous[4] or revision != previous[2] + 1 or record["previous"] != previous[3]:
                raise SourceError("parent_mismatch")
        elif revision != 1:
            raise SourceError("parent_mismatch")
        previous = scope, uid, revision, digest, closed


def _head(db, scope, uid):
    return db.execute("""SELECT revision,digest,withdrawn_by FROM memory_records
        WHERE scope=? AND id=? ORDER BY revision DESC LIMIT 1""", (scope, uid)).fetchone()


def _withdraw(db, scope, link, actor):
    """Append one fact in the same writer transaction as the tombstone."""
    uid, revision, digest = (link[k] for k in ("id", "revision", "sha256"))
    head = _head(db, scope, uid)
    if not head or head[:2] != (revision, digest):
        raise SourceError("conflict")
    if head[2] is not None:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS memory_withdrawals(
        scope TEXT NOT NULL, seq INTEGER NOT NULL, id TEXT NOT NULL,
        revision INTEGER NOT NULL, digest TEXT NOT NULL,
        PRIMARY KEY(scope,seq), UNIQUE(scope,id)) WITHOUT ROWID""")
    db.execute("UPDATE memory_records SET withdrawn_by=? WHERE scope=? AND id=? AND revision=?",
               (actor, scope, uid, revision))
    db.execute("""INSERT INTO memory_withdrawals
        SELECT ?, coalesce(max(seq),0)+1, ?, ?, ? FROM memory_withdrawals WHERE scope=?""",
               (scope, uid, revision, digest, scope))


def _save(db, grant, scope, asset):
    raw = assets._bytes(asset)
    record, dependencies = assets._decode(raw)
    uid = record["id"]
    link = {k: record[k] for k in assets._LINK}
    head = _head(db, scope, uid)
    if head and head[2] is not None:
        raise SourceError("conflict")
    if head and head[:2] == (record["revision"], record["sha256"]):
        return dict(status="duplicate", link=link)
    if (record["revision"] - 1, record["previous"]) != (head[:2] if head else (0, None)):
        raise SourceError("conflict")
    audit = assets._audit_validated(db, grant, record, dependencies)
    if audit["issues"]:
        return dict(status="needs_review", audit=audit)
    db.execute("INSERT INTO memory_records VALUES(?,?,?,?,?,?,NULL)",
               (scope, uid, record["revision"], record["sha256"], raw, grant["id"]))
    return dict(status="saved", link=link)


def _read(db, grant, scope, uid, head, revision):
    if not head or head[2] is not None:
        raise SourceError("missing")
    version = revision or head[0]
    row = db.execute("SELECT digest,record FROM memory_records WHERE scope=? AND id=? AND revision=?",
                     (scope, uid, version)).fetchone()
    if not row:
        raise SourceError("missing")
    record, dependencies = _load(row[1], uid, version, row[0])
    audit = assets._audit_validated(db, grant, record, dependencies)
    result = dict(link=dict(id=uid, revision=version, sha256=row[0]), latest=version == head[0], audit=audit)
    if audit["issues"]:
        result["current_items"] = [dict(index=i, item=record["items"][i]) for i in audit["current"]]
    else:
        result["asset"] = record
    return result


def run(home, token, action, args, *, session=None):
    if action not in NAMES or not isinstance(args, dict):
        raise SourceError("invalid_arguments")
    write = action in (SAVE, WITHDRAW)
    path = (home / "sources.sqlite").resolve().as_uri()
    connection = (session._read_connection() if not write and session is not None else
                  closing(sqlite3.connect(path + ("?mode=rw" if write else "?mode=ro"), uri=True)))
    with connection as db, db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        grant = access.authorize(db, token, allow_files=True)
        scope = _scope(db, grant, action)
        if action == SEARCH:
            return _search(db, scope, args)
        if action == SAVE:
            if args.keys() != {"asset"}:
                raise SourceError("invalid_arguments")
            return _save(db, grant, scope, args["asset"])
        uid, revision = args.get("id"), args.get("revision")
        if not _valid_id(uid) or ("revision" in args and (
                type(revision) is not int or not 1 <= revision <= assets.MAX_INT)):
            raise SourceError("invalid_arguments")
        head = _head(db, scope, uid)
        if action == READ:
            if args.keys() - {"id", "revision"}:
                raise SourceError("invalid_arguments")
            return _read(db, grant, scope, uid, head, revision)
        if args.keys() != assets._LINK.keys() or not isinstance(args["sha256"], str):
            raise SourceError("invalid_arguments")
        _withdraw(db, scope, args, grant["id"])
        return dict(status="withdrawn", link=args)
