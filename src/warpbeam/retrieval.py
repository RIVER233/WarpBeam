"""SQLite FTS5 projection. All operations use the caller's transaction."""
import hashlib
import json
import re
from itertools import groupby

from . import hybrid, text_projection
from .contracts import identity, SourceError
from .contracts.evidence import Reference, resolution
from .ingestion import MAX_CHUNKS, chunk_digest, terms

_DOMAIN_TABLE_RE = re.compile(r"^fts_d_[0-9a-f]{16}$")


def _domain_table(domain):
    return "fts_d_" + hashlib.sha256(domain.encode("utf-8")).hexdigest()[:16]


def _has_domain_meta(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='domain_meta'").fetchone() is not None


def _ensure_domain_fts(db, domain):
    db.execute("""CREATE TABLE IF NOT EXISTS domain_meta (
        domain TEXT PRIMARY KEY, table_name TEXT NOT NULL UNIQUE,
        generation INTEGER NOT NULL, doc_count INTEGER NOT NULL
    ) WITHOUT ROWID""")
    row = db.execute("SELECT table_name FROM domain_meta WHERE domain=?", (domain,)).fetchone()
    if row and _DOMAIN_TABLE_RE.fullmatch(row[0]):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (row[0],)).fetchone():
            return row[0]
    tbl = _domain_table(domain)
    db.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS {tbl} USING fts5(tokens)")
    # Always purge any residual rows before backfilling so orphaned tables never poison BM25 IDF.
    db.execute(f"DELETE FROM {tbl}")
    existing = db.execute("SELECT count(*) FROM indexed WHERE domain=?", (domain,)).fetchone()[0]
    if existing:
        db.execute(f"""INSERT INTO {tbl}(rowid, tokens)
            SELECT p.rowid, p.tokens FROM passages p
            JOIN heads h ON p.domain=h.source_id AND p.doc_id=h.doc_id AND p.revision=h.revision
            WHERE p.domain=? AND h.payload IS NOT NULL""", (domain,))
    db.execute("""INSERT INTO domain_meta VALUES(?,?,1,?)
        ON CONFLICT(domain) DO UPDATE SET table_name=excluded.table_name,
        generation=domain_meta.generation+1, doc_count=excluded.doc_count""",
               (domain, tbl, existing))
    return tbl


def _sync_connection_cache(db):
    """Invalidate per-connection caches whenever SQLite PRAGMA data_version advances."""
    dv = db.execute("PRAGMA data_version").fetchone()[0]
    if getattr(db, "wb_data_version", None) != dv:
        if hasattr(db, "wb_snapshot_cache"):
            db.wb_snapshot_cache.clear()
            db.wb_text = db.wb_read_bounds = None
        if hasattr(db, "wb_domain_fts_cache"):
            db.wb_domain_fts_cache.clear()
        if hasattr(db, "wb_scoped_key"):
            db.wb_scoped_key = None
        # Only retain a candidate for document-level comparison. Nothing in
        # this set is readable until authorization and per-document validation.
        binding = getattr(db, "wb_projection", None)
        if binding is not None:
            scope, work = binding
            old = work if "lex" in work else work.get("previous", {})
            db.wb_projection = (scope, {"previous": old}) if old else None
        db.wb_data_version = dv
    return dv


def _domain_fts_ready(db, domain):
    """Return verified per-domain FTS5 table name for unrestricted reads, '' if empty, None to fallback."""
    if _restricted(db):
        return None
    dcache = getattr(db, "wb_domain_fts_cache", None)
    dv = _sync_connection_cache(db) if dcache is not None else None
    if dcache is not None and (dv, domain) in dcache:
        return dcache[(dv, domain)]

    def _finish(result):
        if dcache is not None:
            if len(dcache) >= 64:
                dcache.clear()
            dcache[(dv, domain)] = result
        return result

    if not _has_domain_meta(db):
        return _finish(None)
    row = db.execute("SELECT table_name, doc_count FROM domain_meta WHERE domain=?", (domain,)).fetchone()
    actual_docs = db.execute("SELECT count(*) FROM indexed WHERE domain=?", (domain,)).fetchone()[0]
    if not row:
        return _finish("" if actual_docs == 0 else None)
    tbl, count = row
    # Guard against mixed-version writers or partial corruption: counts must agree with indexed.
    if count != actual_docs:
        return _finish(None)
    if actual_docs == 0:
        return _finish("")
    if not _DOMAIN_TABLE_RE.fullmatch(tbl):
        return _finish(None)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone():
        return _finish(None)
    return _finish(tbl)


