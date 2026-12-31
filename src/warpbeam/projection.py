"""Owner-built document vectors. No providers, inputs or credentials are persisted."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
import math
import struct
import sqlite3
import weakref

from . import access, retrieval
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .ingestion import chunk_digest
from .store import SourceStore

TABLE = """CREATE TABLE IF NOT EXISTS document_vectors_v1 (
    domain TEXT NOT NULL, doc_id TEXT NOT NULL, revision INTEGER NOT NULL,
    source_sha TEXT NOT NULL, chunks_sha TEXT NOT NULL, space TEXT NOT NULL,
    vector BLOB NOT NULL, checksum BLOB NOT NULL, PRIMARY KEY(domain,doc_id)
)"""
MAX_DOCS = 20000
MAX_BYTES = 128 * 1024**2


def space(provider):
    name = getattr(provider, "model", None)
    dim = getattr(provider, "dimension", None)
    if (not isinstance(name, str) or not name.strip() or len(name) > 512
            or type(dim) is not int or not 1 <= dim <= 4096):
        raise SourceError("invalid_arguments")
    return sha256(f"joined-chunks/1:l2:f32le:{dim}:{name}".encode()).hexdigest(), dim


def encode(provider, spec, texts, role):
    if space(provider) != spec:
        raise SourceError("invalid_vectors")
    try:
        rows = list(provider.encode(texts, role=role))
        if len(rows) != len(texts) or space(provider) != spec:
            raise ValueError
        result = []
        for vector in rows:
            if (len(vector) != spec[1] or any(type(x) not in (int, float) for x in vector)):
                raise ValueError
            norm = math.hypot(*vector)
            if not norm or not math.isfinite(norm):
                raise ValueError
            result.append(struct.pack(f"<{spec[1]}f", *(x / norm for x in vector)))
        return result
    except Exception:
        raise SourceError("invalid_vectors") from None


def _heads(db, domain):
    if not retrieval.initialized(db):
        return {}
    # Retained originals awaiting OCR have a deliberate empty projection.
    # Missing rows for a non-empty digest must still fail _texts validation.
    rows = db.execute("""SELECT i.doc_id, i.revision, h.event, i.digest FROM indexed i
        JOIN heads h ON i.domain=h.source_id AND i.doc_id=h.doc_id AND i.revision=h.revision
        WHERE i.domain=? AND h.payload IS NOT NULL AND i.digest IS NOT ?
        ORDER BY i.doc_id LIMIT ?""", (domain, sha256(b"").hexdigest(), MAX_DOCS+1))
    heads = {doc: (domain, doc, rev, json.loads(event)["sha256"], digest)
             for doc, rev, event, digest in rows}
    if len(heads) > MAX_DOCS:
        raise SourceError("narrow_scope")
    return heads


def _texts(db, heads, *, split=False):
    """Check every chunk against its id and the ordered projection digest."""
    size = 0
    for doc, (domain, _, rev, digest, chunks) in heads.items():
        bounds = retrieval._range(db, (domain, doc), rev)
        sql = """SELECT ordinal, page, chunk_id, body FROM passages
                 WHERE domain=? AND doc_id=? AND revision=?"""
        if bounds:
            sql += " AND rowid BETWEEN ? AND ?"
        parts, ids = [], []
        for n, page, cid, body in db.execute(sql + " ORDER BY ordinal", (domain, doc, rev, *(bounds or ()))):
            if n != len(parts) or cid != chunk_digest(page, n, body):
                raise SourceError("index_integrity")
            parts.append(body)
            ids.append(cid)
            size += len(body.encode())
            if size > MAX_BYTES:
                raise SourceError("narrow_scope")
        if not ids or sha256("".join(ids).encode()).hexdigest() != chunks:
            raise SourceError("index_integrity")
        if split:
            for cid, part in zip(ids, parts, strict=True):
                yield doc, str(Reference(domain, doc, rev, digest, cid)), part
        else:
            yield doc, str(Reference(domain, doc, rev, digest, ids[0])), " ".join(parts)


def _checksum(key, blob):
    return sha256(json.dumps(key, separators=(",", ":")).encode() + blob).digest()


def _load(db, heads, spec, repair=False):
    vectors = {}
    if len(heads)*spec[1]*4 > MAX_BYTES:
        raise SourceError("narrow_scope")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_vectors_v1'").fetchone():
        return vectors
    for doc, head in heads.items():
        row = db.execute("""SELECT vector,checksum FROM document_vectors_v1
            WHERE domain=? AND doc_id=? AND revision=? AND source_sha=? AND chunks_sha=? AND space=?""",
                         (*head, spec[0])).fetchone()
        if row is None:
            continue
        blob, checksum = row
        if (not isinstance(blob, bytes) or len(blob) != spec[1]*4 or
                _checksum((*head, spec[0]), blob) != checksum):
            if repair:
                continue
            raise SourceError("index_integrity")
        vectors[doc] = blob
    return vectors


def _generation(db, domain):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_vectors_v1'").fetchone():
        return []
    return db.execute("""SELECT v.doc_id,v.space,v.checksum FROM document_vectors_v1 v
                         JOIN heads h ON h.source_id=v.domain AND h.doc_id=v.doc_id
                         WHERE v.domain=? ORDER BY v.doc_id""", (domain,)).fetchall()


@contextmanager
def _view(home, token, owner_domain=None, *, memory=None, write=False, session=None):
    """Keep local-file vectors separate from both source SQLite and live text."""
    persist = write and memory is None
    pooled = session is not None and memory is None and not write
    connection = session._read_connection() if pooled else SourceStore(home, readonly=not persist).connect()
    with connection as db:
        db.execute("BEGIN IMMEDIATE" if persist else "BEGIN")
        if owner_domain is not None:
            domain = identity(owner_domain)
            _bind(db, (domain, None, None))
            yield db, db, domain, None
            return
        grant = access.authorize(db, token, allow_files=memory is not None)
        if grant["role"] != "reader":
            raise SourceError("denied")
        if bool(grant.get("in_place")) != (memory is not None):
            raise SourceError("denied")
        if memory is None and not write:
            docs = grant["documents"]
            _bind(db, (grant["domain"], grant["id"], None if docs is None else tuple(docs)))
        transaction = memory if memory is not None and write else nullcontext()
        with transaction, access.read_view(db, grant) as (view, gaps):
            yield view, memory if gaps is not None else db, grant["domain"], gaps


def sync(home, domain, provider, *, batch_size=64, budget=MAX_DOCS, token=None, memory=None, estimate=False):
    """Single active space per document. Optimistic all-or-nothing publish."""
    spec = space(provider)
    if type(batch_size) is not int or not 1 <= batch_size <= 128 or type(budget) is not int or budget < 0:
        raise SourceError("invalid_arguments")
    with _view(home, token, domain, memory=memory) as (db, vectors, scope, gaps):
        heads = _heads(db, scope)
        generation = _generation(db, scope) if gaps is None else None
        cached = _load(vectors, heads, spec, repair=True)
        missing = {k: v for k, v in heads.items() if k not in cached}
        if estimate:
            return dict(space=spec[0], missing=len(missing), reused=len(cached), gaps=gaps or [],
                        vector_bytes=len(heads)*spec[1]*4)
        if len(missing) > budget:
            raise SourceError("vector_budget")
        inputs = [(doc, text) for doc, _, text in _texts(db, missing)]
    rows = []
    calls = 0
    for offset in range(0, len(inputs), batch_size):
        docs, texts = zip(*inputs[offset:offset+batch_size])
        blobs = encode(provider, spec, list(texts), "document")
        calls += 1
        for doc, blob in zip(docs, blobs):
            key = (*heads[doc], spec[0])
            rows.append((*key, blob, _checksum(key, blob)))
    if rows or gaps:
        with _view(home, token, domain, memory=memory, write=True) as (db, vectors, current, issues):
            if (current != scope or issues != gaps or _heads(db, scope) != heads or space(provider) != spec
                    or (gaps is None and _generation(db, scope) != generation)
                    or _load(vectors, heads, spec, repair=True) != cached):
                raise SourceError("conflict")
            vectors.execute(TABLE)
            if gaps is not None:
                vectors.execute("DELETE FROM document_vectors_v1")
                for doc, blob in cached.items():
                    key = (*heads[doc], spec[0])
                    rows.append((*key, blob, _checksum(key, blob)))
            vectors.executemany("INSERT OR REPLACE INTO document_vectors_v1 VALUES(?,?,?,?,?,?,?,?)", rows)
    return dict(space=spec[0], indexed=len(inputs), reused=len(cached), calls=calls,
                vector_bytes=len(heads)*spec[1]*4, **({"gaps": gaps} if gaps is not None else {}))


def _snapshot(domain, heads):
    return sha256(json.dumps([domain, list(heads.values())]).encode()).hexdigest()


def _authorize(db, token):
    db.execute("BEGIN")
    grant = access.authorize(db, token)
    if grant["role"] != "reader":
        raise SourceError("denied")
    if grant["documents"] is not None:
        access.restrict_reads(db, grant["documents"])
    return grant["domain"]


def _encode_queries(queries, provider, spec):
    unique = list(dict.fromkeys(queries))
    encoded = {}
    for offset in range(0, len(unique), 64):
        batch = unique[offset:offset+64]
        encoded.update(zip(batch, encode(provider, spec, batch.copy(), "query"), strict=True))
    return encoded


def _bind(db, scope):
    """One authorized working set per read-only connection. Never cache a grant decision."""
    if hasattr(db, "wb_projection"):
        retrieval._sync_connection_cache(db)
        if db.wb_projection is None or db.wb_projection[0] != scope:
            db.wb_projection = (scope, {})


def _visible_heads(db, domain):
    """Only called inside _view, after authorizing and sampling main.data_version."""
    binding = getattr(db, "wb_projection", None)
    if binding is None:
        return _heads(db, domain)
    scope, cache = binding
    if scope[0] != domain:
        raise SourceError("denied")
    if "heads" not in cache:
        cache["heads"] = _heads(db, domain)
    return cache["heads"]


def _working(db, heads):
    binding = getattr(db, "wb_projection", None)
    if binding is None:
        return {}
    cache = binding[1]
    if cache.get("heads") is not heads:
        raise SourceError("conflict")
    return cache


class _Index:
    """A ranking lease may outlive its cache entry during a reentrant encoder call."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        weakref.finalize(self, self.db.close)


