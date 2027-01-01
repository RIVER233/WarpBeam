"""Local first run, profile lifecycle and offline integrity checks."""
from argparse import Namespace
from contextlib import closing
from pathlib import Path
import json
import re
import shutil
import sqlite3
import time

from . import access, agent_setup, clients, delegation, maintenance, parse_usage, publication, vault
from .contracts import SourceError, identity
from .store import SourceStore, managed


def health(home, backups=None):
    result = dict(ok=True, checks={}, free_bytes=shutil.disk_usage(home).free)
    for name in (vault.DB, vault.QUEUE):
        path = home/name
        if name == vault.QUEUE and not path.exists():
            continue
        try:
            if path.is_symlink() or not path.is_file():
                raise SourceError("invalid_home")
            count = vault.check(path)
            if name == vault.DB:
                result["documents"] = count
            result["checks"][name] = "ok"
        except SourceError as exc:
            result["checks"][name] = str(exc)
            result["ok"] = False
        except (sqlite3.Error, OSError, KeyError, TypeError, ValueError):
            result["checks"][name] = "invalid_database"
            result["ok"] = False
    if result["ok"]:
        with SourceStore(home,readonly=True).connect() as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "grants" in tables:
                result["active_grants"] = db.execute(
                    "SELECT count(*) FROM grants WHERE revoked=0 AND expires>?",(int(time.time()),)).fetchone()[0]
            if "parser_usage" in tables:
                result["unresolved_jobs"] = db.execute(
                    "SELECT count(*) FROM parser_usage WHERE phase NOT IN ('ready','rejected')").fetchone()[0]
    if backups:
        paths = [p for p in backups.iterdir() if re.fullmatch(r"snapshot-[0-9a-f]{32}",p.name)
                 and not p.is_symlink() and p.is_dir()]
        result["snapshots"] = len(paths)
        result["backup_free_bytes"] = shutil.disk_usage(backups).free
        if paths:
            latest = max(paths,key=lambda p:p.stat().st_mtime_ns)
            result["latest"] = latest.name
            try:
                vault.verify(latest)
                result["checks"]["latest_snapshot"] = "ok"
            except SourceError as exc:
                result["checks"]["latest_snapshot"] = str(exc)
                result["ok"] = False
    return result


def prune(home, apply):
    # Revocation and expiry are final for an ID. Never remove the grant audit trail.
    directory = home/"profiles"
    if directory.is_symlink():
        raise SourceError("invalid_profile")
    count = 0
    with SourceStore(home,readonly=True).connect() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='grants'").fetchone():
            for key, in db.execute("SELECT id FROM grants WHERE revoked=1 OR expires<=?",(int(time.time()),)):
                for path in (clients.secret(home,key),maintenance.policy(home,key),maintenance.intake_policy(home,key),
                             clients.continuous_marker(home, key)):
                    if path.is_file() and not path.is_symlink():
                        count += 1
                        if apply:
                            path.unlink(missing_ok=True)
    return dict(eligible_files=count,removed_files=count if apply else 0)


def _directory(home, requested, label, first):
    directory = Path(requested).absolute() if requested else home.with_name(home.name+"."+label)
    if directory.is_symlink() or directory.resolve().is_relative_to(home) or home.is_relative_to(directory.resolve()):
        raise SourceError("invalid_roots")
    if first and not requested and directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise SourceError("explicit_directory_required")
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    return str(directory.resolve())


def _initialize(home,args):
    from .cli import doctor
    if args.restore:
        archive = Path(args.restore)
        vault.verify(archive)
        source = vault.digest(archive/"manifest.json")
        if not home.exists():
            vault.transfer(home,"restore",archive)
            (home/".restored-from").write_text(source,encoding="ascii")
        else:
            marker = home/".restored-from"
            if not marker.is_file() or marker.is_symlink() or marker.read_text(encoding="ascii") != source:
                raise SourceError("new_destination_required")
    if not (home/vault.DB).exists() and home.exists() and any(home.iterdir()):
        raise SourceError("invalid_home")
    home.mkdir(parents=True,mode=0o700,exist_ok=True)
    if not doctor(home)["ok"]:
        raise SourceError("doctor_failed")