def initialized(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='indexed'").fetchone() is not None


def _ranges(db):
    # Old homes stay readable without writing a migration.
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='passage_ranges'").fetchone()


def _restricted(db):
    return db.execute("SELECT 1 FROM sqlite_temp_master WHERE type='table' AND name='permitted'").fetchone()


def _range(db, key, revision):
    if _ranges(db):
        return db.execute("""SELECT first_id,last_id FROM passage_ranges
            WHERE domain=? AND doc_id=? AND revision=?""", (*key, revision)).fetchone()


def _complete(db, key, revision, digest, bounds):
    """Check ordered projection coverage, with or without a contiguous row hint."""
    if bounds:
        if not 1 <= bounds[1] - bounds[0] + 1 <= MAX_CHUNKS:
            return False
        rows = db.execute("""SELECT chunk_id,ordinal,rowid FROM passages WHERE rowid BETWEEN ? AND ?
            AND domain=? AND doc_id=? AND revision=? ORDER BY rowid""", (*bounds, *key, revision)).fetchall()
        if len(rows) != bounds[1]-bounds[0]+1 or any(
                ordinal != i or slot != bounds[0]+i for i, (_, ordinal, slot) in enumerate(rows)):
            return False
    else:
        rows = db.execute("""SELECT chunk_id FROM passages WHERE domain=? AND doc_id=?
            AND revision=? ORDER BY ordinal""", (*key, revision))
    return hashlib.sha256("".join(r[0] for r in rows).encode()).hexdigest() == digest


def clear_index(db, key):
    """Replace a source or its approved representation, including derived media."""
    text_projection.clear(db, key)
    for table in ("parsed_documents", "parsed_media", "parse_history"):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
            db.execute(f"DELETE FROM {table} WHERE domain=? AND doc_id=?", key)
    _clear_windows(db, key)


def _clear_windows(db, key):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_vectors_v1'").fetchone():
        db.execute("DELETE FROM document_vectors_v1 WHERE domain=? AND doc_id=?", key)
    if not initialized(db):
        return
    head = db.execute("SELECT revision,digest FROM indexed WHERE domain=? AND doc_id=?", key).fetchone()
    bounds = _range(db, key, head[0]) if head else None
    domain_tbl = None
    if _has_domain_meta(db):
        row = db.execute("SELECT table_name FROM domain_meta WHERE domain=?", (key[0],)).fetchone()
        if row and _DOMAIN_TABLE_RE.fullmatch(row[0]):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (row[0],)).fetchone():
                domain_tbl = row[0]
    if bounds and _complete(db, key, *head, bounds):
        if domain_tbl:
            rids = [r[0] for r in db.execute(
                """SELECT rowid FROM passages WHERE rowid BETWEEN ? AND ?
                   AND domain=? AND doc_id=? AND revision=?""", (*bounds, *key, head[0]))]
            db.executemany(f"DELETE FROM {domain_tbl} WHERE rowid=?", ((rid,) for rid in rids))
        db.execute("""DELETE FROM passages WHERE rowid BETWEEN ? AND ?
            AND domain=? AND doc_id=? AND revision=?""", (*bounds, *key, head[0]))
    else:
        if domain_tbl:
            rids = [r[0] for r in db.execute(
                "SELECT rowid FROM passages WHERE domain=? AND doc_id=?", key)]
            db.executemany(f"DELETE FROM {domain_tbl} WHERE rowid=?", ((rid,) for rid in rids))
        db.execute("DELETE FROM passages WHERE domain=? AND doc_id=?", key)
    if _ranges(db):
        db.execute("DELETE FROM passage_ranges WHERE domain=? AND doc_id=?", key)
    for extra_tbl in ("passage_assets", "parsed_media_links"):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (extra_tbl,)).fetchone():
            db.execute(f"DELETE FROM {extra_tbl} WHERE domain=? AND doc_id=?", key)
    deleted = db.execute("DELETE FROM indexed WHERE domain=? AND doc_id=?", key).rowcount
    if domain_tbl:
        db.execute("UPDATE domain_meta SET generation=generation+1, doc_count=MAX(0, doc_count-?) WHERE domain=?",
                   (deleted, key[0]))


