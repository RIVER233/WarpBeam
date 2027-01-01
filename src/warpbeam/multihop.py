"""Bounded mixed retrieval. A query restart is a new root, never an evidence edge."""
from dataclasses import dataclass
from itertools import zip_longest

from . import candidates, graph_explore, graph_view, passage_index, projection, retrieval
from .contracts import SourceError
from .contracts.evidence import Reference
from .store import SourceStore


@dataclass
class Route:
    origin: str
    root: str
    steps: tuple = ()
    link: dict | None = None

    @property
    def ref(self):
        return self.steps[-1]["to_ref"] if self.steps else self.root

    def documents(self):
        return [Reference.parse(self.root).doc_id] + [s["to_doc"] for s in self.steps]


def _graph_edges(view, route, bounds):
    # An attached edge starts at the exact passage. Later concept joins may
    # change documents, but must pass the same identity test as evidence_paths.
    options = {"left": route.link["right"]} if route.link else {"ref": route.ref}
    for i, link in enumerate(view.links(**options)):
        if i == 25:
            bounds["neighbor_limit"] = True
            break
        if link["decision"] != "accepted":
            continue
        if route.link:
            join = graph_explore._join(route.link, link)
            if not join or join["gaps"]:
                continue
        elif link["source"] != route.ref:
            continue
        yield dict(kind="graph", link_id=link["id"], relation=link["kind"],
                   left=link["left"], right=link["right"], decision="accepted",
                   from_ref=link["source"], to_ref=link["target"],
                   from_doc=Reference.parse(link["source"]).doc_id,
                   to_doc=Reference.parse(link["target"]).doc_id), link


def _priority(route, ranks):
    # Compare ranks within the original query only. Repeated visits to the
    # same document and multiple ways to reach it do not add votes.
    docs = set(route.documents())
    if route.origin == "seed":
        docs.discard(Reference.parse(route.root).doc_id)
    score = sum(1 / (4 + ranks[d]) for d in sorted(docs) if d in ranks)
    structured = all(s["kind"] != "content" for s in route.steps)
    return -score * 0.85 ** (len(route.steps) - 1) * (2 if structured else 1)


def _order(routes, ranks):
    """Interleave independent origin queues so a restart cannot evict every seed route."""
    queues = {"seed": [], "query": []}
    for route in sorted(routes, key=lambda r: _priority(r, ranks)):
        queues[route.origin].append(route)
    return [r for pair in zip_longest(*queues.values()) for r in pair if r is not None]


