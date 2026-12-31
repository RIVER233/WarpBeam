"""Owner-only, offline transfer of trusted library snapshots."""
from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
import secrets
import sqlite3
import tempfile

from . import intake, intake_queue, services_config
from .contracts import SourceError, identity
from .store import SourceStore

DB = "sources.sqlite"
QUEUE = "intake.sqlite"
FORMAT = "warpbeam-backup/1"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()


def check(path, *, snapshot=False):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise SourceError("invalid_database")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if path.name == QUEUE:
            if not {"history","candidates"} <= tables:
                raise SourceError("invalid_queue")
            return
        if snapshot and "local_files" in tables and db.execute(
                "SELECT 1 FROM local_files WHERE root IS NOT NULL OR relative IS NOT NULL OR stamp IS NOT NULL"
        ).fetchone():
            raise SourceError("invalid_backup")
        count = 0
        for raw, payload in db.execute("SELECT event,payload FROM heads WHERE payload IS NOT NULL"):
            if intake.sha(payload) != json.loads(raw)["sha256"]:
                raise SourceError("digest_mismatch")
            count += 1
        from . import text_projection
        text_projection.verify(db)
        if "source_streams" in tables:
            from .source_history import verify_journal
            verify_journal(db)
        if "memory_records" in tables:
            from .memory import verify_history
            verify_history(db)
        if "domain_meta" in tables:
            import re
            for tbl, in db.execute("SELECT table_name FROM domain_meta"):
                if not re.fullmatch(r"fts_d_[0-9a-f]{16}", tbl) or tbl not in tables:
                    raise SourceError("invalid_database")
        if "external_parse_cache" in tables:
            for sha, blob in db.execute("SELECT digest,result FROM external_parse_cache"):
                if sha and (not blob or intake.sha(blob) != sha):
                    raise SourceError("cache_corrupt")
                if not sha and blob is not None and intake.sha(blob[64:]).encode() != blob[:64]:
                    raise SourceError("cache_corrupt")
        return count


def snapshot(home, out):
    if not (home/DB).is_file():
        raise SourceError("missing")
    names = [DB]
    if (home/QUEUE).exists():
        names.append(QUEUE)
    with ExitStack() as stack:
        # Hold writers on both DBs while backup() reads committed pages, including WAL.
        # Publishers acquire the review queue first and then the source database.
        for name in reversed(names):
            if (home/name).is_symlink():
                raise SourceError("invalid_home")
            lock = stack.enter_context(closing(sqlite3.connect(home/name)))
            lock.execute("BEGIN IMMEDIATE")
        for name in names:
            with closing(sqlite3.connect(home/name)) as src, closing(sqlite3.connect(out/name)) as dst:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
        cfg = services_config.load_config(home)["parser"]
    # Preserve cache identity, never copy services.json, credentials or custom endpoint paths.
    provider = cfg["provider"]
    if provider != "builtin" and cfg["base_url"] in ("",services_config.PARSER_DEFAULTS[provider]["base_url"]):
        public = {k:cfg[k] for k in ("provider","base_url","mode","language")}
        (out/"services.json").write_text(json.dumps(dict(parser=public)), encoding="utf8")
        names.append("services.json")
    with closing(sqlite3.connect(out/DB)) as db, db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "grants" in tables:
            db.execute("UPDATE grants SET revoked=1")
        if "host_bindings" in tables:
            db.execute("DELETE FROM host_bindings")
        if "reader_pairs" in tables:
            db.execute("DELETE FROM reader_leases")
            db.execute("DELETE FROM reader_pairs")
        if "parser_requests" in tables:
            db.execute("DELETE FROM parser_requests")
        if "local_files" in tables:
            db.execute("UPDATE local_files SET root=NULL,relative=NULL,stamp=NULL")
            db.commit()
            db.execute("VACUUM")
    if QUEUE in names:
        with closing(sqlite3.connect(out/QUEUE)) as db, db:
            db.execute("UPDATE candidates SET path=NULL WHERE path IS NOT NULL")
    manifest = dict(format=FORMAT, files={name:digest(out/name) for name in names})
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf8")


def verify(folder, out=None):
    import shutil
    try:
        file = folder/"manifest.json"
        if file.is_symlink() or file.stat().st_size > 16384:
            raise SourceError("invalid_backup")
        manifest = json.loads(file.read_text(encoding="utf8"))
        files = manifest["files"]
        if (manifest["format"] != FORMAT or not isinstance(files,dict) or DB not in files
                or set(files)-{DB,QUEUE,"services.json"}
                or {x.name for x in folder.iterdir()} != set(files)|{"manifest.json"}):
            raise SourceError("invalid_backup")
        for name, sha in files.items():
            path = folder/name
            if path.is_symlink() or not path.is_file():
                raise SourceError("invalid_backup")
            if out:
                path = Path(shutil.copyfile(path,out/name))
            if digest(path) != sha:
                raise SourceError("backup_digest_mismatch")
        root = out or folder
        if QUEUE in files:
            check(root/QUEUE)
        return dict(format=FORMAT,documents=check(root/DB, snapshot=True),files=len(files),
                    parser_settings="services.json" in files, verified=True)
    except SourceError:
        raise
    except (ValueError,TypeError,KeyError,sqlite3.Error,OSError):
        raise SourceError("invalid_backup") from None