def projection_digest(passages):
    return hashlib.sha256("".join(p.chunk_id for p in passages).encode()).hexdigest()


def write_index(db, event, passages):
    digest = _write_windows(db, event, passages)
    text_projection.save(db, (event.source_id, event.doc_id, event.revision), event.sha256,
                         passages, digest)


def rebuild_windows(db, event):
    """Refresh only the compatibility FTS projection under the caller's writer lock."""
    key = event.source_id, event.doc_id, event.revision
    head = db.execute("SELECT event FROM heads WHERE source_id=? AND doc_id=?", key[:2]).fetchone()
    if not db.in_transaction or not head or head[0] != event.canonical():
        raise SourceError("conflict")
    passages = text_projection.load(db, key, assets=read_assets(db, *key))
    if passages is None:
        raise SourceError("unresolved")
    # Refuse incomplete row sets: deleting only surviving rowids could leave
    # an orphan in the domain FTS table and bias the ranking statistics.
    if not _complete(db, key[:2], event.revision, projection_digest(passages),
                     _range(db, key[:2], event.revision)):
        raise SourceError("index_mismatch")
    _clear_windows(db, key[:2])
    _write_windows(db, event, passages)


def _write_windows(db, event, passages):
    db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
        tokens, domain UNINDEXED, doc_id UNINDEXED, revision UNINDEXED,
        ordinal UNINDEXED, chunk_id UNINDEXED, page UNINDEXED, body UNINDEXED)""")
    db.execute("""CREATE TABLE IF NOT EXISTS indexed (
        domain TEXT, doc_id TEXT, revision INTEGER, digest TEXT,
        PRIMARY KEY(domain, doc_id))""")
    key = event.source_id, event.doc_id, event.revision
    db.execute("""CREATE TABLE IF NOT EXISTS passage_ranges (
        domain TEXT, doc_id TEXT, revision INTEGER, first_id INTEGER, last_id INTEGER,
        PRIMARY KEY(domain,doc_id)) WITHOUT ROWID""")
    # Record a range only if SQLite actually assigned consecutive rowids.
    domain_tbl = _ensure_domain_fts(db, event.source_id)
    first = None
    contiguous = True
    for ordinal, p in enumerate(passages):
        token_str = " ".join(terms(p.text))
        slot = db.execute("INSERT INTO passages VALUES(?,?,?,?,?,?,?,?)",
                          (token_str, *key, ordinal, p.chunk_id, p.page, p.text)).lastrowid
        db.execute(f"INSERT INTO {domain_tbl}(rowid, tokens) VALUES(?,?)", (slot, token_str))
        if ordinal == 0:
            first = slot
        contiguous = contiguous and slot == first + ordinal
    if first is not None and contiguous:
        db.execute("INSERT OR REPLACE INTO passage_ranges VALUES(?,?,?,?,?)",
                   (*key, first, first + len(passages) - 1))
    has_assets = any(
        getattr(p, "asset_type", "text") != "text"
        or getattr(p, "asset_label", "")
        or getattr(p, "section", "")
        or getattr(p, "headers", ())
        or getattr(p, "bbox", None)
        for p in passages
    )
    if has_assets:
        db.execute("""CREATE TABLE IF NOT EXISTS passage_assets (
            domain TEXT NOT NULL, doc_id TEXT NOT NULL, revision INTEGER NOT NULL,
            ordinal INTEGER NOT NULL, asset_type TEXT NOT NULL, asset_label TEXT NOT NULL,
            section TEXT NOT NULL, headers TEXT NOT NULL, bbox TEXT NOT NULL,
            PRIMARY KEY(domain, doc_id, revision, ordinal)) WITHOUT ROWID""")
        for ordinal, p in enumerate(passages):
            atype = getattr(p, "asset_type", "text")
            alabel = getattr(p, "asset_label", "")
            sec = getattr(p, "section", "")
            hdrs = getattr(p, "headers", ())
            bbox = getattr(p, "bbox", None)
            if atype != "text" or alabel or sec or hdrs or bbox:
                db.execute(
                    "INSERT OR REPLACE INTO passage_assets VALUES(?,?,?,?,?,?,?,?,?)",
                    (*key, ordinal, atype, alabel, sec, json.dumps(list(hdrs), ensure_ascii=False),
                     json.dumps(list(bbox)) if bbox else ""),
                )
    if any(getattr(p, "image_key", "") for p in passages):
        db.execute("""CREATE TABLE IF NOT EXISTS parsed_media_links (
            domain TEXT NOT NULL, doc_id TEXT NOT NULL, revision INTEGER NOT NULL,
            ordinal INTEGER NOT NULL, image_key TEXT NOT NULL,
            PRIMARY KEY(domain, doc_id, revision, ordinal)) WITHOUT ROWID""")
        for ordinal, p in enumerate(passages):
            ikey = getattr(p, "image_key", "")
            if ikey:
                db.execute("INSERT OR REPLACE INTO parsed_media_links VALUES(?,?,?,?,?)", (*key, ordinal, ikey))
    digest = projection_digest(passages)
    db.execute("INSERT INTO indexed VALUES(?,?,?,?)", (*key, digest))
    db.execute("UPDATE domain_meta SET generation=generation+1, doc_count=doc_count+1 WHERE domain=?",
               (event.source_id,))
    return digest


def passage_counts(db, domain):
    """Count visible current passages in one scan, including pre-range databases."""
    if not initialized(db):
        return {}
    rows = db.execute("""SELECT p.doc_id, count(*) FROM passages p
        JOIN heads h ON h.source_id=p.domain AND h.doc_id=p.doc_id AND h.revision=p.revision
        WHERE p.domain=? AND h.payload IS NOT NULL GROUP BY p.doc_id""", (domain,))
    return dict(rows)


def read_assets(db, domain, doc_id, revision, *, ordinal=None):
    where = " WHERE domain=? AND doc_id=? AND revision=?"
    args = (domain, doc_id, revision)
    if ordinal is not None:
        where += " AND ordinal=?"
        args += (ordinal,)
    out = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='passage_assets'").fetchone():
        for ordinal, atype, alabel, sec, hdrs, bbox in db.execute(
            """SELECT ordinal, asset_type, asset_label, section, headers, bbox
               FROM passage_assets""" + where + " ORDER BY ordinal", args,
        ):
            out[ordinal] = {
                "asset_type": atype,
                "asset_label": alabel,
                "section": sec,
                "headers": json.loads(hdrs) if hdrs else [],
                "bbox": json.loads(bbox) if bbox else None,
            }
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='parsed_media_links'").fetchone():
        for ordinal, ikey in db.execute(
            "SELECT ordinal, image_key FROM parsed_media_links" + where, args,
        ):
            out.setdefault(ordinal, {"asset_type": "figure", "asset_label": "", "section": "", "headers": [], "bbox": None})["image_key"] = ikey
    return out


def _visible_index(db, domain):
    # Drive a narrow request from the allowlist into the (domain,doc_id)
    # primary keys. The scoped heads view still enforces authorization.
    sql = """SELECT h.event,i.digest FROM indexed i JOIN heads h
             ON i.domain=h.source_id AND i.doc_id=h.doc_id AND i.revision=h.revision
             WHERE h.payload IS NOT NULL"""
    args = ()
    if domain is not None:
        sql += " AND i.domain=?"
        args = (domain,)
        if _restricted(db):
            sql += " AND i.doc_id IN (SELECT doc_id FROM temp.permitted)"
    return db.execute(sql + " ORDER BY i.domain,i.doc_id", args)


def snapshot(db, domain=None):
    cache = getattr(db, "wb_snapshot_cache", None)
    cache_key = None
    if cache is not None:
        # CachedConnection is exclusively opened with ?mode=ro so main cannot mutate locally;
        # PRAGMA data_version catches every external write (do not key on total_changes, which
        # increments on TEMP table inserts like temp.permitted).
        dv = _sync_connection_cache(db)
        scope_key = getattr(db, "wb_scope_key", None) if _restricted(db) else None
        if not _restricted(db) or scope_key is not None:
            cache_key = (dv, domain, scope_key)
            hit = cache.get(cache_key)
            if hit is not None:
                return hit
    digest = hashlib.sha256(b"lexical/1")
    if initialized(db):
        for event, chunks in _visible_index(db, domain):
            digest.update(event.encode())
            digest.update(chunks.encode())
    value = digest.hexdigest()
    if cache is not None and cache_key is not None:
        if len(cache) >= 64:
            cache.clear()
        cache[cache_key] = value
    return value


def _copy_scoped(db, domain):
    # Build the entire permitted corpus before scoring. Never take the
    # top matches of a wider corpus and filter after ranking.
    if _restricted(db) and _ranges(db):
        # One ordered pass over the authorized ranges. LEFT JOIN keeps
        # legacy documents visible to the coverage check even with no hint.
        rows = db.execute("""SELECT i.doc_id,i.digest,p.rowid,p.chunk_id,p.tokens
            FROM indexed i JOIN heads h ON i.domain=h.source_id AND i.doc_id=h.doc_id
                AND i.revision=h.revision
            LEFT JOIN passage_ranges r ON r.domain=i.domain AND r.doc_id=i.doc_id
                AND r.revision=i.revision
            LEFT JOIN passages p ON p.rowid BETWEEN r.first_id AND r.last_id
                AND p.domain=i.domain AND p.doc_id=i.doc_id AND p.revision=i.revision
            WHERE i.domain=? AND i.doc_id IN (SELECT doc_id FROM temp.permitted)
                AND h.payload IS NOT NULL ORDER BY i.doc_id,p.rowid""", (domain,))
        for _, group in groupby(rows, key=lambda row: row[0]):
            tokens = []
            digest = hashlib.sha256()
            for _, expected, slot, chunk, text in group:
                if slot is not None:
                    digest.update(chunk.encode())
                    tokens.append((slot, text))
            if digest.hexdigest() != expected:
                rows.close()
                db.execute("DELETE FROM scoped")
                break
            db.executemany("INSERT INTO scoped(rowid,tokens) VALUES(?,?)", tokens)
        else:
            return
    db.execute("""INSERT INTO scoped(rowid,tokens)
                  SELECT p.rowid,p.tokens FROM passages p JOIN heads h
                  ON p.domain=h.source_id AND p.doc_id=h.doc_id AND p.revision=h.revision
                  WHERE p.domain=? AND h.payload IS NOT NULL""", (domain,))


SEARCH_MODES = (*hybrid.MODES, "auto", "literal")


def search(db, query, domain, limit, mode, cache, strict):
    if mode not in SEARCH_MODES:
        raise SourceError("invalid_mode")
    if domain is not None:
        identity(domain)
    if not 1 <= limit <= 50 or not 1 <= len(query) <= 256:
        raise SourceError("invalid_query")
    words = list(terms(query))
    if mode in hybrid.MODES and (not words or len(words) > 64):
        raise SourceError("invalid_query")
    response = {"schema": "search/1", "snapshot_id": snapshot(db) if domain is None else snapshot(db, domain),
                "requested_mode": mode, "effective_mode": mode,
                "warnings": [], "results": []}
    ready = initialized(db)

    if mode in ("auto", "literal"):
        from . import code_search
        source = _fts_source(db, domain) if ready and mode == "auto" else None
        hits, diagnostic, warning, missing = code_search.search(
            db, query, domain, mode, limit, ready, source)
        response["results"] = checked_hits(hits)
        for hit, omitted in zip(response["results"], missing):
            if omitted:
                hit["unmatched"] = omitted
        if diagnostic:
            response["diagnostic"] = diagnostic
        if warning:
            response["warnings"].append(warning)
        if source and domain is not None and mode == "auto":
            from . import evidence_search

            def fetch(expr, count):
                rows = code_search._rows(db, domain, None, source, expr, count)
                return checked_hits(row[2:] for row in rows)

            evidence_search.expand(response, query, limit, fetch)
        return response

    def lexical(depth):
        return lexical_hits(db, words, domain, depth) if ready else []

    def candidates():
        if not ready:
            return []
        return checked_hits(db.execute("""SELECT h.event,p.chunk_id,p.page,p.body,p.ordinal,NULL
            FROM passages p JOIN heads h ON p.domain=h.source_id
                AND p.doc_id=h.doc_id AND p.revision=h.revision
            WHERE h.payload IS NOT NULL AND (? IS NULL OR p.domain=?)""", (domain, domain)))

    if mode == "lexical":
        response["results"] = lexical(limit)
        return response
    return hybrid.rank(response, query, limit, cache, lexical, candidates, strict)


def _fts_source(db, domain):
    """Select an FTS projection with statistics confined to the reader's scope."""
    if domain is None:
        source, rank = "passages p", "passages"
    else:
        domain_tbl = _domain_fts_ready(db, domain)
        if domain_tbl == "":
            return None
        if domain_tbl is not None:
            # Per-domain persistent FTS5 table: strictly isolated BM25 IDF with zero copy.
            source, rank = f"{domain_tbl} JOIN passages p ON {domain_tbl}.rowid=p.rowid", domain_tbl
        else:
            # Restricted allowlist or legacy pre-upgrade DB: build isolated in-memory FTS5.
            scope_key = getattr(db, "wb_scope_key", None) if _restricted(db) else None
            dv = _sync_connection_cache(db) if scope_key is not None else None
            want_key = (dv, domain, scope_key) if scope_key is not None else None
            if (want_key is not None and getattr(db, "wb_scoped_key", None) == want_key
                    and db.execute("SELECT 1 FROM sqlite_temp_master WHERE type='table' AND name='scoped'").fetchone()):
                source, rank = "scoped JOIN passages p ON scoped.rowid=p.rowid", "scoped"
            else:
                db.execute("DROP TABLE IF EXISTS temp.scoped")
                db.execute("CREATE VIRTUAL TABLE temp.scoped USING fts5(tokens)")
                _copy_scoped(db, domain)
                if want_key is not None and hasattr(db, "wb_scoped_key"):
                    db.wb_scoped_key = want_key
                source, rank = "scoped JOIN passages p ON scoped.rowid=p.rowid", "scoped"
    return source, rank


