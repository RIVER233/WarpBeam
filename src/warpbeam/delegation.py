"""One-hop, owner-enabled delegation of document readers. No token leaves the host."""
import time

from . import access, clients
from .contracts import SourceError, identity
from .store import SourceStore


def install(db):
    db.execute("CREATE TABLE IF NOT EXISTS delegation_rights(parent TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS reader_delegations(
        child TEXT PRIMARY KEY,parent TEXT NOT NULL,created INTEGER NOT NULL)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS revoke_readers AFTER UPDATE OF revoked ON grants
        WHEN NEW.revoked=1 BEGIN
        UPDATE grants SET revoked=1 WHERE id IN
            (SELECT child FROM reader_delegations WHERE parent=NEW.id);
        END""")


def allowed(db,key):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='delegation_rights'").fetchone()
                and db.execute("SELECT 1 FROM delegation_rights WHERE parent=?",(key,)).fetchone())


def settings(home,domain):
    from .maintenance import policy
    with access.owner(home) as db:
        result=[]
        for key,name,expires in db.execute("""SELECT id,agent,expires FROM grants WHERE domain=?
                AND revoked=0 AND expires>? AND role='reader'""",(domain,int(time.time()))):
            if policy(home,key).is_file():
                result.append(dict(profile=key,agent=name,expires=expires,enabled=allowed(db,key)))
        return result


def set_right(home,domain,key,enabled):
    from .maintenance import policy
    if type(enabled) is not bool or not policy(home,key).is_file():
        raise SourceError("denied")
    with access.owner(home) as db:
        install(db)
        if not db.execute("""SELECT 1 FROM grants WHERE id=? AND domain=? AND revoked=0
                AND expires>? AND role='reader'""",(key,domain,int(time.time()))).fetchone():
            raise SourceError("denied")
        if enabled:
            db.execute("INSERT OR IGNORE INTO delegation_rights VALUES(?)",(key,))
        else:
            db.execute("DELETE FROM delegation_rights WHERE parent=?",(key,))
            db.execute("""UPDATE grants SET revoked=1 WHERE id IN
                        (SELECT child FROM reader_delegations WHERE parent=?)""",(key,))
        db.execute("INSERT INTO policy_events(at,event,grant_id) VALUES(?,?,?)",
                   (int(time.time()),"delegate_on" if enabled else "delegate_off",key))
    return dict(enabled=enabled)


def tools(home,key):
    with SourceStore(home,readonly=True).connect() as db:
        if not allowed(db,key):
            return {}
    return catalog()


def catalog():
    from .maintenance import tool,TEXT,NUMBER
    return {t["name"]:t for t in [
        tool("library_grant_reader","Issue a non-delegable reader for ONE document in this domain. Returns local stdio settings, never a token.",
             dict(agent=TEXT,doc=TEXT,ttl=NUMBER),("agent","doc","ttl")),
        tool("library_readers","List reader profiles issued by this grant.",read=True),
        tool("library_revoke_reader","Revoke one of your own delegated readers.",dict(profile=TEXT),("profile",)),
    ]}


def dispatch(home,token,key,domain,name,args):
    with access.owner(home) as db:
        who=access.authorize(db,token)
        paired = token.startswith("wb.")
        if who["id"]!=key or who["domain"]!=domain or (not paired and not allowed(db,key)):
            raise SourceError("denied")
        if paired:
            recipient = db.execute("SELECT recipient FROM reader_pairs WHERE id=?", (key,)).fetchone()[0]
            if not recipient or name not in ("library_readers","library_revoke_reader","library_grant_reader"):
                raise SourceError("denied")
            if name == "library_grant_reader" and (args.get("agent") != recipient
                    or type(args.get("ttl")) is not int or not 1 <= args["ttl"] <= 900):
                raise SourceError("denied")
        if name=="library_readers":
            return dict(readers=[dict(profile=k,agent=a,expires=e,revoked=bool(r),doc=d)
                for k,a,e,r,d in db.execute("""SELECT g.id,g.agent,g.expires,g.revoked,s.doc_id
                    FROM reader_delegations x JOIN grants g ON g.id=x.child
                    JOIN grant_documents s ON s.grant_id=g.id WHERE x.parent=? ORDER BY x.created DESC""",(key,))])
        if name=="library_revoke_reader":
            child=args["profile"]
            if not db.execute("SELECT 1 FROM reader_delegations WHERE child=? AND parent=?",(child,key)).fetchone():
                raise SourceError("denied")
            db.execute("UPDATE grants SET revoked=1 WHERE id=?",(child,))
            return dict(profile=child,revoked=True)
        agent,doc,ttl=identity(args["agent"]),identity(args["doc"]),args["ttl"]
        parent,until=db.execute("SELECT agent,expires FROM grants WHERE id=?",(key,)).fetchone()
        now=int(time.time())
        if who["documents"] is not None and doc not in who["documents"]:
            raise SourceError("denied")
        if agent==parent or not 1<=ttl<=86400 or now>=until:
            raise SourceError("invalid_grant")
        if not db.execute("SELECT 1 FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
                          (domain,doc)).fetchone():
            raise SourceError("missing")
        expires=min(now+ttl,until)
        grant=access.issue_locked(db,agent,domain,"reader",[],expires,[doc],False)
        child=grant["id"]
        db.execute("INSERT INTO reader_delegations VALUES(?,?,?)",(child,key,now))
        if paired:
            route = db.execute("SELECT recipient FROM host_bindings WHERE id=?", (key,)).fetchone()
            if route:
                if not route[0]:
                    raise SourceError("denied")
                from . import host_broker
                db.execute("""INSERT INTO reader_pairs(id,project,home,proof,last_used)
                              SELECT ?,project,home,proof,? FROM reader_pairs WHERE id=?""",
                           (child, now, key))
                db.execute("INSERT INTO host_bindings VALUES(?,?,NULL,?)", (child,route[0],key))
                exe,*argv=host_broker.command(home,child)
                return dict(profile=child,agent=agent,domain=domain,doc=doc,expires=expires,
                            stdio=dict(command=exe,args=argv))
    if paired:
        try:
            (home / "profiles").mkdir(mode=0o700, exist_ok=True)
            if (home / "profiles").is_symlink():
                raise SourceError("denied")
        except (OSError, SourceError):
            access.revoke(home, child)
            raise
    clients.save_profile(home,grant)
    exe,*argv=clients.command(home,child)
    return dict(profile=child,agent=agent,domain=domain,doc=doc,expires=expires,
                stdio=dict(command=exe,args=argv))
