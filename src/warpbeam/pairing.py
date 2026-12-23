"""Owner-approved local reader bindings. Tokens never leave the stdio process."""
import json
import os
import secrets
import sqlite3
import stat
import time
from pathlib import Path

from . import access, clients, delegation, host_broker
from .contracts import SourceError, identity
from .store import SourceStore

DAY = 86400
IDLE = 7 * DAY


def configure(actions):
    pair = actions.add_parser("pair", help="remember a trusted local reader, selected documents only")
    pair.add_argument("name")
    pair.add_argument("--project", required=True)
    pair.add_argument("--domain", required=True)
    pair.add_argument("--doc", action="append", required=True)
    pair.add_argument("--days", type=int, default=30, choices=range(1, 31), metavar="1..30")
    pair.add_argument("--trust-local", action="store_true",
                      help="legacy mode for fully trusted accounts only, no host verification")
    for option in ("host-exe", "host-script", "delegate-exe", "delegate-script"):
        pair.add_argument("--" + option)
    pair.add_argument("--delegate-to", help="allow single-document handoffs to this trusted reader")
    config = actions.add_parser("pair-config", help="render a paired launch for a trusted host")
    config.add_argument("id")
    config.add_argument("--target", choices=("Codex", "DSH"), required=True)
    change = actions.add_parser("rescope", help="preview replacement document list, then confirm its digest")
    change.add_argument("id")
    change.add_argument("--doc", action="append", required=True)
    change.add_argument("--confirm", help="digest from a matching preview")
    actions.add_parser("pairs", help="inspect paired readers and active sessions")
    for name in ("pause", "resume", "unpair"):
        actions.add_parser(name).add_argument("id")


def _credential(key, action, value=None):
    """Separate from library snapshots. One trusted OS account, not process isolation."""
    clients.server_name(key)
    if os.name == "nt":
        try:
            import win32cred as cred
            target = "WarpBeam/Reader/" + key
            kind = cred.CRED_TYPE_GENERIC
            if action == "save":
                cred.CredWrite(dict(Type=kind, TargetName=target, UserName="WarpBeam",
                                    CredentialBlob=value,
                                    Persist=cred.CRED_PERSIST_LOCAL_MACHINE), 0)
            elif action == "delete":
                cred.CredDelete(target, kind, 0)
            else:
                blob = cred.CredRead(target, kind, 0)["CredentialBlob"]
                return blob.decode("utf-16-le" if len(blob) == 86 else "ascii") if isinstance(blob, bytes) else blob
        except Exception:
            raise SourceError("credential_unavailable") from None
        return
    root = Path.home() / ".warpbeam-pairs"
    if action == "save":
        root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SourceError("unsafe_credential_store")
    path = root / key
    if action == "save":
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(value.encode("ascii"))
    elif action == "delete":
        path.unlink(missing_ok=True)
    else:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise SourceError("unsafe_credential_store")
            return f.read(44).decode("ascii")


def _install(db):
    delegation.install(db)
    host_broker.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS reader_pairs(
        id TEXT PRIMARY KEY,project TEXT,home TEXT,proof TEXT,recipient TEXT,
        last_used INTEGER,paused INTEGER DEFAULT 0,generation INTEGER DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS reader_leases(
        digest TEXT PRIMARY KEY, pair TEXT, expires INTEGER)""")
    db.execute("CREATE INDEX IF NOT EXISTS leases_by_pair ON reader_leases(pair)")
    db.execute("CREATE INDEX IF NOT EXISTS leases_by_expiry ON reader_leases(expires)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS stop_leases AFTER UPDATE OF revoked ON grants
        WHEN NEW.revoked=1 BEGIN DELETE FROM reader_leases WHERE pair=NEW.id; END""")


def _event(db, key, action):
    db.execute("INSERT INTO policy_events(at,event,grant_id) VALUES(?,?,?)",
               (int(time.time()), action, key))


def _state(expires, revoked, last, paused, now):
    if revoked:
        return "revoked"
    if expires <= now or last + IDLE <= now:
        return "expired"
    return "paused" if paused else "active"


