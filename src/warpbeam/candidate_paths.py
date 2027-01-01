"""Rank query matches and unreviewed citation chains on one visible revision set."""
from __future__ import annotations

from . import candidates, passage_index, projection as base, retrieval
from .contracts import SourceError
from .contracts.evidence import Reference

_POOL = 100
_BRANCHES = 10


def _paths(db, domain, heads, ref, ranks, depth, direction, bounds):
    visible = set(heads)
    work = base._working(db, heads)
    start = Reference.parse(ref).doc_id

    def neighbors(anchor):
        steps = passage_index._provenance_neighbors(
            db, domain, visible, work, anchor, directions=True, citation_direction=direction, bounds=bounds)
        return [step for step in steps.values() if step["direction"] == direction]

    def rank(step):
        return ranks.get(step["to_doc"], _POOL + 1)

    first = sorted(neighbors(ref), key=rank)
    if depth == 1:
        return [[step] for step in first if step["to_doc"] in ranks]
    bounds["branch_limit"] = len(first) > _BRANCHES
    paths = []
    for step in first[:_BRANCHES]:
        for other in neighbors(step["to_ref"]):
            dest = other["to_doc"]
            # Keep alternate bridges and shortcuts. Only a cycle is disallowed.
            if dest != start and (dest in ranks or step["to_doc"] in ranks):
                paths.append([step, other])

    def priority(path):
        a, b = map(rank, path)
        return a*b, max(a, b), a

    return sorted(paths, key=priority)


def _documents(hits, paths, ranking):
    if ranking == "text" or not hits:
        return hits
    # Keep the first match. Promote other matches only when all nodes
    # after the seed have independent text hits, regardless of output limits.
    retrieved = {h["doc_id"] for h in hits}
    related = {hits[0]["doc_id"]}
    for path in paths:
        nodes = {step["to_doc"] for step in path}
        if nodes <= retrieved:
            related.update(nodes)
    return sorted(hits, key=lambda h: h["doc_id"] not in related)


def _verify(db, domain, heads, docs, paths):
    resolved = {}

    def resolve(doc, ref):
        parsed = Reference.parse(ref)
        if doc not in heads or parsed.doc_id != doc or parsed.domain != domain:
            raise SourceError("index_integrity")
        if ref not in resolved:
            row = retrieval._resolve(db, ref, domain, "trace_candidates")
            if row["status"] != "ok":
                raise SourceError("index_integrity")
            resolved[ref] = row["text"]
        return resolved[ref]

    for hit in docs:
        resolve(hit["doc_id"], hit["ref"])
    citations = {}
    for path in paths:
        for step in path:
            for side in ("from", "to"):
                doc, ref = step[side + "_doc"], step[side + "_ref"]
                body = resolve(doc, ref)
                if ref not in citations:
                    citations[ref] = {label.casefold() for kind, _, label, _, _ in
                                      candidates.extract_passage_signals(doc, ref, body, set())
                                      if kind == "citation"}
                if step["bridge"].casefold() not in citations[ref]:
                    raise SourceError("index_integrity")


def _seed_signal(routes, ranks, population):
    """Require joint textual support. This is a ranking heuristic, never a truth label."""
    if not routes:
        return "no_path"
    # A pair of moderate ranks is more informative in a large collection.
    # Charge a missing endpoint the full visible population, so only
    # a first-ranked partner can carry it. This is not a p-value.
    for route in routes:
        first = ranks.get(route[0]["to_doc"], population)
        last = ranks.get(route[-1]["to_doc"], population)
        if first * last <= population:
            return "aligned"
    return "weak"