def _matrix(items, dim):
    try:
        import numpy as np
    except ImportError:
        return items
    return np.frombuffer(b"".join(items), dtype="<f4").reshape(-1, dim).astype(np.float64)


def _scores(queries, docs, dim):
    """Optional acceleration. Nothing from a caller runs inside the snapshot."""
    if len(docs) == 0:
        return [[] for _ in queries]
    try:
        import numpy as np
    except ImportError:
        unpack = struct.Struct(f"<{dim}f").unpack
        return ([sum(a*b for a, b in zip(query, unpack(doc))) for doc in docs]
                for query in map(unpack, queries))
    matrix = docs if isinstance(docs, np.ndarray) else _matrix(docs, dim)
    return _matrix(queries, dim) @ matrix.T


def _merge(lexical, dense, method):
    scores = {}
    for ranked in (lexical, dense):
        if not ranked:
            continue
        high, low = ranked[0][1], ranked[-1][1]
        for rank, (doc, value) in enumerate(ranked, 1):
            if method == "rrf":
                contribution = 1 / (60 + rank)
            else:
                contribution = (value - low) / (high - low) if high > low else 1.
            scores[doc] = scores.get(doc, 0.) + .5 * contribution
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def _tokens(text):
    import re
    out = []
    for tok in re.findall(r"[一-鿿]+|[^\W_一-鿿]+", text.casefold()):
        if "一" <= tok[0] <= "鿿":
            if len(tok) == 1:
                out.append(tok)
            else:
                out.extend(tok[i:i+2] for i in range(len(tok) - 1))
        else:
            out.append(tok)
    return out