def lexical_hits(db, words, domain, limit):
    projection = _fts_source(db, domain)
    if projection is None:
        return []
    source, rank = projection
    # Only quoted, encoded terms enter the FTS grammar.
    match = " AND ".join(f'"{word}"' for word in words)
    rows = db.execute(f"""SELECT h.event,p.chunk_id,p.page,p.body,p.ordinal,bm25({rank})
            FROM {source} JOIN heads h ON p.domain=h.source_id
                AND p.doc_id=h.doc_id AND p.revision=h.revision
            WHERE {rank} MATCH ? AND h.payload IS NOT NULL
              AND (? IS NULL OR p.domain=?)
            ORDER BY bm25({rank}),p.domain,p.doc_id,p.chunk_id LIMIT ?""",
                      (match, domain, domain, limit))
    return checked_hits(rows)


def checked_hits(rows):
    results = []
    for raw, chunk_id, page, body, ordinal, score in rows:
        if chunk_digest(page, ordinal, body) != chunk_id:
            raise SourceError("index_mismatch")
        event = json.loads(raw)
        ref = Reference(event["source_id"], event["doc_id"], event["revision"],
                        event["sha256"], chunk_id)
        results.append({"domain": ref.domain, "doc_id": ref.doc_id, "title": ref.doc_id,
                        "revision": ref.revision, "chunk_id": chunk_id, "ref": str(ref),
                        "page_start": page, "page_end": page, "snippet": body, "bm25": score})
    return results