def _review(docs, paths, budget):
    """Allocate a finite reading list without slicing an edge or overwriting a query match."""
    refs = {}

    def add(group):
        missing = dict.fromkeys(ref for ref in group if ref not in refs)
        if len(refs) + len(missing) > budget:
            return False
        refs.update(missing)
        return True

    bundles = [list(dict.fromkeys(s[k] for s in p["steps"] for k in ("from_ref", "to_ref")))
               for p in paths]
    for i, (path, witnesses) in enumerate(zip(paths, bundles, strict=True)):
        nodes = {s["to_doc"] for s in path["steps"]}
        matches = [d["ref"] for d in docs if d["doc_id"] in nodes]
        if not add(witnesses + matches) and i == 0 and add(witnesses):
            for ref in matches:
                add([ref])
    # Cross-check the two strongest original text matches, which may have
    # moved down under graph reranking. Do not fill spare slots by default.
    checks = sorted(docs, key=lambda d: d["match_rank"])[:2] if refs else docs
    for d in checks:
        add([d["ref"]])
    return dict(budget=budget, refs=list(refs),
                documents=[i for i, d in enumerate(docs) if d["ref"] in refs],
                paths=[i for i, group in enumerate(bundles) if all(r in refs for r in group)])


def trace(home, token, ref, query, provider, *, limit, path_limit, depth, direction, ranking,
          read_budget, session):
    if (type(limit) is not int or not 0 <= limit <= 10
            or type(path_limit) is not int or not 0 <= path_limit <= 10 or not (limit or path_limit)
            or type(depth) is not int or depth not in (1, 2)
            or not isinstance(direction, str) or direction not in ("outgoing", "incoming")
            or not isinstance(ranking, str) or ranking not in ("text", "linked", "adaptive")
            or (read_budget is not None and (type(read_budget) is not int or not 0 <= read_budget <= 50))
            or not isinstance(query, str) or len(query) > 4096 or not 1 <= len(base._tokens(query)) <= 256):
        raise SourceError("invalid_arguments")

    with base._view(home, token, None, session=session) as (db, _, domain, _):
        heads = base._visible_heads(db, domain)
        start = Reference.parse(ref)
        if start.domain != domain or start.doc_id not in heads:
            raise SourceError("denied")
        if retrieval._resolve(db, ref, domain, "trace_candidates")["status"] != "ok":
            raise SourceError("stale")

    mode = "linear" if provider is not None else "bm25"
    found = passage_index.search(home, token, [query], provider, anchor=ref, mode=mode, limit=_POOL,
                                 session=session)
    if found["snapshot"] != base._snapshot(domain, heads):
        raise SourceError("conflict")
    hits = found["results"][0][mode]
    ranks = {h["doc_id"]: i for i, h in enumerate(hits, 1)}
    bounds = dict(neighbor_limit=False, branch_limit=False)
    with base._view(home, token, None, session=session) as (db, _, current, _):
        live = base._visible_heads(db, current)
        if current != domain or live != heads:
            raise SourceError("conflict")
        routes = []
        if hits and (path_limit or ranking != "text"):
            routes = _paths(db, domain, live, ref, ranks, depth, direction, bounds)
        signal = _seed_signal(routes, ranks, len(live)-1) if path_limit or ranking != "text" else "not_checked"
        if ranking == "adaptive" and signal != "aligned":
            routes = []
        docs = [dict(doc_id=h["doc_id"], ref=h["ref"], match_rank=ranks[h["doc_id"]])
                for h in _documents(hits, routes, ranking)[:limit]]
        chosen = routes[:path_limit]
        _verify(db, domain, live, docs, chosen)
    keys = ("from_doc", "from_ref", "to_doc", "to_ref", "direction", "bridge", "signal")
    paths = [dict(status="needs_review", steps=[{k: step[k] for k in keys} for step in path])
             for path in chosen]
    result = dict(schema="candidate-paths/1", status="unverified_candidate", snapshot=found["snapshot"],
                  ref=ref, mode=mode, ranking=ranking, depth=depth, direction=direction,
                  documents=docs, paths=paths, bounds=dict(**bounds, more_paths=len(routes) > path_limit))
    if ranking == "adaptive" or read_budget is not None:
        result["seed_signal"] = signal
    if read_budget is not None:
        result["review"] = _review(docs, paths, read_budget)
    return result