def restore_wal(db):
    # Snapshots are single-file DELETE databases. Only change the verified working copy.
    if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
        raise SourceError("wal_unavailable")


def transfer(home, action, folder):
    if action == "verify":
        return verify(folder)
    source,target = (home,folder) if action=="backup" else (folder,home)
    with destination(source, target) as out:
        if action=="backup":
            snapshot(source,out)
            result=verify(out)
        else:
            result=verify(source,out)
            with closing(sqlite3.connect(out / DB)) as db:
                restore_wal(db)
    return result


@contextmanager
def destination(source, target):
    if target.is_symlink() or target.exists() or target.resolve().is_relative_to(source.resolve()):
        raise SourceError("new_destination_required")
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        out=Path(tmp)/"stage"
        out.mkdir(mode=0o700)
        yield out
        for path in out.iterdir():
            path.chmod(0o600)
            with path.open("rb+") as f:
                os.fsync(f.fileno())
        if target.exists() or target.is_symlink():
            raise SourceError("new_destination_required")
        out.rename(target)


def _selection(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 50:
        raise SourceError("invalid_arguments")
    selected = {}
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"file", "doc", "sha256", "state", "bytes"}
                or not all(isinstance(row[k], str) and row[k] for k in ("file", "doc", "sha256"))
                or row["state"] not in ("new", "changed", "moved")
                or type(row["bytes"]) is not int or row["bytes"] < 0 or row["file"] in selected):
            raise SourceError("invalid_arguments")
        selected[row["file"]] = row
    return selected


def _inbox_matches(db, domain, folder):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='inbox_roots'").fetchone():
        row = db.execute("SELECT folder FROM inbox_roots WHERE domain=?", (domain,)).fetchone()
        if row:
            if row[0] != str(folder):
                raise SourceError("inbox_root_conflict")
            return True
    return False


