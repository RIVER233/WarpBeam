"""Owner-only validated external results in the library database. No credentials."""
import base64
import json

from . import document_quality, intake, parse_results, parse_usage
from .contracts import SourceError


def scope(domain, sha, cfg):
    return domain, sha, "v1:" + document_quality.digest(cfg)


def _install(db):
    parse_usage.install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS external_parse_cache(
        domain TEXT, sha TEXT, config TEXT, ticket TEXT NOT NULL,
        digest TEXT, result BLOB, hits INTEGER DEFAULT 0,
        PRIMARY KEY(domain,sha,config))""")


def _get(db, key):
    _install(db)
    return db.execute("""SELECT ticket,digest,length(result),hits FROM external_parse_cache
        WHERE domain=? AND sha=? AND config=?""", key).fetchone()


def status(db, key):
    row = _get(db, key)
    if not row:
        return dict(state="miss", hits=0, bytes=0)
    return dict(state="ready" if row[1] else "unresolved", ticket=row[0], bytes=row[2] or 0, hits=row[3])


def forget(db, key, ticket):
    if not ticket or db.execute("""DELETE FROM external_parse_cache
            WHERE domain=? AND sha=? AND config=? AND ticket=?""", (*key, ticket)).rowcount != 1:
        raise SourceError("conflict")


def reserve(db, key, ticket, local_only):
    # One writer reserves before the first network call. A crash cannot trigger a blind retry.
    row = _get(db, key)
    if not row:
        if local_only:
            raise SourceError("cache_miss")
        db.execute("INSERT INTO external_parse_cache(domain,sha,config,ticket) VALUES(?,?,?,?)",
                   (*key, ticket))
        return None
    if not row[1]:
        raise SourceError("parse_in_progress_or_uncertain")
    if not row[2] or row[2] > 2 * parse_results.EXPANDED:
        raise SourceError("cache_corrupt")
    blob, = db.execute("SELECT result FROM external_parse_cache WHERE domain=? AND sha=? AND config=?",
                       key).fetchone()
    if not isinstance(blob, bytes) or intake.sha(blob) != row[1]:
        raise SourceError("cache_corrupt")
    db.execute("UPDATE external_parse_cache SET hits=hits+1 WHERE domain=? AND sha=? AND config=?", key)
    db.execute("UPDATE parser_usage SET hits=hits+1 WHERE ticket=?", (row[0],))
    try:
        parsed = json.loads(blob)
        parsed["media"] = {parse_results.path(k): parse_results.image(base64.b64decode(v, validate=True))
                           for k, v in parsed.get("media", {}).items()}
        return parsed
    except (ValueError, TypeError, AttributeError, KeyError, SourceError):
        raise SourceError("cache_corrupt") from None


def encode(parsed):
    # Retain only the adapter output required for local rendering and re-indexing.
    data = {k: parsed[k] for k in ("pages", "blocks", "uncertain", "version") if k in parsed}
    data["media"] = {k: base64.b64encode(blob).decode("ascii")
                     for k, (_, blob) in (parsed.get("media") or {}).items()}
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > 2 * parse_results.EXPANDED:
        raise SourceError("result_too_large")
    return raw


def complete(db, key, ticket, blob):
    row = db.execute("""UPDATE external_parse_cache SET result=?, digest=?
        WHERE domain=? AND sha=? AND config=? AND ticket=? AND digest IS NULL""",
        (blob, intake.sha(blob), *key, ticket))
    if row.rowcount != 1:
        raise SourceError("conflict")
    parse_usage.ready(db, ticket)


def prune(db, domain, sha):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='external_parse_cache'").fetchone():
        db.execute("""DELETE FROM external_parse_cache WHERE domain=? AND sha=?
            AND NOT EXISTS (SELECT 1 FROM heads WHERE source_id=? AND payload IS NOT NULL
                            AND json_extract(event,'$.sha256')=?)""", (domain, sha, domain, sha))