def _pairs(db):
    now = int(time.time())
    for key, agent, domain, digest, end, revoked, project, recipient, last, paused, path in db.execute("""
            SELECT g.id,agent,domain,digest,expires,revoked,project,recipient,last_used,paused,home
            FROM grants g JOIN reader_pairs p ON p.id=g.id ORDER BY g.rowid DESC"""):
        binding = db.execute("SELECT host,recipient,parent FROM host_bindings WHERE id=?", (key,)).fetchone()
        exe, *args = (host_broker.command(Path(path), key) if binding else
                      clients.command(Path(path), key, paired=True))
        state = _state(end, revoked, last, paused, now)
        yield dict(id=key, host=json.loads(binding[0]) if binding else None,
                   recipient_host=json.loads(binding[1]) if binding and binding[1] else None,
                   parent=binding[2] if binding else None, agent=agent, domain=domain, project=project, delegate_to=recipient,
                   documents=access.scope(db, key, digest), expires=end, last_used=last,
                   idle_deadline=min(end, last + IDLE), state=state,
                   leases=db.execute("SELECT count(*) FROM reader_leases WHERE pair=? AND expires>?",
                                       (key, now)).fetchone()[0],
                   stdio=dict(command=exe, args=args), server=clients.server_name(key))


def _invalidate(db, key):
    db.execute("UPDATE reader_pairs SET generation=generation+1 WHERE id=?", (key,))
    db.execute("DELETE FROM reader_leases WHERE pair=?", (key,))
    db.execute("""UPDATE grants SET revoked=1 WHERE id IN
                  (SELECT child FROM reader_delegations WHERE parent=?)""", (key,))


def _rescope(db, key, args):
    docs = sorted({identity(d) for d in args.doc})
    if not 1 <= len(docs) <= 128:
        raise SourceError("invalid_grant")
    domain, digest, generation = db.execute("""SELECT domain,digest,generation
        FROM grants JOIN reader_pairs USING(id) WHERE id=?""", (key,)).fetchone()
    old = access.scope(db, key, digest)
    revisions = []
    for doc in docs:
        row = db.execute("""SELECT revision FROM heads WHERE source_id=? AND doc_id=?
                            AND payload IS NOT NULL""", (domain, doc)).fetchone()
        if not row:
            raise SourceError("missing")
        revisions.append((doc, row[0]))
    preview = dict(id=key, domain=domain, old=old, documents=docs,
                   added=sorted(set(docs)-set(old)), removed=sorted(set(old)-set(docs)),
                   ends_sessions=docs != old, revokes_children=docs != old)
    confirm = access.sha(json.dumps([preview, generation, revisions]).encode())
    if args.confirm is None:
        return dict(preview, confirm=confirm, applied=False)
    if args.confirm != confirm:
        raise SourceError("scope_changed")
    if docs != old:
        _invalidate(db, key)
        db.execute("DELETE FROM grant_documents WHERE grant_id=?", (key,))
        db.executemany("INSERT INTO grant_documents VALUES(?,?)", ((key, d) for d in docs))
        _event(db, key, "rescope")
    return dict(preview, applied=True)


