"""One owner preview per session, one reversible projection per document."""
import base64
import json
import secrets

from . import (candidates, document_quality as quality, ingestion, intake, parse_cache, parse_results,
               parser_adapter, parse_usage, passage_index, retrieval, services_config as services, text_projection)
from .contracts import Event, SourceError, identity


def meta(db, domain, key):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='parse_history'").fetchone():
        row = db.execute("SELECT current FROM parse_history WHERE domain=? AND doc_id=?", (domain,key)).fetchone()
        if row:
            return json.loads(row[0])
    return {}


def indexed(db, domain, key, rev):
    return retrieval.initialized(db) and db.execute(
        "SELECT 1 FROM indexed WHERE domain=? AND doc_id=? AND revision=?",
        (domain, key, rev)).fetchone() is not None


def snapshot(db, domain, key, rev):
    # A source-only PDF has no projection. A pending OCR scan has an empty one.
    if not indexed(db, domain, key, rev):
        return dict(parts=[], media={}, md="", provider="", meta={}, indexed=False)
    attrs = retrieval.read_assets(db, domain, key, rev)
    parts = [dict(text=text, page=page, chunk_id=chunk, **attrs.get(i, {}))
             for i, text, page, chunk in db.execute(
                 "SELECT ordinal,body,page,chunk_id FROM passages WHERE domain=? AND doc_id=? AND revision=? ORDER BY ordinal",
                 (domain, key, rev))]
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    media, md, provider = {}, "", ""
    if "parsed_media" in tables:
        media = {name:(mime,base64.b64encode(data).decode()) for name,mime,data in db.execute(
            "SELECT media_key,media_type,data FROM parsed_media WHERE domain=? AND doc_id=? AND revision=?",
            (domain,key,rev))}
    if "parsed_documents" in tables:
        provider, md = db.execute("SELECT provider,markdown FROM parsed_documents WHERE domain=? AND doc_id=? AND revision=?",
                                  (domain,key,rev)).fetchone() or ("","")
    projection = text_projection.load(db, (domain, key, rev), [ingestion.Passage(**p) for p in parts])
    return dict(parts=parts, media=media, md=md, provider=provider, meta=meta(db,domain,key), indexed=True,
                representation=projection.snapshot() if projection is not None else None)


def _parse(parsed, payload, count, *, runs=None):
    parse_results.validate(parsed, count)
    if parsed.get("blocks"):
        passages = ingestion.extract_from_structured_blocks(parsed["blocks"], payload, runs=runs)
    else:
        passages = ingestion.extract_from_markdown_pages(parsed["pages"], payload)
    if any(ingestion.garbled(p.text) for p in passages):
        raise SourceError("invalid_glyph")
    return passages