def _bind(home,args,db):
    db.execute("""CREATE TABLE IF NOT EXISTS bindings(
        agent TEXT,domain TEXT,profile TEXT,binding TEXT,spec TEXT,PRIMARY KEY(agent,domain))""")
    row = db.execute("SELECT profile,binding,spec FROM bindings WHERE agent=? AND domain=?",
                     (args.name,args.domain)).fetchone()
    manager = args.role=="library"
    folder = _directory(home,args.folder,"inbox",row is None) if args.role in ("imports", "library") else None
    backups = _directory(home,args.backups,"backups",row is None) if manager else None
    if manager:
        maintenance.roots(home,folder,backups)
    fields = [args.role,folder,backups,args.delegate_readers,args.ttl]
    if args.suggest:
        fields.append("suggest")
    created = row is None or args.rotate
    # Existing setup profiles included graph access. Preserve their exact launch on reuse.
    graph = args.graph or args.suggest or args.role=="reviewer"
    flags = ["graph" if graph else "basic"]
    if args.continuous:
        flags.append("continuous")
    spec = json.dumps([*fields, *flags])
    if not created and not args.continuous and row[2]==json.dumps(fields):
        graph = True
        spec = row[2]
    if not created:
        key,binding,old = row
        if old!=spec:
            raise SourceError("setup_scope_changed")
        with SourceStore(home,readonly=True).connect() as src:
            if not src.execute("SELECT 1 FROM grants WHERE id=? AND revoked=0 AND expires>?",
                               (key,int(time.time()))).fetchone():
                raise SourceError("profile_inactive")
            from . import findings, suggestions
            if (findings.enabled(src, key) != (args.role == "reviewer")
                    or bool(suggestions.enabled(src, key)) != args.suggest):
                raise SourceError("setup_scope_changed")
            if delegation.allowed(src,key)!=args.delegate_readers:
                raise SourceError("setup_scope_changed")
        if manager or args.role=="imports":
            scope,actual,dest=maintenance.authorize(home,clients.load(home,key),key)
            if (scope,actual,dest)!=(args.domain,Path(folder),Path(backups) if backups else None):
                raise SourceError("setup_scope_changed")
        elif maintenance.active(home,key):
            raise SourceError("setup_scope_changed")
        result = agent_setup.inspect_reader(home,key)
        if (result["agent"]!=args.name or result["domain"]!=args.domain
                or result["documents"] is not None or result["graph"]!=graph
                or clients.continuous_marker(home, key).is_file() != args.continuous):
            raise SourceError("setup_scope_changed")
    else:
        request = Namespace(action="connect",name=args.name,domain=args.domain,ttl=args.ttl,
                            graph=graph,continuous=args.continuous,doc=None,manage_library=manager,manage_imports=args.role=="imports",
                            folder=folder,backups=backups,delegate_readers=args.delegate_readers,
                            suggest=args.suggest,review_findings=args.role=="reviewer")
        result = agent_setup.dispatch(home,request,via_setup=True)
        key = result["profile"]
        binding = row[1] if row else key
    try:
        if folder:
            vault.bind_inbox(home, args.domain, Path(folder), explicit=bool(args.folder), db=db)
        if args.codex_config:
            path = Path(args.codex_config)
            if path.name!="config.toml" or any(path.resolve().is_relative_to(Path(d)) for d in (home,folder,backups) if d):
                raise SourceError("invalid_client_config")
            result["registration"]=clients.register(home,key,"Codex",path,graph=graph,binding=binding)
        db.execute("INSERT OR REPLACE INTO bindings VALUES(?,?,?,?,?)",
                   (args.name,args.domain,key,binding,spec))
        db.commit()
    except Exception:
        if created:
            agent_setup.disconnect(home,key)
        raise
    if row and created:
        agent_setup.disconnect(home,row[0])
    result.update(server=clients.server_name(binding),reused=not created,role=args.role,
                  folder=folder,backups=backups,home=str(home))
    return result


def run(home,args):
    if home.is_symlink() or any((home/name).is_symlink() for name in
                                (vault.DB,vault.QUEUE,"profiles","agent-local.sqlite")):
        raise SourceError("invalid_home")
    home = home.resolve()
    if args.action!="setup":
        if not (home/vault.DB).is_file():
            raise SourceError("missing")
        if args.action=="health":
            return health(home)
        return prune(home,args.apply)
    identity(args.name)
    identity(args.domain)
    if (not 1<=args.ttl<=86400 or (args.role!="library" and (args.delegate_readers or args.backups))
            or (args.role in ("reader", "reviewer") and args.folder)
            or (args.role=="reviewer" and args.suggest)):
        raise SourceError("invalid_grant")
    _initialize(home,args)
    with closing(sqlite3.connect(home/"agent-local.sqlite",timeout=20)) as local:
        local.execute("BEGIN IMMEDIATE")
        with SourceStore(home,readonly=True).connect() as src:
            exists = managed(src,args.domain)
            if not exists and src.execute("SELECT 1 FROM heads WHERE source_id=?",(args.domain,)).fetchone():
                raise SourceError("unmanaged_domain")
        if not exists:
            publication.manage(home,args.domain,new_only=True)
        with SourceStore(home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            parse_usage.install(db)
            db.execute("INSERT OR IGNORE INTO parser_limits VALUES('mineru',0,0)")
        return _bind(home,args,local)