def inbox_bound(home, domain, folder):
    # Local directory names must not travel with backups or published evidence.
    local = home / "agent-local.sqlite"
    if local.is_symlink():
        raise SourceError("invalid_home")
    if not local.exists():
        return False
    with closing(sqlite3.connect(local.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return _inbox_matches(db, domain, folder)


def require_empty_domain(db, domain):
    # Older and restored libraries have relative names but no proven root.
    if db.execute("SELECT 1 FROM heads WHERE source_id=?", (domain,)).fetchone():
        raise SourceError("explicit_directory_required")


def bind_inbox(home, domain, folder, *, explicit, db=None):
    # Setup already holds the same writer lock. Other entry points serialize
    # their first claim and recheck it before touching locations or the queue.
    if db is None:
        local = home / "agent-local.sqlite"
        if local.is_symlink():
            raise SourceError("invalid_home")
        with closing(sqlite3.connect(local, timeout=20)) as conn, conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("BEGIN IMMEDIATE")
            return bind_inbox(home, domain, folder, explicit=explicit, db=conn)
    if _inbox_matches(db, domain, folder):
        return
    if not explicit:
        with SourceStore(home, readonly=True).connect() as src:
            require_empty_domain(src, domain)
    db.execute("CREATE TABLE IF NOT EXISTS inbox_roots(domain TEXT PRIMARY KEY, folder TEXT NOT NULL)")
    db.execute("INSERT INTO inbox_roots VALUES(?,?)", (domain, str(folder)))


def sync(home, domain, folder, stage, *, selection=None, confirm_moves=False, owner=True, check_batch=None):
    from .library_import import Inbox, check_domain
    identity(domain)
    selected = _selection(selection) if selection is not None else None
    if (selected or confirm_moves) and not stage:
        raise SourceError("invalid_arguments")
    if not folder.is_dir() or not (home/DB).is_file():
        raise SourceError("missing")
    check_domain(home,domain)
    inbox = Inbox(home,domain,folder.resolve(),None)
    bound = inbox_bound(home, domain, inbox.folder)
    with SourceStore(home,readonly=True).connect() as db:
        if stage and not intake.baseline(db,domain,"probe")["epoch"]:
            raise SourceError("inactive_plan")
        if not owner and not bound:
            require_empty_domain(db, domain)
    rows, pending = [], []
    by_hash, by_name, active, seen = {}, {}, {}, set()
    uncertain = set()
    total = 0
    with SourceStore(home,readonly=True).connect() as db:
        db.execute("BEGIN")
        paths = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='source_locations'").fetchone():
            paths = dict(db.execute("SELECT doc,path FROM source_locations WHERE domain=?",(domain,)))
        for doc,raw in db.execute("SELECT doc_id,event FROM heads WHERE source_id=? AND payload IS NOT NULL",(domain,)):
            event=json.loads(raw)
            active[doc]=event
            by_hash.setdefault(event["sha256"],[]).append(doc)
            record=intake.binding(db,domain,doc)
            name=paths.get(doc) or (record or {}).get("metadata",{}).get("file")
            if name:
                by_name.setdefault(name,[]).append(doc)
        for path,name in sorted(inbox.files()):
            named=by_name.get(name,[])
            try:
                data=intake.read_file(path)
            except (OSError, SourceError) as exc:
                if stage and not selected:
                    raise
                reason = str(exc) if isinstance(exc, SourceError) else "unreadable_file"
                rows.append(dict(file=name,state="unreadable",reason=reason))
                uncertain.update(named)
                seen.update(named)
                continue
            sha=intake.sha(data)
            exact=by_hash.get(sha,[])
            item=dict(file=name,sha256=sha,bytes=len(data))
            rows.append(item)
            if len(named)>1 or (exact and named and named[0] not in exact) or (len(exact)>1 and not named):
                uncertain.update(named)
                uncertain.update(exact)
                item.update(state="ambiguous")
                continue
            if exact:
                doc=(named or exact)[0]
                item.update(state="unchanged" if named else "moved",doc=doc)
                seen.add(doc)
                continue
            doc=named[0] if named else "file-"+intake.sha(name.encode())[:24]
            if not named and intake.head(db,domain,doc):
                uncertain.add(doc)
                item.update(state="ambiguous")
                continue
            record=intake.binding(db,domain,doc)
            item.update(state="changed" if named else "new",doc=doc)
            seen.add(doc)
            if stage and (not selected or name in selected):
                total+=len(data)
                if total>128*1024*1024 or len(pending)>=100:
                    raise SourceError("batch_too_large")
                meta=dict((record or {}).get("metadata",{}),record_key=doc,file=name)
                candidate=intake.candidate(db,domain,(record or {}).get("kind","note"),path,meta,data,inbox=True)
                pending.append((item,candidate))
    missing = sorted(set(active)-seen)
    if stage:
        counts=Counter(row["doc"] for row in rows if "doc" in row)
        if selected:
            # Always match names against the enumerated inbox, never open a client path.
            # Check the whole preview before either alias or queue writes.
            rows=[row for row in rows if row["file"] in selected]
            if selected != {row["file"]: row for row in rows}:
                raise SourceError("conflict")
            if sum(row["bytes"] for row in rows)>128*1024*1024:
                raise SourceError("batch_too_large")
            if (any(row["doc"] in uncertain or counts[row["doc"]] != 1 for row in rows)
                    or len({row["sha256"] for row in rows}) != len(rows)):
                raise SourceError("ambiguous_file")
        if any(item["state"]=="ambiguous" for item in rows) or any(counts[item["doc"]]>1 for item,_ in pending):
            raise SourceError("ambiguous_file")
        moves = {row["doc"]: row["file"] for row in rows
                 if row["state"] == "moved" and counts[row["doc"]] == 1}
        if moves and (confirm_moves is not True or (not owner and not selected)):
            raise SourceError("move_confirmation_required")
        for item, candidate in pending:
            item.update({key: candidate.report[key] for key in ("status", "impact", "reasons", "warnings")})
            quality = candidate.report.get("quality")
            if quality:
                item["quality"] = {k: quality[k] for k in ("status", "count", "covered")}
                if quality["ocr"]:
                    item["quality"]["ocr"] = quality["ocr"][:10]
        if check_batch:
            check_batch(rows, missing)
        if not bound and (moves or pending):
            bind_inbox(home, domain, inbox.folder, explicit=owner)
        if moves:
            with SourceStore(home).connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE IF NOT EXISTS source_locations(
                    domain TEXT, doc TEXT, path TEXT, PRIMARY KEY(domain,doc))""")
                db.execute("CREATE INDEX IF NOT EXISTS source_paths ON source_locations(domain,path)")
                intake.check_moves(db, domain, moves, active, paths)
                db.executemany("INSERT OR REPLACE INTO source_locations VALUES(?,?,?)",
                               ((domain, doc, name) for doc, name in moves.items()))
        if pending:
            batch=secrets.token_hex(16)
            with intake_queue.queue(home) as db:
                for item,candidate in pending:
                    existing=db.execute("""SELECT id,plan FROM candidates
                        WHERE state IN ('pending','approved') AND path=? AND report=?""",
                        (str(candidate.path),intake.canonical(candidate.report))).fetchone()
                    if existing:
                        item.update(id=existing[0],plan=existing[1])
                    else:
                        result=intake_queue._insert(db,batch,candidate)
                        item.update(id=result["id"],plan=result["plan"])
    return dict(items=rows,missing=missing)


def configure(commands):
    cli=commands.add_parser("vault",help="offline library transfer and incremental folder review")
    actions=cli.add_subparsers(dest="action",required=True)
    for name in ("backup","verify","restore","sync"):
        cmd=actions.add_parser(name)
        cmd.add_argument("folder",type=Path)
        if name=="sync":
            cmd.add_argument("--domain",required=True)
            cmd.add_argument("--stage",action="store_true")
            cmd.add_argument("--confirm-moves", action="store_true",
                             help="with --stage, apply reviewed path changes in this folder")


def dispatch(home,args):
    if args.action=="sync":
        return sync(home,args.domain,args.folder,args.stage,confirm_moves=args.confirm_moves)
    return transfer(home,args.action,args.folder)
