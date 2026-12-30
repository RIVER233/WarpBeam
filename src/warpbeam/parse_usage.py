"""Local cumulative limits for a single library. Reservations are not provider invoices."""
import re
import time

from .contracts import SourceError
from .store import SourceStore


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS parser_limits(
        provider TEXT PRIMARY KEY, jobs INTEGER NOT NULL, pages INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS parser_usage(
        ticket TEXT PRIMARY KEY, provider TEXT, domain TEXT, sha TEXT, config TEXT,
        pages INTEGER, purpose TEXT, started INTEGER, phase TEXT,
        batch TEXT, uploads INTEGER DEFAULT 0, polls INTEGER DEFAULT 0,
        hits INTEGER DEFAULT 0, error TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS parser_usage_provider ON parser_usage(provider)")


def set_limits(home, provider, jobs, pages, *, lower_only=False):
    if any(type(n) is not int or not 0 <= n <= 10**9 for n in (jobs, pages)):
        raise SourceError("invalid_budget")
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        install(db)
        if lower_only:
            old = db.execute("SELECT jobs,pages FROM parser_limits WHERE provider=?", (provider,)).fetchone()
            if old and (jobs > old[0] or pages > old[1]):
                raise SourceError("denied")
        db.execute("INSERT OR REPLACE INTO parser_limits VALUES(?,?,?)", (provider, jobs, pages))
        return stats(db, provider)


def stats(db, provider):
    install(db)
    limit = db.execute("SELECT jobs,pages FROM parser_limits WHERE provider=?", (provider,)).fetchone()
    jobs, pages, uploads, polls, hits, completed, probes, reused, rejected, released = db.execute("""
        SELECT count(*),sum(pages),sum(uploads),sum(polls),sum(hits),sum(phase='ready'),
               sum(purpose='probe'),sum(pages*hits),sum(phase='rejected'),sum(CASE WHEN phase='rejected' THEN pages ELSE 0 END) FROM parser_usage WHERE provider=?""",
        (provider,)).fetchone()
    jobs -= rejected or 0
    pages = (pages or 0) - (released or 0)
    return dict(rejected=rejected or 0, provider=provider, job_limit=limit[0] if limit else None,
                page_limit=limit[1] if limit else None, reserved_jobs=jobs, reserved_pages=pages or 0,
                upload_attempts=uploads or 0, polls=polls or 0, cache_hits=hits or 0, reused_pages=reused or 0,
                completed=completed or 0, unresolved=jobs-(completed or 0), probes=probes or 0,
                jobs_left=max(0,limit[0]-jobs) if limit else None,
                pages_left=max(0,limit[1]-(pages or 0)) if limit else None)


def reserve(db, provider, scope, ticket, pages, purpose="document"):
    if type(pages) is not int or pages <= 0:
        raise SourceError("invalid_page_count")
    usage = stats(db, provider)
    if usage["jobs_left"] is not None and (not usage["jobs_left"] or pages > usage["pages_left"]):
        raise SourceError("parser_budget_exceeded")
    db.execute("""INSERT INTO parser_usage(ticket,provider,domain,sha,config,pages,purpose,started,phase)
        VALUES(?,?,?,?,?,?,?,?,?)""", (ticket, provider, *scope, pages, purpose, int(time.time()), "reserved"))


def ready(db, ticket):
    db.execute("UPDATE parser_usage SET phase='ready',error=NULL WHERE ticket=?", (ticket,))


def checkpoint(home, ticket):
    def record(phase, batch=None, archive=None):
        if batch is not None and (not isinstance(batch, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,180}", batch)):
            raise SourceError("invalid_batch_id")
        with SourceStore(home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if phase == "uploading":
                updated = db.execute("""UPDATE parser_usage SET uploads=1,phase=?,batch=?
                    WHERE ticket=? AND uploads=0 AND phase='reserved'""", (phase, batch, ticket))
            else:
                updated = db.execute("""UPDATE parser_usage SET phase=?,polls=polls+?,
                    batch=coalesce(?,batch) WHERE ticket=? AND phase NOT IN ('ready','rejected')""",
                    (phase, int(phase=="polling"), batch, ticket))
            if not updated.rowcount:
                raise SourceError("conflict")
            if archive is not None or phase == "rejected":
                purpose, = db.execute("SELECT purpose FROM parser_usage WHERE ticket=?", (ticket,)).fetchone()
                if purpose == "probe":
                    return
                if phase == "rejected":
                    db.execute("DELETE FROM external_parse_cache WHERE ticket=? AND digest IS NULL", (ticket,))
                    return
                from . import parse_results, intake
                if len(archive) > parse_results.LIMIT:
                    raise SourceError("result_too_large")
                saved = db.execute("""UPDATE external_parse_cache SET result=?
                    WHERE ticket=? AND digest IS NULL AND result IS NULL""",
                    (intake.sha(archive).encode() + archive, ticket))
                if not saved.rowcount:
                    raise SourceError("conflict")
    return record


def pending(db, scope):
    install(db)
    row = db.execute("""SELECT u.ticket,u.batch,c.result FROM parser_usage u JOIN external_parse_cache c
        ON c.ticket=u.ticket AND c.domain=u.domain AND c.sha=u.sha AND c.config=u.config
        WHERE c.domain=? AND c.sha=? AND c.config=? AND c.digest IS NULL
        AND u.provider='mineru' AND u.phase NOT IN ('ready','rejected') AND u.uploads=1 AND u.batch IS NOT NULL""", scope).fetchone()
    if not row:
        raise SourceError("no_resumable_job")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,180}",row[1]):
        raise SourceError("invalid_batch_id")
    if row[2] is None:
        return row
    from . import intake
    blob = row[2]
    if not isinstance(blob, bytes) or intake.sha(blob[64:]).encode() != blob[:64]:
        raise SourceError("cache_corrupt")
    return row[0], row[1], blob[64:]


def inventory(home, provider):
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        result = stats(db, provider)
        result["documents"], result["source_bytes"], result["unique_files"] = db.execute("""
            SELECT count(*),coalesce(sum(length(payload)),0),count(DISTINCT json_extract(event,'$.sha256'))
            FROM heads WHERE payload IS NOT NULL""").fetchone()
        resume = "0"
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='external_parse_cache'").fetchone():
            resume = """batch IS NOT NULL AND phase NOT IN ('ready','rejected') AND EXISTS(
                SELECT 1 FROM external_parse_cache c WHERE c.ticket=parser_usage.ticket AND c.digest IS NULL)"""
            result["cache_entries"], result["cache_bytes"] = db.execute(
                "SELECT count(*),coalesce(sum(length(result)),0) FROM external_parse_cache WHERE digest IS NOT NULL"
            ).fetchone()
        else:
            result.update(cache_entries=0, cache_bytes=0)
        result["recent"] = [dict(purpose=a, pages=b, phase=c, resumable=bool(d), started=e)
                            for a,b,c,d,e in db.execute(f"""SELECT purpose,pages,phase,
                            {resume},started FROM parser_usage
                            WHERE provider=? ORDER BY started DESC,rowid DESC LIMIT 20""",(provider,))]
        return result


def configure(commands):
    config = commands.add_parser("parser-config", help="owner parser configuration, no uploads")
    config.add_argument("provider", choices=("builtin", "mineru", "docling", "mistral_ocr"))
    config.add_argument("--base-url")
    config.add_argument("--mode")
    config.add_argument("--language")
    keys = config.add_mutually_exclusive_group()
    keys.add_argument("--key-stdin", action="store_true", help="read one secret from a private pipe")
    keys.add_argument("--clear-key", action="store_true")
    keys.add_argument("--windows-credential", action="store_true")
    cli = commands.add_parser("quota", help="local owner parser budget and cache")
    cli.add_argument("--provider", choices=["mineru","docling","mistral_ocr"], default="mineru")
    actions = cli.add_subparsers(dest="action", required=True)
    actions.add_parser("status")
    limits = actions.add_parser("set")
    for arg in ("jobs","pages"):
        limits.add_argument("--"+arg, type=int, required=True)
    for mode in ("prepare","resume","cached","apply","local","rollback","inspect"):
        task = actions.add_parser(mode)
        task.add_argument("--domain", required=True)
        task.add_argument("--doc", required=True)
        task.add_argument("--revision", type=int, required=True)
        task.add_argument("--sha256", required=True)
        if mode in ("prepare","resume"):
            task.add_argument("--max-pages", type=int, required=True)
        if mode == "local":
            origin = task.add_mutually_exclusive_group(required=True)
            origin.add_argument("--ocr", choices=("eng", "chi_sim", "chi_sim+eng"))
            origin.add_argument("--result-file")
            task.add_argument("--apply-digest", help="apply only if this preview digest still matches")
        if mode == "rollback":
            task.add_argument("--parse-id", required=True)
        if mode == "prepare":
            task.add_argument("--destination", help="exact approved service URL, required outside MinerU")
            task.add_argument("--confirm-upload", action="store_true", required=True)
        if mode == "apply":
            task.add_argument("--result-sha256", required=True)


def configure_parser(home, args):
    import sys
    from . import services_config as services
    patch = {k: v for k, v in vars(args).items()
             if k in ("provider", "base_url", "mode", "language") and v is not None}
    if args.key_stdin:
        if sys.stdin.isatty() or args.provider == "builtin":
            raise SourceError("invalid_arguments")
        key = sys.stdin.buffer.read(8193).strip()
        if not key or len(key) > 8192 or not all(32 < b < 127 for b in key):
            raise SourceError("invalid_arguments")
        patch["api_key"] = key.decode("ascii")
    if args.windows_credential:
        patch["credential"] = "windows"
    patch["clear_api_key"] = args.clear_key
    saved = services.save_parser_config(home, patch)["parser"]
    return dict(provider=saved["provider"], configured=bool(saved.get("credential") or saved["has_api_key"]),
                auto_on_import=False)


def _local(lib, args, request):
    import base64
    from pathlib import Path
    from . import parse_results, parse_session

    if args.action == "inspect":
        with lib.store.connect() as db:
            db.execute("BEGIN")
            _, _, data = lib.parsing.source(db, request)
            info = parse_session.meta(db, lib.domain, args.doc)
            indexed = parse_session.indexed(db, lib.domain, args.doc, args.revision)
        quality = info.get("quality")
        if not info:
            from .document_quality import inspect_pdf
            try:
                _, quality = inspect_pdf(data)
            except SourceError as exc:
                if str(exc) != "pdf_unavailable":
                    raise
        return dict(parse_id=info.get("id"), provider=info.get("provider"), indexed=indexed, quality=quality)
    if args.action == "rollback":
        return lib.parsing.finish(dict(request, action="rollback_parse", id=args.parse_id))
    if args.result_file:
        with Path(args.result_file).open("rb") as f:
            data = f.read(parse_results.LIMIT + 1)
        if len(data) > parse_results.LIMIT:
            raise SourceError("result_too_large")
        request.update(mode="import", content=base64.b64encode(data).decode("ascii"))
    else:
        request.update(mode="ocr", language=args.ocr)
    preview = lib.parsing.preview(request)
    digest = preview["result_sha256"]
    if args.apply_digest is None:
        return dict(digest=digest, quality=preview["quality"], changes=preview["changes"])
    if args.apply_digest != digest:
        raise SourceError("conflict")
    return lib.parsing.finish(dict(request, action="apply_parse", ticket=preview["ticket"]))


def dispatch(home, args):
    if args.action == "status":
        return inventory(home, args.provider)
    if args.action == "set":
        return set_limits(home, args.provider, args.jobs, args.pages)
    from .library import Library
    from . import services_config
    lib = Library(home, args.domain, None, home)
    if args.action in ("local", "rollback", "inspect"):
        return _local(lib, args, dict(doc=args.doc, rev=args.revision, sha256=args.sha256))
    if args.provider != services_config.load_config(home)["parser"]["provider"]:
        raise SourceError("conflict")
    p = dict(doc=args.doc, rev=args.revision, sha256=args.sha256, mode="cached", provider=args.provider)
    mode = {"prepare":"once","resume":"resume"}.get(args.action)
    if mode:
        destination = getattr(args, "destination", None)
        if args.provider == "mineru":
            destination = destination or "https://mineru.net"
        elif not destination or mode == "resume":
            raise SourceError("confirmation_required")
        p.update(mode="external", destination=destination, max_pages=args.max_pages,
                 confirm_file=mode=="resume" or args.confirm_upload)
    preview = lib.parsing.preview(p, owner_mode=mode)
    if args.action == "apply":
        if args.result_sha256 != preview["result_sha256"]:
            raise SourceError("conflict")
        return lib.parsing.finish(dict(p, action="apply_parse", ticket=preview["ticket"]))
    return {k:preview[k] for k in ("provider","version","cache_hit","result_sha256","before","after","quality")}
