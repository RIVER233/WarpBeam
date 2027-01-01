"""Content-keyed passage vectors. Evidence always binds to the live revision."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from itertools import groupby
from operator import itemgetter

from . import prepared, selection, projection as base
from .contracts import SourceError
from .contracts.evidence import Reference

TABLE = """CREATE TABLE IF NOT EXISTS passage_vectors_v1 (
    domain TEXT NOT NULL, doc_id TEXT NOT NULL, content TEXT NOT NULL,
    space TEXT NOT NULL, vector BLOB NOT NULL, checksum BLOB NOT NULL,
    PRIMARY KEY(domain,doc_id,content)
)"""
MAX_ROWS = 60000


def _key(text):
    return sha256(text.encode()).hexdigest()


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='passage_vectors_v1'").fetchone()


def invalidate(db, domain, doc, passages):
    """Called before head replacement under the same write lock."""
    if not _installed(db):
        return
    if not passages:
        db.execute("DELETE FROM passage_vectors_v1 WHERE domain=? AND doc_id=?", (domain, doc))
        return
    keep = {_key(p.text) for p in passages}
    previous = db.execute("SELECT content FROM passage_vectors_v1 WHERE domain=? AND doc_id=?",
                          (domain, doc)).fetchall()
    db.executemany("DELETE FROM passage_vectors_v1 WHERE domain=? AND doc_id=? AND content=?",
                   ((domain, doc, content) for content, in previous if content not in keep))


def _space(provider):
    model, dim = base.space(provider)
    return sha256(("passage/1:" + model).encode()).hexdigest(), dim


def _materialize(db, heads, spec=None):
    chunks, unique = [], {}
    for doc, ref, text in base._texts(db, heads, split=True):
        key = (doc, _key(text))
        chunks.append((doc, ref, text, key))
        unique[key] = text
        if len(chunks) > MAX_ROWS or (spec and len(chunks)*spec[1]*4 > base.MAX_BYTES):
            raise SourceError("narrow_scope")
    return chunks, unique


def _cache(db, domain, heads, spec, repair=False):
    existing, generation = {}, {}
    if not _installed(db):
        return existing, generation
    for doc in heads:
        for content, space, blob, check in db.execute(
                "SELECT content,space,vector,checksum FROM passage_vectors_v1 WHERE domain=? AND doc_id=?",
                (domain, doc)):
            generation[doc, content] = (space, check)
            if space != spec[0]:
                continue
            if (not isinstance(blob, bytes) or len(blob) != spec[1]*4 or
                    base._checksum((domain, doc, content, space), blob) != check):
                if repair:
                    continue
                raise SourceError("index_integrity")
            existing[doc, content] = blob
    return existing, generation


def sync(home, domain, provider, *, budget=MAX_ROWS, batch_size=128, token=None, memory=None, estimate=False):
    if type(budget) is not int or budget < 0 or type(batch_size) is not int or not 1 <= batch_size <= 128:
        raise SourceError("invalid_arguments")
    spec = _space(provider)
    raw = base.space(provider)
    with base._view(home, token, domain, memory=memory) as (db, vectors, scope, gaps):
        heads = base._heads(db, scope)
        receipts = prepared.receipts(db, scope, heads) if gaps is None else {}
        ready = {d: row for d, row in receipts.items() if row[0] == spec[0]}
        pending = {doc: head for doc, head in heads.items() if doc not in ready}
        chunks, unique = _materialize(db, pending, spec)
        n = len(chunks) + sum(row[2] for row in ready.values())
        count = len(unique) + sum(row[3] for row in ready.values())
        size = sum(len(c[2].encode()) for c in chunks) + sum(row[4] for row in ready.values())
        if n > MAX_ROWS or n*spec[1]*4 > base.MAX_BYTES or size > base.MAX_BYTES:
            raise SourceError("narrow_scope")
        cached, generation = _cache(vectors, scope, pending, spec, repair=True)
        missing = [key for key in unique if key not in cached]
        if estimate:
            return dict(space=spec[0], missing=len(missing), reused=count-len(missing),
                        gaps=gaps or [], vector_bytes=count*spec[1]*4)
        if len(missing) > budget:
            raise SourceError("vector_budget")
    fresh = []
    calls = 0
    for offset in range(0, len(missing), batch_size):
        keys = missing[offset:offset+batch_size]
        vectors = base.encode(provider, raw, [unique[k] for k in keys], "document")
        calls += 1
        for (doc, content), blob in zip(keys, vectors, strict=True):
            fields = (scope, doc, content, spec[0])
            fresh.append((*fields, blob, base._checksum(fields, blob)))
    rows = list(prepared.prepare(pending, chunks, spec[0])) if gaps is None and pending else []
    if fresh or rows or gaps or (gaps is not None and generation.keys() - unique.keys()):
        with base._view(home, token, domain, memory=memory, write=True) as (db, vectors, current, issues):
            if (current != scope or issues != gaps or base._heads(db, scope) != heads or _space(provider) != spec
                    or (issues is None and prepared.receipts(db, scope, heads) != receipts)
                    or _cache(vectors, scope, pending, spec, repair=True) != (cached, generation)):
                raise SourceError("conflict")
            if rows and _materialize(db, pending, spec)[0] != chunks:
                raise SourceError("conflict")
            vectors.execute(TABLE)
            if gaps is not None:
                vectors.execute("DELETE FROM passage_vectors_v1")
                for doc, content in unique.keys() & cached.keys():
                    fields = (scope, doc, content, spec[0])
                    blob = cached[doc, content]
                    fresh.append((*fields, blob, base._checksum(fields, blob)))
            vectors.executemany("INSERT OR REPLACE INTO passage_vectors_v1 VALUES(?,?,?,?,?,?)", fresh)
            prepared.publish(vectors, rows)
    return dict(space=spec[0], passages=n, unique=count, indexed=len(missing),
                reused=count-len(missing), calls=calls, vector_bytes=count*spec[1]*4,
                **({"gaps": gaps} if gaps is not None else {}))


_STOP = frozenset("a an and any are as at be by between but can did do does each for from had has have how "
                  "in into is it its more of on or other same that the their these they this to was were "
                  "what when where which who why will with would according".split())


def _words(query):
    return list(dict.fromkeys(w for w in base._tokens(query) if w not in _STOP))


def _match(index, words):
    if not words:
        return []
    expr = " OR ".join('"' + word + '"' for word in words)
    return index.execute("""SELECT doc,-bm25(lex) FROM lex WHERE lex MATCH ?
                          ORDER BY bm25(lex),doc LIMIT 100""", (expr,)).fetchall()


def _blend(lex, dense, supplement=()):
    fixed = [d for d, _ in lex[:7]]
    scores = defaultdict(float)
    for rows, weight in ((lex, .65), (dense, .35), (supplement, .3)):
        if rows:
            high, low = rows[0][1], rows[-1][1]
            for doc, score in rows:
                scores[doc] += weight * ((score-low)/(high-low) if high > low else 1.)
    ranked = sorted(scores, key=lambda d: (-scores[d], d))
    return fixed + [d for d in ranked if d not in fixed]


def _rank(index, chunks, bounds, text, cos, terms, limit, mode, exclude, context=None):
    query = list(dict.fromkeys(base._tokens(text)))
    words = _words(text)
    lex = [(d, s) for d, s in _match(index, query) if d != exclude]
    dense = []
    if cos is not None:
        # Sorted documents occupy contiguous runs. Reduce before top-k to
        # prevent a single long document from monopolizing passage slots.
        try:
            import numpy as np
        except ImportError:
            maxima = [max(cos[i:j]) for i, j in bounds.values()]
        else:
            maxima = np.maximum.reduceat(cos, [i for i, _ in bounds.values()]) if bounds else []
        dense = sorted(((d, float(s)) for d, s in zip(bounds, maxima) if d != exclude),
                       key=lambda p: (-p[1], p[0]))[:100]
    picked, inflected = {}, {}
    def locate(doc):
        if doc not in picked:
            i, j = bounds[doc]
            if cos is not None:
                pos = max(range(i, j), key=cos.__getitem__)
            else:
                pos = max(range(i, j), key=lambda n: len(terms[n].intersection(words)))
                if words and terms[pos].isdisjoint(words):
                    # Porter can match a different spelling. Ask the same FTS row for
                    # one actual hit before fixing the passage and its reading budget.
                    expr = " OR ".join('"' + w + '"' for w in words)
                    hit = index.execute("""SELECT snippet(lex,1,'','','',1) FROM lex
                                           WHERE doc=? AND lex MATCH ?""", (doc, expr)).fetchone()
                    if hit:
                        pos = next((n for n in range(i, j) if hit[0] in terms[n]), pos)
                        inflected[doc] = hit[0]
            picked[doc] = pos
        return picked[doc]

    covered = set()
    if mode in ("all", "coverage"):
        for doc, _ in lex[:7]:
            covered.update(terms[locate(doc)])
    residual = [w for w in words if w not in covered][:24]
    extra = [(d, s) for d, s in _match(index, residual) if d != exclude] if mode in ("all", "coverage") else []
    orders = dict(bm25=[d for d, _ in lex], passage=[d for d, _ in dense],
                  linear=[d for d, _ in base._merge(lex, dense, "linear")],
                  protected=_blend(lex, dense), coverage=_blend(lex, dense, extra))
    lex_rank = {d: i for i, (d, _) in enumerate(lex, 1)}
    dense_rank = {d: i for i, (d, _) in enumerate(dense, 1)}
    more = {d for d, _ in extra}
    output = {}
    for route in orders if mode == "all" else [mode]:
        rows = []
        for doc in orders[route][:limit]:
            pos = locate(doc)
            rows.append(dict(doc_id=doc, ref=chunks[pos][1], ordinal=pos - bounds[doc][0],
                             bm25_rank=lex_rank.get(doc),
                             passage_rank=dense_rank.get(doc),
                             supplemental=route == "coverage" and doc in more))
        if context is not None:
            tokens, lengths, bridge, reranker, flexible = context
            baseline = [locate(h["doc_id"]) for h in rows]
            groups = [(pos,) if h["doc_id"] in inflected else range(*bounds[h["doc_id"]])
                      for h, pos in zip(rows, baseline)]
            if bridge or flexible:
                from .evidence_review import refine
                chosen, names = refine(text, groups, tokens, lengths, cos, baseline, _STOP, chunks, reranker, flexible)
            else:
                chosen = selection.select(text, groups, tokens, lengths, cos, baseline, _STOP)
            if flexible:
                by_doc = {hit["doc_id"]:hit for hit in rows}
                rows = [dict(by_doc[chunks[i][0]]) for i in chosen]
            for hit, old, pos in zip(rows, baseline, chosen, strict=True):
                if bridge:
                    hit["shared_names"] = names[pos]
                hit.update(ref=chunks[pos][1], ordinal=pos - bounds[hit["doc_id"]][0],
                           text=chunks[pos][2], original_chars=lengths[old],
                           matched_terms=([inflected[hit["doc_id"]]] if hit["doc_id"] in inflected
                                          else [w for w in words if w in terms[pos]][:12]))
        output[route] = rows
    return output


def _block_hits(index, chunks, query, cosine, limit):
    from heapq import nlargest
    from .fusion import fuse_blocks
    q_terms = _words(query)
    expr = " OR ".join('"' + word + '"' for word in q_terms)
    lex = index.execute("""SELECT rowid-1,-bm25(blocks) FROM blocks WHERE blocks MATCH ?
                         ORDER BY bm25(blocks),rowid LIMIT 100""",(expr,)).fetchall() if expr else []
    dense = [(i, float(cosine[i])) for i in nlargest(100, range(len(chunks)), key=cosine.__getitem__)]
    docs, shingles, block_tokens, raw_seqs = {}, {}, {}, {}
    for i, _ in lex + dense:
        docs[i] = chunks[i][0]
        seq = base._tokens(chunks[i][2])
        raw_seqs[i] = seq
        block_tokens[i] = set(seq)
        shingles[i] = set(zip(seq, seq[1:], seq[2:]))
    qset = set(q_terms)
    clauses = [set(_words(part)) & qset for part in selection._SPLIT.split(query)]
    selected = fuse_blocks(
        lex, dense, docs, shingles, limit=limit,
        query_terms=q_terms, block_tokens=block_tokens, raw_tokens=block_tokens,
        raw_seqs=raw_seqs, clauses=clauses,
    )
    return {"blocks":[dict(doc_id=docs[i],ref=chunks[i][1],text=chunks[i][2]) for i in selected]}


def _require_graph(db, token, owner_domain):
    if owner_domain is None:
        from . import access
        grant = access.authorize(db, token)
        if (not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='graph_access'").fetchone()
                or not db.execute("SELECT 1 FROM graph_access WHERE grant_id=?", (grant["id"],)).fetchone()):
            raise SourceError("denied")


class _Terms(list):
    """Defer splitting and hashing tokens until a scoring route needs the set."""

    def __getitem__(self, pos):
        value = super().__getitem__(pos)
        if isinstance(value, str):
            value = set(value.split())
            self[pos] = value
        return value


def _load_parts(db, vectors, domain, heads, work, spec, mode):
    stamps = prepared.receipts(db, domain, heads)
    old = work.pop("previous", {})
    if old.get("lex_mode") != mode or mode[0] or old.get("passage_space") != spec:
        old = {}
    reuse = {doc for doc in stamps if old.get("stamps", {}).get(doc) == stamps[doc]
             and heads[doc] == old["heads"].get(doc)}
    pending = {d: h for d, h in heads.items() if d not in reuse}
    fresh, unique = _materialize(db, pending, spec)
    size = sum(len(c[2].encode()) for c in fresh) + sum(stamps[d][4] for d in reuse)
    n = len(fresh) + sum(stamps[d][2] for d in reuse)
    if n > MAX_ROWS or size > base.MAX_BYTES or (spec and n*spec[1]*4 > base.MAX_BYTES):
        raise SourceError("narrow_scope")
    if reuse and len(reuse) == len(heads) == len(old["heads"]):
        for key in ("chunks", "stamps", "lex", "lex_mode", "passage_space", "passage_matrix"):
            if key in old:
                work[key] = old[key]
        return
    if reuse:
        previous = old["chunks"][0]
        bounds = old["lex"][1]
        changed = {d: list(rows) for d, rows in groupby(fresh, key=itemgetter(0))}
        chunks = []
        for doc in heads:
            if doc in reuse:
                i, j = bounds[doc]
                chunks.extend(previous[i:j])
            else:
                chunks.extend(changed[doc])
    else:
        chunks = fresh
    work["chunks"] = chunks, {row[3] for row in chunks}, {row[1] for row in chunks}
    work["stamps"] = stamps
    # Without a receipt we always read and verify the actual rows first.
    # Lexical-only libraries can still keep postings for byte-identical passages.
    lexical_reuse = reuse.copy()
    if old and not spec:
        spans = old["lex"][1]
        for doc, group in groupby(fresh, key=itemgetter(0)):
            if doc in spans:
                i, j = spans[doc]
                if old["chunks"][0][i:j] == list(group):
                    lexical_reuse.add(doc)
    work["word_rows"] = prepared.lexical(db, pending, stamps) if not mode[0] else {}
    if lexical_reuse:
        work["patch"] = old["lex"], lexical_reuse
    if spec and reuse:
        cached, _ = _cache(vectors, domain, pending, spec)
        if unique.keys() - cached.keys():
            raise SourceError("vectors_incomplete")
        matrix = old["passage_matrix"]
        updated = base._matrix([cached[c[3]] for c in fresh], spec[1])
        # Copy contiguous runs, never mutate a matrix held by a reentrant encoder.
        pieces = []
        offset = 0
        for doc in heads:
            if doc in reuse:
                i, j = bounds[doc]
                pieces.append(matrix[i:j])
            else:
                end = offset + len(changed[doc])
                pieces.append(updated[offset:end])
                offset = end
        if isinstance(matrix, list):
            work["passage_matrix"] = [row for piece in pieces for row in piece]
        else:
            import numpy as np
            work["passage_matrix"] = np.concatenate(pieces)
        work["passage_space"] = spec


def _lexical(chunks, blocks, localize, word_rows, patch):
    lease = base._Index()
    index = lease.db
    bounds = {}
    terms, tokens, lengths = _Terms(), [], []
    if blocks:
        index.execute("CREATE VIRTUAL TABLE blocks USING fts5(body, tokenize='porter unicode61')")
        index.executemany("INSERT INTO blocks(rowid,body) VALUES(?,?)",
                          ((i+1, row[2]) for i, row in enumerate(chunks)))
    else:
        reuse = set()
        if patch:
            (previous, spans, old_terms, old_tokens, old_lengths), reuse = patch
            previous.db.backup(index)
            index.executemany("DELETE FROM lex WHERE rowid=?",
                              ((previous.rows[d],) for d in spans if d not in reuse))
            lease.rows = {d: previous.rows[d] for d in reuse}
        else:
            index.execute("CREATE VIRTUAL TABLE lex USING fts5(doc UNINDEXED, terms, tokenize='porter unicode61')")
            lease.rows = {}
        for doc, group in groupby(chunks, key=itemgetter(0)):
            start = len(terms)
            if doc in reuse:
                i, j = spans[doc]
                terms.extend(old_terms[i:j])
                tokens.extend(old_tokens[i:j])
                lengths.extend(old_lengths[i:j])
            else:
                bodies = [row[2] for row in group]
                lines = word_rows[doc].split("\n") if doc in word_rows else [
                    " ".join(base._tokens(body)) for body in bodies]
                if len(lines) != len(bodies):
                    raise SourceError("index_integrity")
                terms.extend(lines)
                tokens.extend([w for w in line.split() if w not in _STOP] if localize else () for line in lines)
                lengths.extend(map(len, bodies))
                lease.rows[doc] = index.execute("INSERT INTO lex(doc,terms) VALUES(?,?)",
                                               (doc, " ".join(lines))).lastrowid
            bounds[doc] = (start, len(terms))
    index.commit()
    return lease, bounds, terms, tokens, lengths


def search(home, token, queries, provider, *, mode="linear", limit=10, owner_domain=None, anchor=None,
           localize=False, bridges=False, reranker=None, flexible=False, reviewed=False, memory=None, session=None):
    if (type(flexible) is not bool or (flexible and not localize)
            or type(reviewed) is not bool or (reviewed and not localize)):
        raise SourceError("invalid_arguments")
    if (type(bridges) is not bool or (reranker is not None and not bridges)
            or (bridges and not localize)):
        raise SourceError("invalid_arguments")
    if mode == "blocks" and (localize or anchor or type(limit) is not int or limit > 10):
        raise SourceError("invalid_arguments")
    if type(localize) is not bool or (localize and (mode == "all" or type(limit) is not int or limit > 10)):
        raise SourceError("invalid_arguments")
    if (mode not in ("blocks", "bm25", "passage", "linear", "protected", "coverage", "all")
            or type(limit) is not int or not 1 <= limit <= 100
            or not isinstance(queries, (list, tuple)) or not 1 <= len(queries) <= 512
            or any(not isinstance(q, str) or len(q) > 4096 or not 1 <= len(base._tokens(q)) <= 256 for q in queries)):
        raise SourceError("invalid_arguments")
    queries = list(queries)
    with base._view(home, token, owner_domain, memory=memory, session=session) as (db, vectors, domain, gaps):
        heads = base._visible_heads(db, domain)
        if reviewed:
            _require_graph(db, token, owner_domain)
        spec = None if mode == "bm25" else _space(provider)
        work = base._working(db, heads)
        if "chunks" not in work:
            _load_parts(db, vectors, domain, heads, work, spec, (mode == "blocks", localize))
        chunks, keys, refs = work["chunks"]
        if spec and len(chunks)*spec[1]*4 > base.MAX_BYTES:
            raise SourceError("narrow_scope")
        exclude = None
        if anchor:
            parsed = Reference.parse(anchor)
            if parsed.domain != domain or parsed.doc_id not in heads:
                raise SourceError("denied")
            if anchor not in refs:
                raise SourceError("stale")
            exclude = parsed.doc_id
        if spec:
            if work.get("passage_space") != spec:
                cached, _ = _cache(vectors, domain, heads, spec)
                if keys - cached.keys():
                    raise SourceError("vectors_incomplete")
                work["passage_matrix"] = base._matrix([cached[k] for _, _, _, k in chunks], spec[1])
                work["passage_space"] = spec
            docs = work["passage_matrix"]
    encoded = {}
    if spec and chunks:
        encoded = base._encode_queries(queries, provider, base.space(provider))
        if _space(provider) != spec:
            raise SourceError("invalid_vectors")
    blocks = mode == "blocks"
    if work.get("lex_mode") != (blocks, localize):
        work["lex"] = _lexical(chunks, blocks, localize, work.pop("word_rows", {}),
                               work.pop("patch", None))
        work["lex_mode"] = (blocks, localize)
    lease, bounds, terms, tokens, lengths = work["lex"]
    index = lease.db
    results = []
    for start in range(0, len(queries), 64):
        batch = queries[start:start+64]
        if encoded:
            scores = base._scores([encoded[q] for q in batch], docs, spec[1])
        else:
            scores = [[] for _ in batch] if spec else [None] * len(batch)
        for q, cos in zip(batch, scores, strict=True):
            if mode == "blocks":
                results.append(_block_hits(index, chunks, q, cos, limit))
                continue
            results.append(_rank(index, chunks, bounds, q, cos, terms, limit, mode, exclude,
                                 (tokens, lengths, bridges, reranker, flexible) if localize else None))
    with base._view(home, token, owner_domain, memory=memory, session=session) as (db, _, current, issues):
        if current != domain or issues != gaps or base._visible_heads(db, domain) != heads:
            raise SourceError("conflict")
        if reviewed:
            from . import graph, graph_view
            _require_graph(db, token, owner_domain)
            view = graph_view._Visible(db, domain) if graph._installed(db) else None
            for result in results:
                for hit in result[mode]:
                    hit["reviewed_links"] = []
                    if view is not None:
                        for link in view.links(ref=hit["ref"]):
                            if link["decision"] == "accepted":
                                hit["reviewed_links"].append({key:link[key] for key in
                                    ("id","left","kind","right","stance","source","target","condition")})
                            if len(hit["reviewed_links"]) == 10:
                                break
    return dict(schema="passage-search/1", status="unverified_candidate",
                snapshot=base._snapshot(domain, heads), visible_documents=len(heads),
                **({"gaps": gaps} if gaps is not None else {}),
                query_vectors=len(encoded), space=spec[0] if spec else None, results=results)


def _provenance_step(src_doc, cand):
    if cand["source_doc"] == src_doc:
        return dict(
            from_doc=cand["source_doc"], from_ref=cand["source_ref"],
            to_doc=cand["target_doc"], to_ref=cand["target_ref"],
            signal=cand["signal"], bridge=cand["bridge"],
            source_quote=cand.get("source_quote", ""), target_quote=cand.get("target_quote", ""),
        )
    return dict(
        from_doc=cand["target_doc"], from_ref=cand["target_ref"],
        to_doc=cand["source_doc"], to_ref=cand["source_ref"],
        signal=cand["signal"], bridge=cand["bridge"],
        source_quote=cand.get("target_quote", ""), target_quote=cand.get("source_quote", ""),
    )


def _provenance_neighbors(db, domain, visible, prepared, anchor_ref, *, directions=False,
                          citation_direction=None, bounds=None):
    """Return ordered provenance-backed 1-hop steps (direct citation or matched definition, no homonyms)."""
    from . import candidates

    doc_id = candidates._anchor_doc(db, domain, visible, anchor_ref)
    incident = candidates._neighbors(db, domain, visible, prepared, doc_id)
    if citation_direction:
        # Filter before pair grouping. A reciprocal citation at the anchor
        # can otherwise hide the requested direction between the same papers.
        live, buckets, support = incident
        role = "cite" if citation_direction == "outgoing" else "self"
        incident = live, {k: v for k, v in buckets.items()
                          if k[0] != "citation" or v[doc_id][3] == role}, support
    found = candidates._rank(db, domain, incident, doc_id, anchor_ref)
    if bounds is not None and found["truncated"]:
        bounds["neighbor_limit"] = True
    blocked = {
        (c["target_doc"] if c["source_doc"] == doc_id else c["source_doc"])
        for c in found["excluded_homonyms"]
        if doc_id in (c["source_doc"], c["target_doc"])
    }
    exact_steps = {}
    doc_steps = {}
    for c in found["candidates"]:
        if doc_id not in (c["source_doc"], c["target_doc"]):
            continue
        if not (c.get("direct_citation") or c.get("definition_match") == "matched"):
            continue
        step = _provenance_step(doc_id, c)
        other = step["to_doc"]
        if other == doc_id or other in blocked or other not in visible:
            continue
        if directions:
            direction = "undirected"
            if c["direct_citation"]:
                roles = incident[1][("citation", c["bridge_key"])]
                direction = {("cite", "self"): "outgoing", ("self", "cite"): "incoming"}.get(
                    (roles[doc_id][3], roles[other][3]), "ambiguous")
            step["direction"] = direction
        if anchor_ref is not None and step["from_ref"] == anchor_ref:
            exact_steps.setdefault(other, step)
        else:
            doc_steps.setdefault(other, step)
    ordered = dict(exact_steps)
    for other, step in doc_steps.items():
        ordered.setdefault(other, step)
    return ordered


def _explore_order(limit, hops, hop1, hop2, hits):
    """Original priority prefixes, followed by retrieval and structural backfill."""
    first, second = list(hop1), list(hop2)
    n1, n2 = (limit + 1) // 2, 0
    if hops == 1 and not hits:
        n1 = limit
    if hops == 2 and second:
        n1 = max(1, limit // 2)
        n2 = max(1, limit - n1 - int(bool(hits) and limit >= 3))
    return list(dict.fromkeys(first[:n1] + second[:n2] + list(hits) + first + second))[:limit]


def _balanced_order(limit, hop1, hop2, hits, focused):
    """Share the one-hop prefix across depths. A question takes priority over exploration."""
    prefix = [] if focused else (list(hop1) + list(hop2))[:(limit + 1) // 2]
    reasons = {}
    for doc in prefix:
        reasons[doc] = "direct" if doc in hop1 else "expansion"
    for doc in hits:
        reasons.setdefault(doc, "retrieval")
    for doc in (*hop1, *hop2):
        reasons.setdefault(doc, "backfill")
    return reasons


def _pool_paths(paths, hits):
    """Take one endpoint per bridge before going deeper. Routes are not votes."""
    ranks = {doc: i for i, doc in enumerate(hits)}

    def key(doc):
        return min(i for i, _ in paths[doc]), ranks.get(doc, len(ranks))

    def route(pair):
        i, path = pair
        return ranks.get(path[0]["to_doc"], len(ranks)), i

    return {doc: min(paths[doc], key=route)[1] for doc in sorted(paths, key=key)}


def investigate(home, token, ref, provider=None, *, owner_domain=None, limit=3, structural=True, hops=1,
                ranking="explore", query=None, session=None):
    """Pair passages for review with optional 1-hop or 2-hop provenance expansion. Never writes graph_links."""
    from . import retrieval

    if (type(limit) is not int or not 1 <= limit <= 10 or type(structural) is not bool
            or type(hops) is not int or hops not in (0, 1, 2)
            or not isinstance(ranking, str) or ranking not in ("explore", "balanced")
            or (query is not None and (not isinstance(query, str) or len(query) > 4096
                                       or not 1 <= len(base._tokens(query)) <= 256))):
        raise SourceError("invalid_arguments")
    focused = query is not None
    balanced = ranking == "balanced"
    with base._view(home, token, owner_domain, session=session) as (db, _, domain, _):
        heads = base._visible_heads(db, domain)
        src = Reference.parse(ref)
        if src.domain != domain or src.doc_id not in heads:
            raise SourceError("denied")
        anchor = retrieval._resolve(db, ref, domain, "investigate")
        if anchor["status"] != "ok":
            raise SourceError("stale")
        if not focused:
            query = anchor["text"][:4096]
            if len(base._tokens(query)) > 256:
                query = " ".join(base._tokens(query)[:256])[:4096]
    mode = "linear" if provider is not None else "bm25"
    hits = []
    if base._tokens(query):
        run = search(home, token, [query], provider, mode=mode, limit=limit,
                     owner_domain=owner_domain, anchor=ref, session=session)
        if run["snapshot"] != base._snapshot(domain, heads):
            raise SourceError("conflict")
        hits = run["results"][0][mode]
    with base._view(home, token, owner_domain, session=session) as (db, _, current, _):
        current_heads = base._visible_heads(db, current)
        if current != domain or current_heads != heads:
            raise SourceError("conflict")
        visible = set(heads)
        hop1 = {}
        hop2 = {}
        paths = defaultdict(list)
        by_doc = {h["doc_id"]: h for h in hits}
        if structural and hops >= 1:
            prepared = base._working(db, current_heads)
            options = {"directions": True} if balanced else {}
            hop1 = _provenance_neighbors(db, domain, visible, prepared, ref, **options)
            if hops >= 2 and hop1:
                for step1 in list(hop1.values())[:5]:
                    b_check = retrieval._resolve(db, step1["to_ref"], domain, "investigate")
                    if b_check["status"] != "ok":
                        continue
                    neighbors = _provenance_neighbors(db, domain, visible, prepared, step1["to_ref"], **options)
                    novel = (d for d in neighbors if d != src.doc_id and d not in hop1)
                    for i, doc in enumerate(novel):
                        paths[doc].append((i, [step1, neighbors[doc]]))
                if balanced:
                    hop2 = _pool_paths(paths, by_doc)
                else:
                    hop2 = {d: routes[0][1] for d, routes in paths.items()}
        original = _explore_order(limit, hops, hop1, paths, by_doc)
        if balanced:
            reasons = _balanced_order(limit, hop1, hop2, by_doc, focused)
            order = list(reasons)[:limit]
        else:
            order = original
        rows = []
        for doc in order:
            if doc in hop1:
                path = [hop1[doc]]
                target = hop1[doc]["to_ref"]
                sig = hop1[doc]["signal"]
                bridge_label = hop1[doc]["bridge"]
                row_hops = 1
            elif doc in hop2:
                path = hop2[doc]
                target = path[-1]["to_ref"]
                sig = path[-1]["signal"]
                bridge_label = " -> ".join(step["bridge"] for step in path)
                row_hops = 2
            else:
                path = []
                target = by_doc[doc]["ref"]
                sig = mode
                bridge_label = None
                row_hops = 0
            for step in path:
                for check_ref in (step["from_ref"], step["to_ref"]):
                    st = retrieval._resolve(db, check_ref, domain, "investigate")
                    if st["status"] != "ok":
                        raise SourceError("index_integrity")
            item = retrieval._resolve(db, target, domain, "investigate")
            if item["status"] != "ok" or Reference.parse(target).doc_id != doc:
                raise SourceError("index_integrity")
            rows.append(dict(doc_id=doc, ref=target, text=item["text"],
                             signal=sig, bridge=bridge_label, hops=row_hops, path=path,
                             status="needs_review" if path else "insufficient_evidence"))
            if balanced:
                rows[-1]["selection"] = reasons[doc]
            if (balanced or focused) and doc in by_doc:
                match = by_doc[doc]["ref"]
                if match != target and (Reference.parse(match).doc_id != doc or
                        retrieval._resolve(db, match, domain, "investigate")["status"] != "ok"):
                    raise SourceError("index_integrity")
                rows[-1].update(match_ref=match, match_rank=list(by_doc).index(doc) + 1)
    has_prov = any(row["path"] for row in rows)
    return dict(schema="investigate/1", ref=ref, text=anchor["text"], mode=mode, hops=hops if structural else 0,
                status="needs_review" if has_prov else "insufficient_evidence",
                **({"ranking": ranking, "displaced": [d for d in original if d not in order]} if balanced else {}),
                snapshot=base._snapshot(domain, heads), results=rows)


INVESTIGATE_TOOL = "investigate_evidence"
_MCP_HOPS, _MCP_LIMIT = 2, 5
INVESTIGATE_SCHEMA = {
    "name": INVESTIGATE_TOOL,
    "description": "Find unverified leads from a live ref (hops=0 for BM25 only). "
                   "Resolve both refs per step and check citation direction. "
                   "This snapshot cannot pin resolve_evidence.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["ref"],
        "properties": {
            "ref": {"type": "string"},
            "hops": {"type": "integer", "enum": [0, 1, 2], "default": _MCP_HOPS},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": _MCP_LIMIT},
        },
    },
    "annotations": {"readOnlyHint": True},
}


def investigate_tool(home, token, args, *, session=None):
    """Scoped, read-only 0/1/2-hop passage investigation for MCP and agent tool calls."""
    if not isinstance(args, dict) or "ref" not in args or (args.keys() - INVESTIGATE_SCHEMA["inputSchema"]["properties"].keys()):
        raise SourceError("invalid_arguments")
    ref = args["ref"]
    if not isinstance(ref, str) or not ref:
        raise SourceError("invalid_arguments")
    return investigate(home, token, ref, limit=args.get("limit", _MCP_LIMIT), hops=args.get("hops", _MCP_HOPS), session=session)