def _chunk(db, ref, hint=None):
    """A physical row hint never replaces the logical key or content digest."""
    sql = """SELECT rowid,body,page,ordinal FROM passages
        WHERE domain=? AND doc_id=? AND revision=? AND chunk_id=?"""
    args = (ref.domain, ref.doc_id, ref.revision, ref.chunk_id)
    row = None
    if hint is not None:
        row = db.execute(sql + " AND rowid=?", (*args, hint)).fetchone()
    if row is None:
        bounds = _range(db, args[:2], ref.revision)
        if bounds:
            row = db.execute(sql + " AND rowid BETWEEN ? AND ?", (*args, *bounds)).fetchone()
    if row is None:
        row = db.execute(sql, args).fetchone()
    if row and chunk_digest(row[2], row[3], row[1]) == ref.chunk_id:
        return row


def resolve(db, value, domain):
    return _resolve(db, value, domain, None)


def _resolve(db, value, domain, known_snapshot):
    """A batch may reuse the digest computed inside this same scoped transaction."""
    try:
        ref = Reference.parse(value)
    except SourceError:
        return resolution("unresolved")
    if domain is not None and domain != ref.domain:
        return resolution("denied")
    key = ref.domain, ref.doc_id
    row = db.execute("SELECT event,payload IS NOT NULL FROM heads WHERE source_id=? AND doc_id=?", key).fetchone()
    if not row:
        return resolution("missing")
    event = json.loads(row[0])
    if (not row[1] or event["operation"] != "upsert" or event["revision"] != ref.revision
            or event["sha256"] != ref.sha256):
        return resolution("stale")
    if not initialized(db):
        return resolution("unresolved")
    chunk = _chunk(db, ref)
    if not chunk:
        return resolution("unresolved")
    return resolution("ok", ref=value, snapshot_id=known_snapshot or snapshot(db, domain), text=chunk[1],
                      page_start=chunk[2], page_end=chunk[2])