def command(home, args):
    if args.action == "pair-config":
        with access.owner(home) as db:
            _install(db)
            pair = next((p for p in _pairs(db) if p["id"] == args.id), None)
        if not pair or pair["state"] != "active":
            raise SourceError("profile_inactive")
        exe, argv = pair["stdio"]["command"], pair["stdio"]["args"]
        name = clients.server_name(args.id)
        if args.target == "Codex":
            return dict(toml=clients._toml_block(name, dict(command=exe, args=argv)))
        return [dict(insert=[dict(id=name, name="@deepseek-ai/dsh-mcp-client",
                     config=dict(transport="stdio", serverName=name, failOnStartupError=True,
                                 command=exe, args=argv))])]
    if args.action == "pair":
        docs = sorted({identity(d) for d in args.doc})
        agent, domain, project = map(identity, (args.name, args.domain, args.project))
        peer = identity(args.delegate_to) if args.delegate_to is not None else None
        if peer == agent or not 1 <= len(docs) <= 128 or not 1 <= args.days <= 30:
            raise SourceError("invalid_grant")
        host = target = None
        if args.host_exe:
            if getattr(args, "trust_local", False):
                raise SourceError("invalid_grant")
            host = host_broker.pin(args.host_exe, args.host_script)
            if host != getattr(args, "expected_host", host):
                raise SourceError("scope_changed")
            if peer:
                target = host_broker.pin(args.delegate_exe, args.delegate_script)
                if target != getattr(args, "expected_target", target):
                    raise SourceError("scope_changed")
                if target == host:
                    raise SourceError("invalid_host")
        elif (args.host_script or args.delegate_exe or args.delegate_script
              or not getattr(args, "trust_local", False)):
            raise SourceError("host_required")
        now = int(time.time())
        with access.owner(home) as db:
            _install(db)
            for doc in docs:
                if not db.execute("""SELECT 1 FROM heads WHERE source_id=? AND doc_id=?
                                     AND payload IS NOT NULL""", (domain, doc)).fetchone():
                    raise SourceError("missing")
            # Discard the underlying bearer. Only the paired protocol can mint leases.
            key = access.issue_locked(db, agent, domain, "reader", [], now + args.days * DAY,
                                      docs, False)["id"]
            if host:
                db.execute("INSERT INTO host_bindings VALUES(?,?,?,NULL)", (key, host, target))
            proof = secrets.token_urlsafe(32)
            db.execute("""INSERT INTO reader_pairs(id,project,home,proof,recipient,last_used)
                          VALUES(?,?,?,?,?,?)""",
                       (key, project, str(home.resolve()), ("host:" if host else "") + access.sha(proof.encode()), peer, now))
            result = next(p for p in _pairs(db) if p["id"] == key)
            _credential(key, "save", proof)
        return result
    with access.owner(home) as db:
        _install(db)
        if args.action == "pairs":
            return dict(pairs=list(_pairs(db)))
        key = args.id
        row = db.execute("""SELECT expires,revoked,last_used,paused FROM grants
                            JOIN reader_pairs USING(id) WHERE id=?""", (key,)).fetchone()
        if not row:
            raise SourceError("missing")
        child = db.execute("SELECT parent FROM host_bindings WHERE id=?", (key,)).fetchone()
        if child and child[0] and args.action != "unpair":
            raise SourceError("denied")
        if args.action == "unpair":
            db.execute("UPDATE grants SET revoked=1 WHERE id=?", (key,))
        else:
            if _state(*row, int(time.time())) in ("revoked", "expired"):
                raise SourceError("profile_inactive")
            if args.action == "rescope":
                return _rescope(db, key, args)
            pause = args.action == "pause"
            if pause != bool(row[3]):
                _invalidate(db, key)
                db.execute("UPDATE reader_pairs SET paused=? WHERE id=?", (pause, key))
                _event(db, key, args.action)
    result = dict(id=key, action=args.action)
    if args.action == "unpair" and not (child and child[0]):
        try:
            _credential(key, "delete")
        except (OSError, SourceError):
            result["cleanup_pending"] = True
    return result


def authorize(db, token):
    now = int(time.time())
    row = db.execute("""SELECT g.id,g.domain,g.digest FROM reader_leases l
        JOIN reader_pairs p ON p.id=l.pair JOIN grants g ON g.id=p.id
        WHERE l.digest=? AND l.expires>? AND g.expires>? AND g.revoked=0
        AND p.paused=0 AND p.last_used>? AND g.role='reader'""",
                     (access.sha(token.encode()), now, now, now-IDLE)).fetchone()
    if not row or not row[2].startswith("docs:"):
        raise SourceError("unauthorized")
    return dict(id=row[0], domain=row[1], role="reader", direct=[],
                documents=access.scope(db, row[0], row[2]))


