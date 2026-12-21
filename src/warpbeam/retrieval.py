"""SQLite FTS5 projection. All operations use the caller's transaction."""
import hashlib
import json
from itertools import groupby

from . import hybrid
from .contracts import identity, SourceError
from .contracts.evidence import Reference, resolution
from .ingestion import MAX_CHUNKS, chunk_digest, terms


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
    # A hint must cover every passage of this revision before narrowing a
    # delete. Missing or partial ranges use the old scan.
    if not bounds or not 1 <= bounds[1] - bounds[0] + 1 <= MAX_CHUNKS:
        return False
    rows = db.execute("""SELECT chunk_id FROM passages WHERE rowid BETWEEN ? AND ?
        AND domain=? AND doc_id=? AND revision=? ORDER BY rowid""", (*bounds, *key, revision))
    return hashlib.sha256("".join(r[0] for r in rows).encode()).hexdigest() == digest


def clear_index(db, key):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_vectors_v1'").fetchone():
        db.execute("DELETE FROM document_vectors_v1 WHERE domain=? AND doc_id=?", key)
    if not initialized(db):
        return
    head = db.execute("SELECT revision,digest FROM indexed WHERE domain=? AND doc_id=?", key).fetchone()
    bounds = _range(db, key, head[0]) if head else None
    if bounds and _complete(db, key, *head, bounds):
        db.execute("""DELETE FROM passages WHERE rowid BETWEEN ? AND ?
            AND domain=? AND doc_id=? AND revision=?""", (*bounds, *key, head[0]))
    else:
        db.execute("DELETE FROM passages WHERE domain=? AND doc_id=?", key)
    if _ranges(db):
        db.execute("DELETE FROM passage_ranges WHERE domain=? AND doc_id=?", key)
    for extra_tbl in ("passage_assets", "parsed_documents", "parsed_media", "parsed_media_links", "parse_history"):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (extra_tbl,)).fetchone():
            db.execute(f"DELETE FROM {extra_tbl} WHERE domain=? AND doc_id=?", key)
    db.execute("DELETE FROM indexed WHERE domain=? AND doc_id=?", key)


def projection_digest(passages):
    return hashlib.sha256("".join(p.chunk_id for p in passages).encode()).hexdigest()


def write_index(db, event, passages):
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
    first = None
    contiguous = True
    for ordinal, p in enumerate(passages):
        slot = db.execute("INSERT INTO passages VALUES(?,?,?,?,?,?,?,?)",
                          (" ".join(terms(p.text)), *key, ordinal, p.chunk_id, p.page, p.text)).lastrowid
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
    digest = hashlib.sha256(b"lexical/1")
    if initialized(db):
        for event, chunks in _visible_index(db, domain):
            digest.update(event.encode())
            digest.update(chunks.encode())
    return digest.hexdigest()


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


def search(db, query, domain, limit, mode, cache, strict):
    if mode not in hybrid.MODES:
        raise SourceError("invalid_mode")
    if domain is not None:
        identity(domain)
    if not 1 <= limit <= 50 or not 1 <= len(query) <= 256:
        raise SourceError("invalid_query")
    words = list(terms(query))
    if not words or len(words) > 64:
        raise SourceError("invalid_query")
    response = {"schema": "search/1", "snapshot_id": snapshot(db) if domain is None else snapshot(db, domain),
                "requested_mode": mode, "effective_mode": mode,
                "warnings": [], "results": []}
    ready = initialized(db)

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


def lexical_hits(db, words, domain, limit):
    # Only quoted, encoded terms enter the FTS grammar.
    match = " AND ".join(f'"{word}"' for word in words)
    if domain is None:
        source, rank = "passages p", "passages"
    else:
        # A WHERE filter alone still uses global BM25 statistics. Rebuild only
        # the allowed tokens in memory for this small-corpus preview.
        db.execute("CREATE VIRTUAL TABLE temp.scoped USING fts5(tokens)")
        _copy_scoped(db, domain)
        source, rank = "scoped JOIN passages p ON scoped.rowid=p.rowid", "scoped"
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
    rows = db.execute("""SELECT h.event,p.chunk_id,p.page,p.body,p.ordinal,NULL
            FROM passages p JOIN heads h ON p.domain=h.source_id
                AND p.doc_id=h.doc_id AND p.revision=h.revision
            WHERE p.domain=? AND p.doc_id=? AND p.revision=? AND p.ordinal>=?
            ORDER BY p.ordinal LIMIT ?""",
                      (ref.domain, ref.doc_id, ref.revision, offset, limit + 1))
    hits = checked_hits(rows)
    return {"schema": "read/1", "status": "ok", "http_status": 200,
            "snapshot_id": anchor["snapshot_id"], "offset": offset,
            "next_offset": offset + limit if len(hits) > limit else None,
            "passages": hits[:limit]}
