"""Rehydrate only the derived per-domain FTS5 table in a temporary library."""
from contextlib import closing
import hashlib
from itertools import groupby

from warpbeam import retrieval
from warpbeam.ingestion import chunk_digest, terms
from warpbeam.store import SourceStore

from .recovery import require


def ensure_fts(home, domain):
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        table = retrieval._domain_table(domain)
        if retrieval._has_domain_meta(db):
            rows = db.execute("SELECT domain, table_name FROM domain_meta WHERE domain=? OR table_name=?",
                              (domain, table)).fetchall()
            require(not rows or rows == [(domain, table)], "index_scope_conflict")
        missing = not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone()
        require(retrieval._ensure_domain_fts(db, domain) == table
                and retrieval._domain_fts_ready(db, domain) == table, "index_unavailable")
        # Check every projected row against the surviving indexed revisions after replay.
        rows = db.execute(f"""SELECT i.doc_id, i.digest, p.chunk_id, p.body, p.page, p.ordinal, p.tokens, f.tokens,
              CASE WHEN p.rowid IS NULL THEN json_extract(h.event, '$.media_type') END
            FROM indexed i LEFT JOIN heads h ON h.source_id=i.domain AND h.doc_id=i.doc_id
              AND h.revision=i.revision AND h.payload IS NOT NULL
            LEFT JOIN passages p ON p.domain=h.source_id AND p.doc_id=h.doc_id AND p.revision=h.revision
            LEFT JOIN {table} f ON f.rowid=p.rowid
            WHERE i.domain=? ORDER BY i.doc_id,p.ordinal""", (domain,))
        count = 0
        with closing(rows):
            for _, group in groupby(rows, key=lambda r: r[0]):
                digest = hashlib.sha256()
                for _, expected, chunk, body, page, ordinal, original, projected, empty_media in group:
                    # A live PDF awaiting OCR has no passage rows. Its digest must still match below.
                    if empty_media == "application/pdf":
                        continue
                    require(chunk and chunk == chunk_digest(page, ordinal, body)
                            and original == projected == " ".join(terms(body)), "index_mismatch")
                    digest.update(chunk.encode())
                    count += 1
                require(digest.hexdigest() == expected, "index_mismatch")
        require(count == db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],
                "index_mismatch")
        db.execute(f"INSERT INTO {table}({table}) VALUES('integrity-check')")
    return {"rebuilt": missing, "passages": count}