def read(db, value, domain, offset, limit):
    """Verify the anchor and fetch document-relative passages in one snapshot."""
    if not 0 <= offset <= MAX_CHUNKS or not 1 <= limit <= 20:
        raise SourceError("invalid_page")
    anchor = resolve(db, value, domain)
    if anchor["status"] != "ok":
        return dict(anchor, schema="read/1")
    ref = Reference.parse(value)
    key = ref.domain, ref.doc_id, ref.revision
    # Avoid an FTS scan over every document. Treat old rowid ranges as hints
    # only: verify the ordered IDs before using either bound.
    bounds = _range(db, key[:2], ref.revision)
    stamp = (key, bounds, anchor["snapshot_id"])
    if bounds and getattr(db, "wb_read_bounds", None) != stamp:
        row = db.execute("SELECT digest FROM indexed WHERE domain=? AND doc_id=? AND revision=?",
                         key).fetchone()
        if not row or not _complete(db, key[:2], ref.revision, row[0], bounds):
            bounds = None
        elif hasattr(db, "wb_read_bounds"):
            db.wb_read_bounds = stamp
    if bounds:
        bounds = (bounds[0] + offset, min(bounds[1], bounds[0] + offset + limit))
    sql = """SELECT h.event,p.chunk_id,p.page,p.body,p.ordinal,NULL
            FROM passages p JOIN heads h ON p.domain=h.source_id
                AND p.doc_id=h.doc_id AND p.revision=h.revision
            WHERE p.domain=? AND p.doc_id=? AND p.revision=? AND p.ordinal>=?"""
    if bounds:
        sql += " AND p.rowid BETWEEN ? AND ?"
    rows = db.execute(sql + " ORDER BY p.ordinal LIMIT ?", (*key, offset, *(bounds or ()), limit + 1))
    hits = checked_hits(rows)
    return {"schema": "read/1", "status": "ok", "http_status": 200,
            "snapshot_id": anchor["snapshot_id"], "offset": offset,
            "next_offset": offset + limit if len(hits) > limit else None,
            "passages": hits[:limit]}