def search(home, token, queries, provider, *, limit=10, mode="linear", memory=None, session=None):
    """One authorized, bounded document-ranking batch. First refs navigate, not prove."""
    routes = ("bm25", "dense", "rrf", "linear")
    if (mode not in (*routes, "all") or type(limit) is not int or not 1 <= limit <= 100
            or not isinstance(queries, (list, tuple)) or not 1 <= len(queries) <= 512
            or any(not isinstance(q, str) or len(q) > 4096 or not _tokens(q)
                   or len(_tokens(q)) > 256 for q in queries)):
        raise SourceError("invalid_arguments")
    queries = list(queries)
    with _view(home, token, memory=memory, session=session) as (db, cache, domain, gaps):
        spec = None if mode == "bm25" else space(provider)
        heads = _visible_heads(db, domain)
        snapshot = _snapshot(domain, heads)
        work = _working(db, heads)
        if spec:
            if work.get("document_space") != spec:
                vectors = _load(cache, heads, spec)
                if len(vectors) != len(heads):
                    raise SourceError("vectors_incomplete")
                work["document_matrix"] = _matrix(list(vectors.values()), spec[1])
                work["document_space"] = spec
            matrix = work["document_matrix"]
        need_index = mode != "dense" and "document_index" not in work
        if need_index or "document_refs" not in work:
            documents = list(_texts(db, heads))
            work["document_refs"] = {k: ref for k, ref, _ in documents}
    refs = work["document_refs"]
    encoded = _encode_queries(queries, provider, spec) if spec and heads else {}
    if encoded:
        similarities = _scores([encoded[q] for q in queries], matrix, spec[1])
    else:
        similarities = [None] * len(queries)
    output = []
    if need_index:
        lease = _Index()
        lease.db.execute("CREATE VIRTUAL TABLE lex USING fts5(doc UNINDEXED, terms, tokenize='porter unicode61')")
        lease.db.executemany("INSERT INTO lex VALUES(?,?)", ((k, " ".join(_tokens(t))) for k, _, t in documents))
        lease.db.commit()
        work["document_index"] = lease
    if mode != "dense":
        index = work["document_index"].db
    for q, scores in zip(queries, similarities, strict=True):
        lexical, dense = [], []
        if mode != "dense":
            expr = " OR ".join('"' + w + '"' for w in dict.fromkeys(_tokens(q)))
            lexical = index.execute("""SELECT doc,-bm25(lex) FROM lex WHERE lex MATCH ?
                ORDER BY bm25(lex),doc LIMIT 100""", (expr,)).fetchall()
        if scores is not None:
            dense = sorted(zip(heads, map(float, scores)), key=lambda x: (-x[1], x[0]))[:100]
        ranks = {k: {doc: j for j, (doc, _) in enumerate(rows, 1)}
                 for k, rows in (("bm25", lexical), ("dense", dense))}
        methods = {}
        for method in routes if mode == "all" else [mode]:
            ranked = {"bm25": lexical, "dense": dense}.get(method)
            if ranked is None:
                ranked = _merge(lexical, dense, method)
            methods[method] = [
                dict(doc_id=doc, first_ref=refs[doc], score=value,
                     bm25_rank=ranks["bm25"].get(doc), dense_rank=ranks["dense"].get(doc))
                for doc, value in ranked[:limit]]
        output.append(methods)
    # Do not return a batch if scope or visible heads changed while ranking.
    with _view(home, token, memory=memory, session=session) as (db, _, current, issues):
        if current != domain or issues != gaps or _visible_heads(db, domain) != heads:
            raise SourceError("conflict")
    return dict(schema="document-search/1", status="unverified_candidate", snapshot=snapshot,
                **({"gaps": gaps} if gaps is not None else {}),
                space=spec[0] if spec else None, visible_documents=len(heads),
                query_vectors=len(encoded), results=output)


