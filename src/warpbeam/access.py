"""Local owner grants and revision-bound agent changes."""
import hashlib
import json
import re
import secrets
import time
from contextlib import contextmanager

from .contracts import Event, SourceError, identity
from .ingestion import extract
from .store import SourceStore, apply_locked, file_domain, managed

DEFAULT_OBJECT_MIB = 256
WRITES = ("create", "update", "withdraw")
PUBLIC = "id,agent,domain,role,direct,expires,revoked"


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS grants (
        id TEXT PRIMARY KEY, agent TEXT, domain TEXT, role TEXT, direct TEXT,
        expires INTEGER, revoked INTEGER, digest TEXT UNIQUE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS changes (
        id TEXT PRIMARY KEY, grant_id TEXT, action TEXT, doc_id TEXT, base INTEGER,
        body TEXT, digest TEXT, state TEXT, created INTEGER, decided INTEGER)""")

    db.execute("""CREATE TABLE IF NOT EXISTS grant_documents (
        grant_id TEXT, doc_id TEXT, PRIMARY KEY(grant_id,doc_id))""")
    db.execute("""CREATE INDEX IF NOT EXISTS pending_changes
                  ON changes(grant_id,doc_id,base) WHERE state='pending'""")
    db.execute("""CREATE TABLE IF NOT EXISTS policy_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER, event TEXT,
        grant_id TEXT, change_id TEXT)""")
    for name, operation, event, grant_id, change_id in (
        ("issue", "INSERT ON grants", "'grant'", "NEW.id", "NULL"),
        ("revoke", "UPDATE OF revoked ON grants WHEN OLD.revoked != NEW.revoked",
         "'revoke'", "NEW.id", "NULL"),
        ("submit", "INSERT ON changes", "NEW.state", "NEW.grant_id", "NEW.id"),
        ("decide", "UPDATE OF state ON changes WHEN OLD.state != NEW.state",
         "NEW.state", "NEW.grant_id", "NEW.id"),
    ):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS policy_{name} AFTER {operation}
            BEGIN
                INSERT INTO policy_events(at,event,grant_id,change_id)
                VALUES(strftime('%s','now'),{event},{grant_id},{change_id});
                DELETE FROM policy_events WHERE seq <= last_insert_rowid() - 1000;
            END""")


def scope(db, key, digest):
    # Legacy servers compare bare SHA-256, so scoped credentials fail closed there.
    if not digest.startswith(("docs:", "files:")):
        return None
    allowed = [r[0] for r in db.execute(
        "SELECT doc_id FROM grant_documents WHERE grant_id=? ORDER BY doc_id", (key,))]
    if not allowed:
        raise SourceError("denied")
    return allowed


def restrict_reads(db, allowed):
    # One connection per request. Every retrieval path joins heads, including
    # the source of BM25 tokens. The temporary view shadows only main.heads.
    db.execute("CREATE TEMP TABLE permitted(doc_id TEXT PRIMARY KEY)")
    db.executemany("INSERT INTO permitted VALUES(?)", ((doc,) for doc in allowed))
    db.execute("""CREATE TEMP VIEW heads AS SELECT h.* FROM main.heads h
                  JOIN permitted p ON h.doc_id=p.doc_id""")


def check_document(allowed, doc):
    if allowed is not None and doc not in allowed:
        raise SourceError("denied")


def reconcile(db):
    now = int(time.time())
    db.execute("""UPDATE changes SET state='expired',body=NULL,decided=?
        WHERE state='pending' AND grant_id IN (SELECT id FROM grants WHERE expires<=?)""",
               (now, now))
    db.execute("""UPDATE changes SET state='conflict',body=NULL,decided=?
        WHERE state='pending' AND EXISTS (
            SELECT 1 FROM grants g JOIN heads h ON h.source_id=g.domain
            WHERE g.id=changes.grant_id AND h.doc_id=changes.doc_id
              AND h.revision>changes.base)""", (now,))


@contextmanager
def owner(home):
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        install(db)
        yield db