def _walk(home, token, session, ref, query, provider, hops, expand, width, limit, restart):
    mode = "linear" if provider is not None else "bm25"
    with projection._view(home, token, None, session=session) as (db, _, domain, _):
        heads = projection._visible_heads(db, domain)
        if "graph" in expand:
            passage_index._require_graph(db, token, None)
        if ref is not None:
            candidates._anchor_doc(db, domain, heads, ref)
            if query is None:
                text = retrieval._resolve(db, ref, domain, "multihop")["text"]
                query = " ".join(projection._tokens(text[:4096])[:256])[:4096]
    snapshot = projection._snapshot(domain, heads)

    def search(queries, count):
        found = passage_index.search(home, token, queries, provider, mode=mode, limit=count, session=session)
        if found["snapshot"] != snapshot:
            raise SourceError("conflict")
        return [result[mode] for result in found["results"]]

    hits = search([query], 100)[0] if projection._tokens(query) else []
    ranks = {h["doc_id"]: i for i, h in enumerate(hits, 1)}
    matches = [dict(doc_id=h["doc_id"], ref=h["ref"], rank=ranks[h["doc_id"]]) for h in hits[:limit]]
    frontier = [Route("seed", ref)] if ref else []
    if restart or not ref:
        frontier.extend(Route("query", h["ref"]) for h in hits[:min(3, width)] if h["ref"] != ref)
    routes, cache = [], {}
    bounds = dict(neighbor_limit=False, beam_limit=False)
    expanded = 0
    for depth in range(hops):
        if not frontier:
            break
        pending = {}
        with projection._view(home, token, None, session=session) as (db, _, current, _):
            live = projection._visible_heads(db, current)
            if domain != current or live != heads:
                raise SourceError("conflict")
            work = projection._working(db, live)
            view = None
            if "graph" in expand:
                passage_index._require_graph(db, token, None)
                view = graph_view._Visible(db, domain)
            batches = []
            for route in frontier:
                expanded += 1
                anchor = route.ref
                doc = Reference.parse(anchor).doc_id
                edges = []
                if "signal" in expand:
                    neighbors = passage_index._provenance_neighbors(
                        db, domain, heads, work, anchor, directions=True, bounds=bounds)
                    edges.extend((dict(step, kind="signal"), None) for step in neighbors.values())
                if view:
                    edges.extend(_graph_edges(view, route, bounds))
                if "content" in expand and anchor not in cache:
                    row = retrieval._resolve(db, anchor, domain, "multihop")
                    if row["status"] != "ok":
                        raise SourceError("index_integrity")
                    text = " ".join(projection._tokens(row["text"][:4096])[:256])[:4096]
                    if text:
                        pending[anchor] = text
                    else:
                        cache[anchor] = []
                batches.append((route, doc, edges))
        if pending:
            cache.update(zip(pending, search(list(pending.values()), 6), strict=True))
        layer = []
        for route, doc, edges in batches:
            visited = set(route.documents())
            for i, hit in enumerate(cache.get(route.ref, ()), 1):
                edges.append((dict(kind="content", mode=mode, rank=i, from_doc=doc, from_ref=route.ref,
                                   to_doc=hit["doc_id"], to_ref=hit["ref"]), None))
            for step, link in edges:
                if link:
                    if any(s.get("link_id") == link["id"] or s.get("left") == link["right"]
                           for s in route.steps):
                        continue
                elif step["to_doc"] in visited:
                    continue
                layer.append(Route(route.origin, route.root, route.steps + (step,), link))
        routes.extend(layer)
        # Expand distinct endpoints first; keep alternate paths for display.
        distinct = {}
        for route in _order(layer, ranks):
            distinct.setdefault((route.ref, route.link and route.link["id"]), route)
        frontier = list(distinct.values())[:width]
        bounds["beam_limit"] |= len(distinct) > width and depth + 1 < hops

    routes = _order(routes, ranks)
    leads = [dict(origin=r.origin, root=r.root, steps=list(r.steps), status="needs_review")
             for r in routes[:limit]]
    with projection._view(home, token, None, session=session) as (db, _, current, _):
        if current != domain or projection._visible_heads(db, current) != heads:
            raise SourceError("conflict")
        if "graph" in expand:
            passage_index._require_graph(db, token, None)
        refs = {m["ref"] for m in matches}
        for route in routes[:limit]:
            refs.add(route.root)
            for step in route.steps:
                refs.update((step["from_ref"], step["to_ref"]))
        for value in refs:
            if retrieval._resolve(db, value, domain, "multihop")["status"] != "ok":
                raise SourceError("index_integrity")
    return dict(schema="multihop/1", snapshot=snapshot, mode=mode, ref=ref, matches=matches,
                leads=leads, expanded=expanded, bounds=dict(**bounds, more_leads=len(routes) > limit))


def retrieve(home, token, session, ref, query, provider, *, hops, expand, width, limit, restart):
    if (type(hops) is not int or not 0 <= hops <= 3 or type(width) is not int or not 1 <= width <= 10
            or type(limit) is not int or not 1 <= limit <= 20 or type(restart) is not bool
            or not isinstance(expand, (tuple, list)) or not expand
            or any(x not in ("content", "signal", "graph") for x in expand)
            or (ref is not None and not isinstance(ref, str))
            or (query is None and not ref)
            or (query is not None and (not isinstance(query, str) or len(query) > 4096
                                       or not 1 <= len(projection._tokens(query)) <= 256))):
        raise SourceError("invalid_arguments")
    # Graph reviews and candidate refreshes need not change document heads.
    # Sample data_version on the same independent connection across batches.
    with SourceStore(home, readonly=True).connect() as guard:
        before = guard.execute("PRAGMA data_version").fetchone()
        result = _walk(home, token, session, ref, query, provider, hops, tuple(expand),
                       width, limit, restart and query is not None)
        if guard.execute("PRAGMA data_version").fetchone() != before:
            raise SourceError("conflict")
        return result