def page_hits(db, domain, doc_id, revision, page, offset, limit):
    """Select one physical page of the visible revision, in document order."""
    if not initialized(db):
        return []
    key = domain, doc_id, revision
    row = db.execute("SELECT digest FROM indexed WHERE domain=? AND doc_id=? AND revision=?", key).fetchone()
    if not row or row[0] == projection_digest(()):
        return []
    # FTS5 has no index on page. Narrow to a verified contiguous document
    # range when available. Legacy or incomplete hints must not hide hits.
    bounds = _range(db, key[:2], revision) or ()
    if not _complete(db, key[:2], revision, row[0], bounds):
        if not bounds or not _complete(db, key[:2], revision, row[0], ()):
            raise SourceError("index_mismatch")
        bounds = ()
    sql = """SELECT h.event,p.chunk_id,p.page,p.body,p.ordinal,NULL
        FROM passages p JOIN heads h ON p.domain=h.source_id
            AND p.doc_id=h.doc_id AND p.revision=h.revision
        WHERE p.domain=? AND p.doc_id=? AND p.revision=? AND h.payload IS NOT NULL
            AND p.page=? AND p.ordinal>=?"""
    if bounds:
        sql += " AND p.rowid BETWEEN ? AND ?"
    rows = db.execute(sql + " ORDER BY p.ordinal LIMIT ?", (*key, page, offset, *bounds, limit)).fetchall()
    hits = checked_hits(rows)
    for hit, row in zip(hits, rows, strict=True):
        hit["ordinal"] = row[4]
    return hits