class ParseSession:
    def __init__(self, lib):
        self.lib = lib
        self.draft = self.verified = None

    def probe(self, p):
        cfg = services.load_config(self.lib.home)["parser"]
        if p.get("confirm_sample") is not True or p.get("destination") != services.destination(cfg):
            raise SourceError("confirmation_required")
        self.verified = None
        data = quality.sample()
        ticket = secrets.token_hex(16)
        scope = parse_cache.scope(self.lib.domain, intake.sha(data), cfg)
        with self.lib.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            parse_usage.reserve(db, cfg["provider"], scope, ticket, 1, "probe")
        request = dict(cfg, _checkpoint=parse_usage.checkpoint(self.lib.home, ticket))
        parsed = services.parse_pdf_external("warpbeam-check.pdf", data, request)
        parts = _parse(parsed if isinstance(parsed,dict) else dict(pages=parsed), data, 1)
        if "7319" not in "".join(chunk.text for chunk in parts):
            raise SourceError("sample_mismatch")
        with self.lib.store.connect() as db:
            parse_usage.ready(db, ticket)
        self.verified = (cfg, secrets.token_hex(16))
        return dict(probe=self.verified[1], destination=services.destination(cfg), provider=cfg["provider"])

    def source(self, db, p):
        row = db.execute("SELECT revision,event,payload FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
                         (self.lib.domain,identity(p["doc"]))).fetchone()
        if not row:
            raise SourceError("conflict")
        rev, raw, payload = row
        event = Event.parse(json.loads(raw))
        if event.media_type != quality.PDF:
            raise SourceError("unsupported_media")
        if (p.get("rev"), p.get("sha256")) != (rev, event.sha256) or intake.sha(payload) != event.sha256:
            raise SourceError("conflict")
        return event, raw, payload

    def original(self, p):
        with self.lib.store.connect() as db:
            _, _, data = self.source(db, p)
        for pg, raw in ingestion.pages(quality.PDF, data):
            if pg == p.get("page"):
                return dict(text=raw)
        raise SourceError("invalid_page")

    def cache(self, p):
        cfg = services.load_config(self.lib.home)["parser"]
        with self.lib.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            event, _, _ = self.source(db, p)
            scope = parse_cache.scope(self.lib.domain, event.sha256, cfg)
            if p["action"] == "forget_parse_cache":
                if p.get("confirm_forget") is not True:
                    raise SourceError("confirmation_required")
                parse_cache.forget(db, scope, p.get("ticket"))
            return parse_cache.status(db, scope)

    def preview(self, p, *, owner_mode=None):
        confirmed, self.lib.inbox.confirmed_runs = self.lib.inbox.confirmed_runs, None
        domain, key = self.lib.domain, identity(p["doc"])
        mode = p.get("mode")
        if mode == "external":
            cfg = services.load_config(self.lib.home)["parser"]
            if owner_mode in ("once", "resume"):
                if (cfg["provider"] not in ("mineru", "docling", "mistral_ocr")
                        or (cfg["provider"] == "mineru" and services.destination(cfg) != "https://mineru.net")
                        or (cfg["provider"] != "mineru" and owner_mode == "resume")
                        or p.get("confirm_file") is not True or type(p.get("max_pages")) is not int):
                    raise SourceError("confirmation_required")
            elif p.get("confirm_file") is not True or not self.verified or self.verified != (cfg,p.get("probe")):
                raise SourceError("confirmation_required")
            if p.get("destination") != services.destination(cfg):
                raise SourceError("confirmation_required")
        elif mode == "cached":
            cfg = services.load_config(self.lib.home)["parser"]
        elif mode in ("ocr","import"):
            cfg = dict(provider=mode, language=p.get("language","chi_sim+eng") if mode=="ocr" else "")
        else:
            raise SourceError("invalid_arguments")
        job = secrets.token_hex(16)
        cached = remote = archive = None
        with self.lib.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            event, raw, data = self.source(db, p)
            count = parser_adapter.pdf_page_count(data)
            native = (intake.binding(db, domain, key) or {}).get("quality", {})
            limited = any("parse_limit" in page["flags"] for page in native.get("pages", ()))
            if mode in ("external", "cached"):
                if p.get("provider", cfg["provider"]) != cfg["provider"]:
                    raise SourceError("conflict")
                scope = parse_cache.scope(domain, event.sha256, cfg)
                if owner_mode and count > p["max_pages"]:
                    raise SourceError("parser_budget_exceeded")
                if owner_mode == "resume":
                    parse_cache._install(db)
                    job, remote, archive = parse_usage.pending(db, scope)
                else:
                    cached = parse_cache.reserve(db, scope, job, mode == "cached")
                    if cached is None:
                        if owner_mode and parse_usage.stats(db, cfg["provider"])["job_limit"] is None:
                            raise SourceError("parser_budget_required")
                        parse_usage.reserve(db, cfg["provider"], scope, job, count)
            db.execute("""CREATE TABLE IF NOT EXISTS parser_requests (
                domain TEXT, doc_id TEXT, job TEXT NOT NULL, PRIMARY KEY(domain,doc_id))""")
            db.execute("INSERT OR REPLACE INTO parser_requests VALUES(?,?,?)", (domain,key,job))
            before = []
            if indexed(db, domain, key, event.revision):
                prior = text_projection.load_text(db, (domain,key,event.revision), event.sha256)
                if prior:
                    before = [(pg, text) for _, pg, kind, text in prior[1].blocks if text and kind != "separator"]
                else:
                    before = db.execute("SELECT page,body FROM passages WHERE domain=? AND doc_id=? ORDER BY ordinal",
                                        (domain,key)).fetchall()
        if cached is not None:
            parsed = cached
        elif archive is not None:
            parsed = parse_results.load(archive, event.sha256, count, online=True, source=data)
        elif mode == "external":
            request = dict(cfg, _checkpoint=parse_usage.checkpoint(self.lib.home, job), _resume_batch=remote)
            parsed = services.parse_pdf_external("document.pdf", data, request)
        elif mode == "ocr":
            parsed = quality.local_ocr(data, cfg["language"])
        else:
            if len(p["content"]) > parse_results.LIMIT*4//3:
                raise SourceError("result_too_large")
            parsed = parse_results.load(base64.b64decode(p["content"],validate=True), event.sha256, count)
        if not isinstance(parsed, dict):
            parsed = dict(pages=parsed)
        runs = confirmed[3] if confirmed and confirmed[:3] == (key, event.revision, event.sha256) else None
        # Do not retry a failed native extraction merely to guess coordinates.
        parts = _parse(parsed, None if limited else data, count, runs=runs)
        if mode == "import":
            cfg["mode"] = parsed["version"]
        version = parsed.get("version") or ("api-v4" if cfg["provider"]=="mineru" else cfg.get("mode") or "unknown")
        info = dict(provider=cfg["provider"], version=version, config_sha256=quality.digest(cfg),
                    quality=quality.summarize(count, parts), id=job)
        for pg in parsed.get("uncertain", []):
            info["quality"]["pages"][pg-1]["flags"].append("low_confidence")
        after = [(pg, text) for _, pg, kind, text in parts.blocks if text and kind != "separator"]
        def summary(rows):
            out = {}
            for pg, body in rows:
                out.setdefault(pg, []).append(body)
            return {pg:"\n\n".join(items) for pg, items in out.items()}
        old, new = summary(before), summary(after)
        changes = [dict(page=pg,before=old.get(pg,""),after=new.get(pg,""))
                   for pg in sorted(set(old)|set(new)) if old.get(pg)!=new.get(pg)]
        if mode in ("external", "cached"):
            blob = parse_cache.encode(parsed)
            info["result_sha256"] = intake.sha(blob)
        if mode == "external" and cached is None:
            with self.lib.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self.source(db, p)
                parse_cache.complete(db, scope, job, blob)
        info["cache_hit"] = cached is not None
        if mode in ("ocr", "import"):
            info["result_sha256"] = intake.sha(parse_cache.encode(parsed))
        parts.recipe.update({k: info[k] for k in ("provider", "version", "config_sha256", "result_sha256")})
        parts.recipe["pages"] = count
        covered = {p.page for p in parts}
        parts.recipe["missing_pages"] = [pg for pg in range(1, count+1) if pg not in covered]
        self.draft = (event,raw,job,info,parts,parsed.get("media") or {})
        return dict(ticket=job, changes=changes, before=len(before), after=len(after), **info)

    def finish(self, p):
        key, domain = identity(p["doc"]), self.lib.domain
        draft = self.draft
        rollback = p["action"] == "rollback_parse"
        if not rollback:
            if not draft or p.get("ticket") != draft[2] or key != draft[0].doc_id:
                raise SourceError("conflict")
            self.draft = None
            if p["action"] == "cancel_parse":
                return dict(cancelled=True)
        with self.lib.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            event, raw, _ = self.source(db,p)
            rev = event.revision
            if rollback:
                current = meta(db,domain,key)
                if not current or current["id"] != p.get("id"):
                    raise SourceError("conflict")
                record = db.execute("SELECT previous FROM parse_history WHERE domain=? AND doc_id=?",
                                    (domain,key)).fetchone()
                prior = json.loads(record[0])
                parts = [ingestion.Passage(**item) for item in prior["parts"]]
                if prior.get("representation") is not None:
                    parts = text_projection.Extraction.restore(parts, prior["representation"])
                media = {k:(mime,base64.b64decode(v)) for k,(mime,v) in prior["media"].items()}
                provider, markdown, info = prior["provider"], prior["md"], prior["meta"]
                if info:
                    info["id"] = secrets.token_hex(16)
            else:
                expected, original, job, info, parts, media = draft
                current = db.execute("SELECT job FROM parser_requests WHERE domain=? AND doc_id=?", (domain,key)).fetchone()
                if event != expected or raw != original or current != (job,):
                    raise SourceError("conflict")
                prior = meta(db,domain,key)
                if (info.get("result_sha256") and info["result_sha256"] == prior.get("result_sha256")
                        and info["config_sha256"] == prior.get("config_sha256")):
                    db.execute("DELETE FROM parser_requests WHERE domain=? AND doc_id=?", (domain,key))
                    return dict(doc_id=key, provider=info["provider"], passages=len(parts), images=len(media),
                                pages=len({part.page for part in parts}), unchanged=True,
                                assets=sum(part.asset_type!="text" for part in parts))
                provider = info["provider"]
                markdown = "\n\n".join(f"<!-- page:{page} -->\n{text}"
                                        for _, page, kind, text in parts.blocks
                                        if text and kind != "separator")
            db.execute("DELETE FROM parser_requests WHERE domain=? AND doc_id=?", (domain,key))
            previous = snapshot(db,domain,key,rev) if info else None
            passage_index.invalidate(db,domain,key,parts)
            retrieval.clear_index(db,(domain,key))
            reindex = not rollback or prior.get("indexed")
            if reindex is None:
                # Older snapshots omitted the flag. A managed empty PDF has
                # a confirmed empty projection. A source-only PDF has none.
                binding = intake.binding(db, domain, key) or {}
                reindex = bool(parts or info or binding.get("projection") == intake.projection_digest(()))
            if reindex:
                retrieval.write_index(db,event,parts)
            if info:
                db.execute("""CREATE TABLE IF NOT EXISTS parse_history (
                    domain TEXT, doc_id TEXT, current TEXT, previous TEXT, PRIMARY KEY(domain,doc_id))""")
                db.execute("INSERT INTO parse_history VALUES(?,?,?,?)",
                           (domain,key,json.dumps(info),json.dumps(previous,ensure_ascii=False)))
            if provider:
                db.execute("""CREATE TABLE IF NOT EXISTS parsed_documents (
                    domain TEXT, doc_id TEXT, revision INTEGER, sha256 TEXT, provider TEXT, markdown TEXT,
                    PRIMARY KEY(domain,doc_id))""")
                db.execute("INSERT INTO parsed_documents VALUES(?,?,?,?,?,?)",
                           (domain,key,rev,event.sha256,provider,markdown))
            if media:
                db.execute("""CREATE TABLE IF NOT EXISTS parsed_media (
                    domain TEXT, doc_id TEXT, revision INTEGER, media_key TEXT, media_type TEXT, data BLOB,
                    PRIMARY KEY(domain,doc_id,revision,media_key))""")
                db.executemany("INSERT INTO parsed_media VALUES(?,?,?,?,?,?)",
                               ((domain,key,rev,name,mime,blob) for name,(mime,blob) in media.items()))
            # Leave removed documents visible to sync so it also drops their old signals.
            if reindex and db.execute("SELECT 1 FROM sqlite_master WHERE name='candidate_docs'").fetchone():
                db.execute("DELETE FROM candidate_docs WHERE domain=? AND doc_id=?", (domain,key))
            candidates.sync_locked(db,domain)
        return dict(doc_id=key, provider=provider, passages=len(parts), images=len(media),
                    pages=len({part.page for part in parts}), assets=sum(part.asset_type!="text" for part in parts))