def sha(data):
    return hashlib.sha256(data).hexdigest()


def grant(home, agent, domain, role="reader", direct=(), ttl=3600, documents=None, *,
          suggest=False, in_place=False, object_mib=None, memory=None, memory_write=False):
    identity(agent)
    identity(domain)
    if ((suggest and role != "reader") or role not in ("reader", "manager") or not 1 <= ttl <= 86400
            or (direct and role != "manager") or set(direct) - {"create", "update"}):
        raise SourceError("invalid_grant")
    if documents is not None:
        if not isinstance(documents, (list, tuple)) or not 1 <= len(documents) <= 128:
            raise SourceError("invalid_grant")
        documents = sorted({identity(doc) for doc in documents})
    if type(in_place) is not bool or (in_place and (not documents or role != "reader" or suggest)):
        raise SourceError("invalid_grant")
    if object_mib is not None and (not in_place or type(object_mib) is not int or not 0 <= object_mib < 2**43):
        raise SourceError("invalid_grant")
    if (type(memory_write) is not bool or (memory_write and memory is None)
            or (memory is not None and role != "reader")):
        raise SourceError("invalid_grant")
    with owner(home) as db:
        result = issue_locked(db, agent, domain, role, direct, int(time.time()) + ttl, documents,
                              suggest, in_place=in_place, object_mib=object_mib)
        if memory is not None:
            from .memory import enable
            enable(db, result["id"], identity(memory), memory_write)
            result.update(memory=memory, memory_write=memory_write)
        return result


def issue_locked(db,agent,domain,role,direct,expires,documents,suggest,*,in_place=False,object_mib=None):
    token = secrets.token_urlsafe(32)
    key = secrets.token_hex(16)
    if in_place:
        if not file_domain(db, domain) or not all(db.execute(
                "SELECT 1 FROM local_files WHERE domain=? AND doc_id=?", (domain, d)).fetchone()
                for d in documents):
            raise SourceError("invalid_grant")
        if object_mib is not None:
            db.execute("CREATE TABLE IF NOT EXISTS object_budgets(grant_id TEXT PRIMARY KEY, mib INTEGER)")
            db.execute("INSERT INTO object_budgets VALUES(?,?)", (key, object_mib))
    db.execute("INSERT INTO grants VALUES(?,?,?,?,?,?,0,?)",
               (key, agent, domain, role, json.dumps(sorted(set(direct))), expires,
                ("files:" if in_place else "docs:" if documents else "") + sha(token.encode())))
    if suggest:
        from . import suggestions
        suggestions.enable(db, key)
    if documents:
        db.executemany("INSERT INTO grant_documents VALUES(?,?)",
                       ((key, doc) for doc in documents))
    extra = {"suggest": True} if suggest else {}
    if in_place:
        extra.update(in_place=True, object_mib=DEFAULT_OBJECT_MIB if object_mib is None else object_mib)
    return {**extra, "id": key, "agent": agent, "domain": domain, "role": role,
            "direct": sorted(set(direct)), "expires": expires, "documents": documents, "token": token}


