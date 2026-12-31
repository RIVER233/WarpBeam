"""Optional per-document receipts for managed passage vectors and lexical preparation.

The reader never installs or repairs metadata. A missing receipt forces validation
from primary rows. No scores, query text, reader IDs or cross-document statistics.
"""
from hashlib import sha256
import json
from itertools import groupby
import unicodedata

from . import projection


_VERSION = "tokens-1/" + unicodedata.unidata_version
_TABLE = """CREATE TABLE IF NOT EXISTS passage_prepared_v1(
    domain TEXT, doc_id TEXT, revision INTEGER, digest TEXT, space TEXT,
    stamp BLOB, n INTEGER, distinct_n INTEGER, size INTEGER, version TEXT,
    checksum BLOB, terms TEXT, PRIMARY KEY(domain,doc_id))"""


def _triggers(vector_key):
    # FTS5 cannot take triggers on the virtual table. Its content table is
    # the authoritative store for body and chunk ID. Check its layout first.
    yield "prepare_metadata", """CREATE TRIGGER prepare_metadata AFTER UPDATE ON passage_prepared_v1
        BEGIN DELETE FROM passage_prepared_v1 WHERE rowid=NEW.rowid; END"""
    for table, a, b, key in (("passages_content", "c1", "c2", "id"),
                             ("passage_vectors_v1", "domain", "doc_id", vector_key),
                             ("passage_ranges", "domain", "doc_id", None)):
        for op in ("INSERT", "DELETE", "UPDATE"):
            name = f"prepare_{table}_{op.lower()}"
            clauses = []
            for row in ("OLD", "NEW"):
                if (op, row) in (("INSERT", "OLD"), ("DELETE", "NEW")):
                    continue
                clauses.append(f"DELETE FROM passage_prepared_v1 WHERE domain={row}.{a} AND doc_id={row}.{b};")
            # REPLACE may implicitly remove another row without firing a delete trigger.
            if key and op != "DELETE":
                clauses.append(f"DELETE FROM passage_prepared_v1 WHERE (domain,doc_id) IN "
                               f"(SELECT {a},{b} FROM {table} WHERE {key}=NEW.{key});")
            yield name, f"CREATE TRIGGER {name} BEFORE {op} ON {table} BEGIN {' '.join(clauses)} END"


_ROWID = dict(_triggers("rowid"))
_LEGACY = dict(_triggers(None))


def _expected(db):
    schema = {name: sql for name, sql in db.execute(
        "SELECT name,sql FROM sqlite_master WHERE name IN ('passages','passage_vectors_v1','passage_ranges')")}
    if not (len(schema) == 3
            and [x[1] for x in db.execute("PRAGMA table_info(passages)")] ==
            ["tokens", "domain", "doc_id", "revision", "ordinal", "chunk_id", "page", "body"]
            and [x[1] for x in db.execute("PRAGMA table_info(passages_content)")] ==
            ["id"] + [f"c{i}" for i in range(8)]):
        return None
    return _LEGACY if "WITHOUT ROWID" in schema["passage_vectors_v1"].upper() else _ROWID


def _guards(db):
    return dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND name GLOB 'prepare_*'"))


def install(db):
    guards = _expected(db)
    if not guards:
        return False
    current = _guards(db)
    if any(name in current and current[name] != sql for name, sql in guards.items()):
        return False
    db.execute(_TABLE)
    if guards.keys() - current.keys():
        # Do not revive stamps created before a guard was dropped.
        db.execute("DELETE FROM passage_prepared_v1")
        for name, sql in guards.items():
            if name not in current:
                db.execute(sql)
    return True


def receipts(db, domain, heads):
    """Only inspect rows visible to this caller. Old and in-place stores fall back."""
    if not heads or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                   "AND name='passage_prepared_v1'").fetchone():
        return {}
    guards = _expected(db)
    if not guards or not guards.items() <= _guards(db).items():
        return {}
    rows = db.execute("""SELECT p.doc_id,p.revision,p.digest,p.space,p.stamp,p.n,p.distinct_n,p.size
        FROM passage_prepared_v1 p JOIN heads h ON p.domain=h.source_id AND p.doc_id=h.doc_id
        WHERE p.domain=? AND p.version=? AND h.payload IS NOT NULL""", (domain, _VERSION))
    return {doc: (space, stamp, n, count, size) for doc, rev, digest, space, stamp, n, count, size in rows
            if doc in heads and heads[doc][2] == rev and heads[doc][4] == digest
            and isinstance(stamp, bytes) and len(stamp) == 16
            and all(type(v) is int and v > 0 for v in (n, count, size))}


def _checksum(head, terms):
    return sha256(json.dumps([_VERSION, *head]).encode() + terms.encode()).digest()


def prepare(heads, chunks, space):
    for doc, parts in groupby(chunks, key=lambda row: row[0]):
        texts = [row[2] for row in parts]
        terms = "\n".join(" ".join(projection._tokens(t)) for t in texts)
        domain, _, rev, _, digest = heads[doc]
        yield (domain, doc, rev, digest, space, len(texts), len(set(texts)),
               sum(len(t.encode()) for t in texts), _VERSION, _checksum(heads[doc], terms), terms)


def publish(db, rows):
    if rows and install(db):
        db.executemany("INSERT OR REPLACE INTO passage_prepared_v1 VALUES(?,?,?,?,?,randomblob(16),?,?,?,?,?,?)",
                       rows)


def lexical(db, heads, stamps):
    words = {}
    for doc, head in heads.items():
        if doc not in stamps:
            continue
        row = db.execute("SELECT terms,checksum FROM passage_prepared_v1 WHERE domain=? AND doc_id=?",
                         head[:2]).fetchone()
        if row and isinstance(row[0], str) and row[1] == _checksum(head, row[0]):
            words[doc] = row[0]
    return words