def related(home, token, ref, provider, *, limit=5, mode="linear", session=None):
    """Use a current, authorized source passage for retrieval. Never promote a hit."""
    from . import candidates
    if type(limit) is not int or not 1 <= limit <= 20 or mode not in ("bm25", "dense", "linear", "rrf"):
        raise SourceError("invalid_arguments")
    with _view(home, token, session=session) as (db, _, domain, _):
        source = Reference.parse(ref)
        if source.domain != domain:
            raise SourceError("denied")
        resolved = retrieval._resolve(db, ref, domain, "local")
        if resolved["status"] != "ok":
            raise SourceError(resolved["status"])
        text = resolved["text"]
    # Query only the scoped anchor. The encoder receives no neighbour texts.
    query = text if len(_tokens(text)) <= 256 else " ".join(_tokens(text)[:256])
    result = search(home, token, [query], provider, limit=limit+1, mode=mode, session=session)
    with _view(home, token, session=session) as (db, _, domain, _):
        heads = _visible_heads(db, domain)
        if _snapshot(domain, heads) != result["snapshot"]:
            raise SourceError("conflict")
        if retrieval._resolve(db, ref, domain, "local")["status"] != "ok":
            raise SourceError("stale")
        visible = set(heads)
        doc = candidates._anchor_doc(db, domain, visible, ref)
        prepared = candidates._neighbors(db, domain, visible, _working(db, heads), doc)
        leads = candidates._rank(db, domain, prepared, doc, ref, limit=25)
    bridges = {r["target_doc"]: r for r in leads["candidates"]}
    ranked = [r for r in result["results"][0][mode] if r["doc_id"] != source.doc_id]
    ranked = ranked[:limit]
    # A document-level structural lead may originate in another passage.
    # Preserve its actual source_ref rather than claiming the anchor said it.
    result.update(schema="related-documents/1", anchor=ref, mode=mode,
                  structural_truncated=leads["truncated"],
                  matched_bridges=sum(hit["doc_id"] in bridges for hit in ranked),
                  results=[dict(hit, bridge=bridges.get(hit["doc_id"])) for hit in ranked])
    return result