def rows(cursor):
    names = [col[0] for col in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def _object_mib(db, key):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='object_budgets'").fetchone():
        row = db.execute("SELECT mib FROM object_budgets WHERE grant_id=?", (key,)).fetchone()
        if row:
            return row[0]
    return DEFAULT_OBJECT_MIB


def listings(home):
    with owner(home) as db:
        grants = rows(db.execute(f"SELECT {PUBLIC},digest FROM grants ORDER BY rowid DESC"))
        suggest = set()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='suggestion_access'").fetchone():
            suggest = {key for key, in db.execute("SELECT grant_id FROM suggestion_access")}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_access'").fetchone():
            notebooks = {k: (n, bool(w)) for k, n, w in db.execute("SELECT grant_id,notebook,writable FROM memory_access")}
            for item in grants:
                if item["id"] in notebooks:
                    item["memory"], item["memory_write"] = notebooks[item["id"]]
        for item in grants:
            if item["id"] in suggest:
                item["suggest"] = True
            if item["digest"].startswith("files:"):
                item.update(in_place=True, object_mib=_object_mib(db, item["id"]))
            item["documents"] = scope(db, item["id"], item.pop("digest"))
            item["direct"] = json.loads(item["direct"])
        return grants


def revoke(home, key):
    with owner(home) as db:
        if not db.execute("UPDATE grants SET revoked=1 WHERE id=?", (key,)).rowcount:
            raise SourceError("missing")
        db.execute("""UPDATE changes SET state='revoked',body=NULL,decided=?
                      WHERE grant_id=? AND state='pending'""", (int(time.time()), key))
    return {"id": key, "status": "revoked"}


def authorize(db, token, *, allow_files=False):
    if isinstance(token, str) and token.startswith("wb.") and len(token) == 46:
        from . import pairing
        return pairing.authorize(db, token)
    if (not isinstance(token, str) or not re.fullmatch("[A-Za-z0-9_-]{43}", token)
            or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='grants'").fetchone()):
        raise SourceError("unauthorized")
    digest = sha(token.encode())
    row = db.execute("""SELECT id,domain,role,direct,digest FROM grants
                        WHERE digest IN (?,?,?) AND revoked=0 AND expires>?""",
                     (digest, "docs:" + digest, "files:" + digest if allow_files else None, int(time.time()))).fetchone()
    if not row:
        raise SourceError("unauthorized")
    grant = {"documents": scope(db, row[0], row[4]), "id": row[0], "domain": row[1],
             "role": row[2], "direct": json.loads(row[3])}
    if row[4].startswith("files:"):
        grant.update(in_place=True, object_mib=_object_mib(db, row[0]))
    return grant


@contextmanager
def read_view(db, grant):
    text = getattr(db, "wb_text", None)
    if text is not None and text[0] != grant["id"]:
        db.wb_text = None
    resident = getattr(db, "wb_projection", None)
    if resident is not None and resident[0][1] != grant["id"]:
        db.wb_projection = None
    if grant.get("in_place"):
        from . import inplace
        with inplace.view(db, grant) as view:
            yield view
    else:
        restricted = grant["documents"] is not None
        scope_key = (grant["id"], tuple(grant["documents"])) if restricted else None
        # Purge residual temp.scoped immediately if switching grants or moving to an unrestricted grant.
        prev_scoped = getattr(db, "wb_scoped_key", None)
        if prev_scoped is not None and prev_scoped[2] != scope_key:
            db.execute("DROP TABLE IF EXISTS temp.scoped")
            db.wb_scoped_key = None
        try:
            if restricted:
                restrict_reads(db, grant["documents"])
                if hasattr(db, "wb_scope_key"):
                    db.wb_scope_key = scope_key
            elif hasattr(db, "wb_scope_key"):
                db.wb_scope_key = None
            yield db, None
        finally:
            if hasattr(db, "wb_scope_key"):
                db.wb_scope_key = None
            if restricted:
                db.execute("DROP VIEW IF EXISTS temp.heads")
                db.execute("DROP TABLE IF EXISTS temp.permitted")


def target(db, domain, action, doc, base, text):
    if file_domain(db, domain) or managed(db, domain):
        raise SourceError("denied")
    head = db.execute("SELECT event FROM heads WHERE source_id=? AND doc_id=?",
                      (domain, identity(doc))).fetchone()
    current = Event.parse(json.loads(head[0])) if head else None
    if action == "create":
        if current or base != 0:
            raise SourceError("conflict")
    elif (not current or current.operation != "upsert" or current.revision != base
          or base >= 2**63 - 1):
        raise SourceError("conflict")
    if action == "withdraw":
        return Event("source/1", domain, doc, "withdraw", base+1,
                     current.media_type, current.sha256)
    if action == "update" and current.media_type != "text/plain":
        raise SourceError("unsupported_media")
    data = text.encode()
    if len(data) > 32768:
        raise SourceError("text_too_large")
    extract("text/plain", data)
    return Event("source/1", domain, doc, "upsert", base+1, "text/plain", sha(data))


def submit(db, grant_info, name, args):
    """Both permission check and revision check run under BEGIN IMMEDIATE."""
    if grant_info["role"] != "manager" or name not in WRITES:
        raise SourceError("denied")
    doc = args["doc_id"]
    check_document(grant_info["documents"], doc)
    base = args.get("expected_revision", 0)
    text = args.get("text")
    event = target(db, grant_info["domain"], name, doc, base, text)
    key = secrets.token_hex(16)
    now = int(time.time())
    direct = name in ("create", "update") and name in grant_info["direct"]
    state = "applied" if direct else "pending"
    if direct:
        apply_locked(db, event, lambda: text.encode())
    else:
        reconcile(db)
        existing = db.execute("""SELECT id FROM changes WHERE grant_id=? AND action=?
            AND doc_id=? AND base=? AND digest=? AND state='pending' ORDER BY rowid LIMIT 1""",
            (grant_info["id"], name, doc, base, event.sha256)).fetchone()
        if existing:
            return receipt(existing[0], state, base, event.revision)
    if not direct and db.execute("SELECT count(*) FROM changes WHERE grant_id=? AND state='pending'",
                    (grant_info["id"],)).fetchone()[0] >= 50:
        raise SourceError("queue_full")
    db.execute("INSERT INTO changes VALUES(?,?,?,?,?,?,?,?,?,?)",
               (key, grant_info["id"], name, doc, base, None if direct else text,
                event.sha256, state, now, now if direct else None))
    if direct:
        reconcile(db)
    return receipt(key, state, base, event.revision)


def receipt(key, state, base, revision):
    return {"schema": "change/1", "id": key, "status": state,
            "expected_revision": base, "target_revision": revision,
            "http_status": 200 if state == "applied" else 202}


DETAILS = """SELECT c.id,c.grant_id,g.agent,g.domain,c.action,c.doc_id,c.base,c.digest,
                    c.state,c.created,c.decided,g.expires FROM changes c
             JOIN grants g ON c.grant_id=g.id"""


def audit(home):
    with owner(home) as db:
        return rows(db.execute("SELECT * FROM policy_events ORDER BY seq DESC"))


def pending(home):
    with owner(home) as db:
        reconcile(db)
        return rows(db.execute(DETAILS + " WHERE c.state='pending' ORDER BY c.rowid"))


def history(home):
    with owner(home) as db:
        reconcile(db)
        return rows(db.execute(DETAILS + " ORDER BY c.rowid DESC"))


def inspect(home, key):
    with owner(home) as db:
        reconcile(db)
        items = rows(db.execute(DETAILS + " WHERE c.id=?", (key,)))
        if not items:
            raise SourceError("missing")
        item = items[0]
        item["text"] = db.execute("SELECT body FROM changes WHERE id=?", (key,)).fetchone()[0]
        return item


def decide(home, key, approve):
    with owner(home) as db:
        row = db.execute("""SELECT g.domain,c.action,c.doc_id,c.base,c.body,c.digest,
                                   g.revoked,g.expires,g.role,c.grant_id,c.state,g.digest FROM changes c
                            JOIN grants g ON c.grant_id=g.id
                            WHERE c.id=?""", (key,)).fetchone()
        if not row:
            raise SourceError("missing")
        domain, action, doc, base, text, digest, revoked, expires, role, grant_id, state, credential = row
        if state == "conflict":
            raise SourceError("conflict")
        if state != "pending":
            raise SourceError("missing")
        now = int(time.time())
        if approve:
            if revoked or expires <= now or role != "manager" or action not in WRITES:
                raise SourceError("denied")
            check_document(scope(db, grant_id, credential), doc)
            event = target(db, domain, action, doc, base, text)
            if event.sha256 != digest:
                raise SourceError("conflict")
            apply_locked(db, event, lambda: text.encode())
        state = "approved" if approve else "rejected"
        db.execute("UPDATE changes SET state=?,body=NULL,decided=? WHERE id=?", (state, now, key))
        reconcile(db)
    return {"id": key, "status": state}