class Reader:
    """One process owns one lease. Serial stdio requests share it, other launches do not."""
    def __init__(self, home, key, *, verified=None):
        self.verified = verified
        self.proof_key = key
        with SourceStore(home, readonly=True).connect() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='host_bindings'").fetchone():
                binding = db.execute("SELECT host,parent FROM host_bindings WHERE id=?", (key,)).fetchone()
                if binding:
                    if binding[0] != verified:
                        raise SourceError("host_required")
                    self.proof_key = binding[1] or key
        self.home, self.key = home, key
        self.generation = self.token = None
        self.until = self.touch = 0
        self.refresh(False)

    def refresh(self, use):
        now = int(time.time())
        if now < self.until - 120 and (not use or self.touch > now):
            return self.token
        try:
            proof = _credential(self.proof_key, "read")
        except (OSError, UnicodeError):
            raise SourceError("credential_unavailable") from None
        with SourceStore(self.home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            row = db.execute("""SELECT expires,revoked,last_used,paused,generation,proof,home,recipient
                FROM reader_pairs JOIN grants USING(id) WHERE id=?""", (self.key,)).fetchone()
            if (not row or _state(*row[:4], now) != "active"
                    or self.generation not in (None, row[4]) or str(self.home.resolve()) != row[6]
                    or not secrets.compare_digest(("host:" if self.verified else "") + access.sha(proof.encode()), row[5])):
                raise SourceError("profile_inactive")
            last = row[2]
            if use:
                last = now
                db.execute("UPDATE reader_pairs SET last_used=? WHERE id=?", (now, self.key))
            token, until = self.token, self.until
            deadline = min(row[0], last + IDLE)
            if until <= now or (until <= now + 120 and until < deadline):
                if token:
                    db.execute("DELETE FROM reader_leases WHERE digest=?", (access.sha(token.encode()),))
                db.execute("DELETE FROM reader_leases WHERE expires<=?", (now,))
                token = "wb." + secrets.token_urlsafe(32)
                until = min(now + 600, deadline)
                db.execute("INSERT INTO reader_leases VALUES(?,?,?)",
                           (access.sha(token.encode()), self.key, until))
                _event(db, self.key, "lease_renew" if self.token else "lease_start")
        self.generation, self.recipient = row[4], row[7]
        self.token, self.until = token, until
        if use:
            self.touch = now + 60
        return token

    def check(self):
        with SourceStore(self.home, readonly=True).connect() as db:
            authorize(db, self.token)

    def dispatch(self, session, message):
        from .mcp import error
        if not isinstance(message, dict) or message.get("method") not in ("tools/list", "tools/call"):
            return session.dispatch(message)
        if "id" not in message or session.phase != "ready" or message.get("jsonrpc") != "2.0":
            return session.dispatch(message)
        request_id = message["id"]
        params = message.get("params", {})
        if type(request_id) not in (str, int) or not isinstance(params, dict):
            return session.dispatch(message)
        call = message["method"] == "tools/call"
        try:
            session.token = self.refresh(call and params.get("name") in
                                         ("read", "resolve", "search", "library_grant_reader"))
            tools = delegation.catalog() if self.recipient else {}
            name = params.get("name")
            if call and isinstance(name, str) and name in tools:
                args = params.get("arguments", {})
                if (not isinstance(args, dict) or set(args) != set(tools[name]["inputSchema"]["required"])
                        or ("profile" in args and not isinstance(args["profile"], str))):
                    return error(-32602, "Invalid params", request_id)
                with SourceStore(self.home, readonly=True).connect() as db:
                    domain = authorize(db, self.token)["domain"]
                try:
                    body = delegation.dispatch(self.home, self.token, self.key, domain, name, args)
                    failed = False
                except SourceError as exc:
                    body, failed = {"error": str(exc)}, True
                result = dict(isError=failed, structuredContent=body,
                              content=[dict(type="text", text=json.dumps(body))])
                reply = dict(jsonrpc="2.0", id=request_id, result=result)
            else:
                reply = session.dispatch(message)
                if not call and reply and "result" in reply and tools:
                    issue = tools["library_grant_reader"]
                    issue["description"] += f" Only {self.recipient}, 1–900 seconds."
                    issue["inputSchema"]["properties"].update(
                        agent=dict(type="string", enum=[self.recipient]),
                        ttl=dict(type="integer", minimum=1, maximum=900))
                    reply["result"]["tools"].extend(tools.values())
            self.check()
            return reply
        except (ValueError, OSError, sqlite3.Error):
            return error(-32001, "Access unavailable", request_id)

    def close(self):
        with SourceStore(self.home).connect() as db:
            db.execute("DELETE FROM reader_leases WHERE digest=?", (access.sha(self.token.encode()),))
