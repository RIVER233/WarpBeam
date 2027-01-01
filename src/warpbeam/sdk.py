"""Stable, zero-dependency Python SDK for WarpBeam local evidence stores."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
from pathlib import Path
from typing import Any, Literal

from . import access, assets, audit, calls, editions, ranges, report, service, values
from .contracts import Event, SourceError
from .storage import SourceBackend
from .store import MAX_BYTES, SourceStore

__all__ = [
    "WarpBeam",
    "ScopedReader",
    "WarpBeamError",
    "StaleEvidenceError",
    "UnauthorizedError",
    "ConflictError",
    "ValidationError",
]


class WarpBeamError(RuntimeError):
    """Base structured error for SDK calls."""

    def __init__(self, code: str, *, status: int = 400, payload: Mapping[str, Any] | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.payload = dict(payload) if payload is not None else {"error": code}


class StaleEvidenceError(WarpBeamError):
    """Raised when a cited revision or passage is stale, withdrawn or missing."""


class UnauthorizedError(WarpBeamError):
    """Raised when a bearer token is invalid, expired, revoked or out of scope."""


class ConflictError(WarpBeamError):
    """Raised when a review ticket or sequence expectation is out of date."""


class ValidationError(WarpBeamError):
    """Raised when arguments or events violate closed input schemas."""


def _normalize_items(items: Sequence[str | Mapping[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    if not isinstance(items, (list, tuple)):
        raise ValidationError("invalid_arguments", status=422)
    for item in items:
        if isinstance(item, str):
            normalized.append({"ref": item})
        elif isinstance(item, Mapping):
            normalized.append(dict(item))
        else:
            raise ValidationError("invalid_arguments", status=422)
    return normalized


def _normalize_claims(claims: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(claims, (list, tuple)):
        raise ValidationError("invalid_arguments", status=422)
    for claim in claims:
        if (not isinstance(claim, Mapping) or set(claim) not in ({"id", "requires"}, {"id", "requires", "depends_on"})
                or not isinstance(claim["requires"], (list, tuple))):
            raise ValidationError("invalid_arguments", status=422)
        row = {"id": claim["id"], "requires": list(claim["requires"])}
        if "depends_on" in claim:
            if not isinstance(claim["depends_on"], (list, tuple)):
                raise ValidationError("invalid_arguments", status=422)
            row["depends_on"] = list(claim["depends_on"])
        out.append(row)
    return out


def _raise_source_error(exc: SourceError) -> None:
    code = str(exc)
    if code in ("unauthorized", "denied"):
        raise UnauthorizedError(code, status=401 if code == "unauthorized" else 403) from None
    if code in ("stale", "snapshot_changed", "representation_changed"):
        raise StaleEvidenceError(code, status=409) from None
    if code == "conflict":
        raise ConflictError(code, status=409) from None
    if code in ("invalid_arguments", "invalid_event", "invalid_grant", "unmapped", "missing", "invalid_concept", "unresolved",
                "resource_unavailable", "file_budget", "invalid_asset", "invalid_object", "asset_mismatch", "asset_too_large",
                "parent_mismatch", "dependency_cycle", "quote_missing", "quote_ambiguous",
                "missing_quote", "ambiguous_quote", "same_document", "queue_full", "target_quote_required", "proposal_mismatch"):
        raise ValidationError(code, status=422 if code != "missing" else 404) from None
    raise WarpBeamError(code, status=500) from None


def _check_service_reply(body: dict[str, Any], http_status: int) -> dict[str, Any]:
    if "error" in body:
        code = str(body["error"])
        if http_status in (401, 403) or code in ("unauthorized", "denied"):
            raise UnauthorizedError(code, status=http_status, payload=body)
        if http_status == 409 and code == "snapshot_changed":
            raise StaleEvidenceError(code, status=http_status, payload=body)
        if http_status == 409 and code == "conflict":
            raise ConflictError(code, status=http_status, payload=body)
        if http_status == 422 or code == "invalid_arguments":
            raise ValidationError(code, status=http_status, payload=body)
        raise WarpBeamError(code, status=http_status, payload=body)
    status_name = body.get("status")
    if http_status in (401, 403) or status_name in ("unauthorized", "denied"):
        raise UnauthorizedError(str(status_name or "denied"), status=http_status, payload=body)
    if http_status == 422 or status_name == "unresolved":
        raise ValidationError(str(status_name or "invalid_arguments"), status=http_status, payload=body)
    if status_name in ("stale", "missing") or http_status == 409:
        code = str(status_name or "stale")
        raise StaleEvidenceError(code, status=http_status, payload=body)
    return body


class ScopedReader:
    """Least-privilege, read-only handle bound to a single WarpBeam bearer grant."""

    def __init__(self, home: str | Path, token: str, *, trace: bool = False, pool: bool = False):
        self._home = Path(home)
        self._token = token
        self._service = service.Service(self._home, trace=trace, pool=pool)
        self._search_history = service.SearchHistory()

    def close(self) -> None:
        self._service.close()

    def __enter__(self) -> ScopedReader:
        self._service.__enter__()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"ScopedReader(home={str(self._home)!r})"

    def _call(self, operation: str, args: dict[str, Any]) -> dict[str, Any]:
        body, status, _ = self._service.agent_call(self._token, operation, args, code_search=True)
        return _check_service_reply(body, status)

    def describe(self) -> dict[str, Any]:
        return self._call("describe", {})

    def search(self, query: str, *, domain: str | None = None, limit: int = 5, mode: str = "lexical",
               incremental: bool = False, source_groups: list[list[str]] | None = None) -> dict[str, Any]:
        """Use auto for symbols and incremental to skip passages seen in incremental searches."""
        args = dict(query=query, limit=limit, mode=mode, incremental=incremental)
        if source_groups is not None:
            args["source_groups"] = source_groups
        if domain is not None:
            args["domain"] = domain
        body, status, _ = self._search_history.search(self._service, self._token, args)
        return _check_service_reply(body, status)

    def read(self, ref: str, *, domain: str | None = None, offset: int = 0, limit: int = 5) -> dict[str, Any]:
        """Read 1-20 passages starting at a zero-based document offset in the referenced revision."""
        return self._scoped(domain, "read", {"ref": ref, "offset": offset, "limit": limit})

    def resolve(self, ref: str, *, domain: str | None = None) -> dict[str, Any]:
        return self._scoped(domain, "resolve", {"ref": ref})

    def _scoped(self, domain, op, args):
        if domain is not None:
            args["domain"] = domain
        return self._call(op, args)

    def trace_call(self, ref: str, symbol: str, *, direction: str = "callee", depth: int = 2,
                   via: str | None = None, verify: list[str] | None = None) -> dict[str, Any]:
        """Trace static Python calls or recheck an ordered path of hop IDs."""
        args = dict(ref=ref, symbol=symbol, direction=direction, depth=depth)
        if via is not None:
            args["via"] = via
        if verify is not None:
            args["verify"] = verify
        try:
            return calls.trace(self._service, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def verify_chain(self, ref: str, functions: Sequence[str], *,
                     modules: Sequence[str | None] | None = None) -> dict[str, Any]:
        """Verify an ordered Python call path and return paired, versioned citations."""
        if isinstance(functions, (str, bytes)) or not isinstance(functions, Sequence):
            raise ValidationError("invalid_arguments", status=422)
        args = dict(ref=ref, functions=list(functions))
        if modules is not None:
            if isinstance(modules, (str, bytes)) or not isinstance(modules, Sequence):
                raise ValidationError("invalid_arguments", status=422)
            args["modules"] = list(modules)
        try:
            return calls.verify_chain(self._service, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def _range_call(self, name, **args):
        try:
            return ranges.call(self._service, self._token, name, {k:v for k,v in args.items() if v is not None})
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def read_continuous(self, ref: str, *, start: int | None = None, next_start: int | None = None,
                        limit: int = 2000, representation_id: str | None = None,
                        snapshot_id: str | None = None) -> dict[str, Any]:
        """Read normalized text. Pass next_start with both IDs to continue the same view."""
        return self._range_call(ranges.READ, ref=ref, start=start, next_start=next_start, limit=limit,
                                representation_id=representation_id, snapshot_id=snapshot_id)

    def locate_evidence(self, ref: str, *, quote: str | None = None, start: int | None = None,
                        end: int | None = None, sha256: str | None = None, scope: str = "passage",
                        representation_id: str | None = None, snapshot_id: str | None = None) -> dict[str, Any]:
        """Locate a literal or a hashed half-open span. Document coordinates require a representation ID."""
        return self._range_call(ranges.LOCATE, ref=ref, quote=quote, start=start, end=end, sha256=sha256,
                                scope=scope, representation_id=representation_id, snapshot_id=snapshot_id)

    def resolve_anchor(self, anchor: Mapping[str, Any]) -> dict[str, Any]:
        """Recheck a text anchor with current authorization, independent of window identity."""
        if not isinstance(anchor, Mapping):
            raise ValidationError("invalid_arguments", status=422)
        return self._range_call(ranges.RESOLVE, anchor=dict(anchor))

    def resolve_evidence(self, items: Sequence[str | Mapping[str, Any]], *,
                         snapshot_id: str | None = None) -> dict[str, Any]:
        """Read ordered spans. Pin with snapshot_id from search, resolve or a previous evidence batch.

        The snapshot returned by search_passages or investigate is a separate retrieval fingerprint.
        """
        args: dict[str, Any] = {"items": _normalize_items(items)}
        if snapshot_id is not None:
            args["snapshot_id"] = snapshot_id
        try:
            return audit.resolve(self._home, self._token, args, session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def verify_values(self, items: Sequence[str | Mapping[str, Any]], checks: Sequence[Mapping[str, Any]],
                      *, snapshot_id: str | None = None) -> dict[str, Any]:
        """Find literal strings in citations, optionally restricted by document IDs per value."""
        if not isinstance(checks, (list, tuple)) or not all(isinstance(c, Mapping) for c in checks):
            raise ValidationError("invalid_arguments", status=422)
        args: dict[str, Any] = {"items": _normalize_items(items), "checks": [dict(c) for c in checks]}
        if snapshot_id is not None:
            args["snapshot_id"] = snapshot_id
        try:
            return values.verify(self._service, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def audit_evidence(self, items: Sequence[str | Mapping[str, Any]]) -> dict[str, Any]:
        try:
            return audit.check(self._home, self._token, {"items": _normalize_items(items)}, session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def _memory(self, action, **args):
        from . import memory
        try:
            return memory.run(self._home, self._token, action, args, session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)

    def search_memory(self, query: str, *, after: str | None = None) -> dict[str, Any]:
        return self._memory("search_memory", query=query, **({} if after is None else {"after": after}))

    def read_memory(self, id: str, *, revision: int | None = None) -> dict[str, Any]:
        return self._memory("read_memory", id=id, **({} if revision is None else {"revision": revision}))

    def save_memory(self, asset: dict[str, Any]) -> dict[str, Any]:
        return self._memory("save_memory", asset=asset)

    def withdraw_memory(self, *, id: str, revision: int, sha256: str) -> dict[str, Any]:
        return self._memory("withdraw_memory", id=id, revision=revision, sha256=sha256)

    def pack_asset(self, draft: dict[str, Any]) -> dict[str, Any]:
        """Seal supplied knowledge for private storage. Check scope only."""
        try:
            return assets.run(self._home, self._token, assets.PACK, draft)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def audit_asset(self, asset: dict[str, Any]) -> dict[str, Any]:
        """Recheck sources and propagate review through the supplied dependencies."""
        try:
            return assets.run(self._home, self._token, assets.AUDIT, asset, session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def audit_report(
        self,
        items: Sequence[str | Mapping[str, Any]],
        claims: Sequence[Mapping[str, Any]],
        *,
        explain: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {"items": _normalize_items(items), "claims": _normalize_claims(claims)}
        if explain is not None:
            if not isinstance(explain, Mapping):
                raise ValidationError("invalid_arguments", status=422)
            args["explain"] = dict(explain)
        try:
            return report.check(self._home, self._token, args, session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def compare_edition(self, project: str, *, as_of: str) -> dict[str, Any]:
        try:
            return editions.compare(self._home, self._token, {"project": project, "as_of": as_of})
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def preview_relations(self, relations: list[dict[str, Any]]) -> dict[str, Any]:
        """Preview unsaved hypotheses using unique quotes in visible current revisions."""
        from . import graph_tools
        try:
            return graph_tools.preview(self._home, self._token, {"relations": relations})
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def evidence_paths(self, start: str | None = None, *, goal: str | None = None, limit: int = 5,
                       ref: str | None = None, canvas: bool = False) -> dict[str, Any]:
        """Trace stored links. graph/1 can return direct neighbors and leads even on no_path.

        A canvas/2 projection can also start at a passage ref.
        """
        from . import graph_tools
        args = {"limit": limit, "canvas": canvas}
        if start is not None:
            args["start"] = start
        if goal is not None:
            args["goal"] = goal
        if ref is not None:
            args["ref"] = ref
        try:
            return graph_tools.paths(self._home, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def retrieve(self, query: str | None = None, *, ref: str | None = None, provider: Any = None,
                 hops: int = 2, expand: tuple[str, ...] = ("content", "signal"),
                 width: int = 5, limit: int = 5, restart: bool | Literal["adaptive"] = True) -> dict[str, Any]:
        """Rank query matches separately from mixed, unverified leads.

        An explicit query can start independent routes even with a seed.
        Set restart=False to restrict expansion to that seed, or "adaptive" to
        reprioritize branches after each hop. Graph requires opt-in.
        """
        from . import multihop
        try:
            return multihop.retrieve(self._home, self._token, self._service, ref, query, provider,
                                     hops=hops, expand=expand, width=width, limit=limit, restart=restart)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def investigate(self, ref: str, provider: Any = None, *, limit: int = 3,
                    structural: bool = True, hops: int = 1, ranking: str = "explore",
                    query: str | None = None) -> dict[str, Any]:
        """Find cross-document candidates. SDK defaults to hops=1, limit=3. MCP defaults to hops=2, limit=5.

        Use hops=0 to skip structural expansion. Verify both refs of every path step before citing.
        With ranking="balanced", both depths share the structural budget. An explicit query
        replaces the seed text for retrieval and in balanced mode puts its matches first.
        Resolve match_ref for the retrieved passage. The row ref still witnesses the path.
        """
        from . import passage_index
        try:
            return passage_index.investigate(self._home, self._token, ref, provider,
                                             limit=limit, structural=structural, hops=hops,
                                             ranking=ranking, query=query, session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)

    def trace_candidates(self, ref: str, query: str, provider: Any = None, *, limit: int = 5,
                         path_limit: int = 2, depth: int = 2, direction: str = "outgoing",
                         ranking: str = "text", read_budget: int | None = None) -> dict[str, Any]:
        """Return separate query matches and unreviewed citation paths of exactly one or two steps.

        Set either limit to zero to omit that output. Direction is outgoing or incoming.
        Use ranking="linked" to prioritize matches on query-related paths, even with path_limit=0.
        With ranking="adaptive", weak alignment falls back to text without proposing paths.
        read_budget (0..50) adds a plan of distinct refs for the reader. It does not limit search.
        Resolve the document ref for relevance and both refs of every step for provenance.
        The search is bounded. Absence of a path does not establish absence of a citation.
        """
        from . import candidate_paths
        try:
            return candidate_paths.trace(self._home, self._token, ref, query, provider,
                                         limit=limit, path_limit=path_limit, depth=depth,
                                         direction=direction, ranking=ranking, read_budget=read_budget,
                                         session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)

    def assess(self, claim: str, refs: Sequence[str], verifier: Any, *,
               context_window: bool = False, calibrated: bool = False,
               support_threshold: float = .8, counter_threshold: float = .8,
               margin: float = 0.) -> dict[str, Any]:
        """Check up to three live passages with a trusted local NLI provider."""
        from .evidence_review import assess
        try:
            return assess(self._home, self._token, claim, refs, verifier,
                          context_window=context_window, calibrated=calibrated,
                          support_threshold=support_threshold,
                          counter_threshold=counter_threshold, margin=margin)
        except SourceError as exc:
            _raise_source_error(exc)

    def search_passages(self, queries: Sequence[str], provider: Any = None, *,
                        mode: str = "linear", limit: int = 10, localize: bool = False,
                        bridges: bool = False, reranker: Any = None, flexible: bool = False,
                        reviewed: bool = False) -> dict[str, Any]:
        """Use mode="bm25" without an encoder. Each candidate ref has a zero-based document ordinal for read()."""
        from . import passage_index
        try:
            return passage_index.search(self._home, self._token, queries, provider, mode=mode,
                                        limit=limit, localize=localize, bridges=bridges, reranker=reranker,
                                        flexible=flexible, reviewed=reviewed,
                                        session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def search_blocks(self, queries: Sequence[str], provider: Any, *, limit: int = 10) -> dict[str, Any]:
        """Fuse visible lexical and semantic blocks, penalizing overlapping evidence."""
        return self.search_passages(queries, provider, mode="blocks", limit=limit)

    def search_documents(self, queries: Sequence[str], provider: Any = None, *,
                         limit: int = 10, mode: str = "linear") -> dict[str, Any]:
        """Use mode="bm25" without an encoder. first_ref opens the document, not necessarily a matching passage."""
        from . import projection
        try:
            return projection.search(self._home, self._token, queries, provider, limit=limit, mode=mode,
                                     session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def related_documents(self, ref: str, provider: Any = None, *,
                          limit: int = 5, mode: str = "linear") -> dict[str, Any]:
        """Retrieve reading leads with an optional independent, unverified structural bridge."""
        from . import projection
        try:
            return projection.related(self._home, self._token, ref, provider, limit=limit, mode=mode,
                                      session=self._service)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def discover_candidates(
        self,
        *,
        ref: str | None = None,
        query: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        from . import candidates
        args: dict[str, Any] = {"limit": limit}
        if ref is not None:
            args["ref"] = ref
        if query is not None:
            args["query"] = query
        try:
            return candidates.discover(self._home, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def review_edition(self, *args, **kwargs):
        """Retired write route. Use the owner handle with a scoped reader token."""
        raise UnauthorizedError("owner_required", status=403)

    def list_documents(self, *, query: str = "", limit: int = 20, offset: int = 0,
                       listing_id: str | None = None) -> dict[str, Any]:
        """Page visible cards. Reuse query and listing_id with next_offset until it is None."""
        from . import paper_tools
        args = dict(query=query, limit=limit, offset=offset)
        if listing_id is not None:
            args["listing_id"] = listing_id
        try:
            return paper_tools.list_documents(self._home, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def read_page(self, doc_id: str, page: int, *, ref: str | None = None,
                  offset: int = 0, limit: int = 20) -> dict[str, Any]:
        """Read one 1-based physical PDF page. Use a live ref and next_offset to continue."""
        from . import paper_tools
        args = dict(doc_id=doc_id, page=page, offset=offset, limit=limit)
        if ref is not None:
            args["ref"] = ref
        try:
            return paper_tools.read_page(self._home, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)

    def get_resource(
        self,
        *,
        ref: str | None = None,
        doc_id: str | None = None,
        ordinal: int | None = None,
        include_image: bool = False,
    ) -> dict[str, Any]:
        """Step 3 (Paper Schema): on-demand fetch of one table, formula, figure, or passage."""
        from . import paper_tools
        args: dict[str, Any] = {"include_image": bool(include_image)}
        if ref is not None:
            args["ref"] = ref
        else:
            args["doc_id"] = doc_id
            args["ordinal"] = ordinal
        try:
            return paper_tools.get_resource(self._home, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def propose_finding(
        self,
        *,
        headline: str,
        why: str,
        source_ref: str,
        verbatim_quote: str,
        target_ref: str | None = None,
        target_quote: str | None = None,
        relation: str = "跨文档洞察",
        risk_note: str = "",
        left_concept: str = "",
        right_concept: str = "",
        condition: str = "",
        asset: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Step 4 (Grounded Agent Proposal): submit verified finding to owner's Approval Inbox."""
        from . import paper_tools
        args: dict[str, Any] = {
            "headline": headline,
            "why": why,
            "source_ref": source_ref,
            "verbatim_quote": verbatim_quote,
            "relation": relation,
            "risk_note": risk_note,
            "left_concept": left_concept,
            "right_concept": right_concept,
            "condition": condition,
        }
        if asset is not None:
            args["asset"] = asset
        if target_ref is not None:
            args["target_ref"] = target_ref
        if target_quote is not None:
            args["target_quote"] = target_quote
        try:
            return paper_tools.propose_finding(self._home, self._token, args)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    @staticmethod
    def tool_specs(*, include_discovery: bool = True, include_graph: bool = False,
                   include_proposals: bool = False, include_ranges: bool = False) -> list[dict[str, Any]]:
        """Static schemas, read-only by default. Live MCP tools/list checks the grant."""
        specs = list(service.tools(("describe", "search", "read", "resolve"), code_search=True))
        if include_ranges:
            specs.extend(ranges.SCHEMAS)
        if include_discovery:
            specs.extend([audit.SCHEMA, report.SCHEMA, editions.SCHEMA])
        if include_graph:
            from . import candidates, paper_tools, passage_index
            from .graph_tools import SCHEMA, PREVIEW_SCHEMA
            specs.extend([
                SCHEMA, PREVIEW_SCHEMA,
                candidates.SCHEMA,
                passage_index.INVESTIGATE_SCHEMA,
                paper_tools.LIST_SCHEMA,
                paper_tools.RESOURCE_SCHEMA,
                paper_tools.PAGE_SCHEMA,
            ])
            if include_proposals:
                specs.append(paper_tools.PROPOSE_SCHEMA)
        return specs


class WarpBeam:
    """Local owner-side handle for ingesting revisions, managing grants and pinning editions."""

    def __init__(self, home: str | Path, *, trace: bool = False):
        self.home = Path(home)
        self._trace = trace
        self._store: SourceBackend = SourceStore(self.home)
        self._service = service.Service(self.home, trace=trace)

    def __enter__(self) -> WarpBeam:
        self.home.mkdir(parents=True, exist_ok=True)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._service.close()
        return None

    def __repr__(self) -> str:
        return f"WarpBeam(home={str(self.home)!r})"

    def ingest_text(self, domain: str, doc_id: str, revision: int, text: str) -> dict[str, Any]:
        if not isinstance(text, str):
            raise ValidationError("invalid_arguments", status=422)
        try:
            raw = text.encode("utf-8")
        except UnicodeError:
            raise ValidationError("invalid_arguments", status=422) from None
        digest = hashlib.sha256(raw).hexdigest()
        if len(raw) > MAX_BYTES:
            raise ValidationError("object_too_large", status=422)
        try:
            event = Event.parse(
                {
                    "schema": "source/1",
                    "source_id": domain,
                    "doc_id": doc_id,
                    "revision": revision,
                    "operation": "upsert",
                    "media_type": "text/plain",
                    "sha256": digest,
                }
            )
            status = self._store.apply_bytes(event, raw)
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable
        return {"status": status, "domain": domain, "doc_id": doc_id, "revision": revision, "sha256": digest}

    def withdraw(self, domain: str, doc_id: str, revision: int, *, sha256: str | None = None) -> dict[str, Any]:
        digest = sha256 or hashlib.sha256(b"").hexdigest()
        try:
            event = Event.parse(
                {
                    "schema": "source/1",
                    "source_id": domain,
                    "doc_id": doc_id,
                    "revision": revision,
                    "operation": "withdraw",
                    "media_type": "text/plain",
                    "sha256": digest,
                }
            )
            status = self._store.apply_bytes(event, None)
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable
        return {"status": status, "domain": domain, "doc_id": doc_id, "revision": revision, "sha256": digest}

    def grant(
        self,
        agent: str,
        domain: str,
        *,
        role: str = "reader",
        documents: Sequence[str] | None = None,
        direct: Sequence[str] = (),
        ttl: int = 3600,
        suggest: bool = False,
        in_place: bool = False,
        object_mib: int | None = None,
        memory: str | None = None,
        memory_write: bool = False,
    ) -> dict[str, Any]:
        try:
            return access.grant(
                self.home,
                agent,
                domain,
                role=role,
                direct=tuple(direct),
                ttl=ttl,
                documents=list(documents) if documents is not None else None,
                suggest=suggest,
                in_place=in_place,
                object_mib=object_mib,
                memory=memory,
                memory_write=memory_write,
            )
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def revoke(self, grant_id: str) -> dict[str, Any]:
        try:
            return access.revoke(self.home, grant_id)
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def list_grants(self) -> list[dict[str, Any]]:
        return access.listings(self.home)

    def enable_graph(self, grant_id: str) -> None:
        from .graph_view import enable
        try:
            enable(self.home, grant_id)
        except SourceError as exc:
            _raise_source_error(exc)

    def sync_passage_vectors(self, domain: str, provider: Any, *, batch_size: int = 128,
                             budget: int = 60000) -> dict[str, Any]:
        """Index changed passage content in one domain using a trusted encoder."""
        from . import passage_index
        try:
            return passage_index.sync(self.home, domain, provider, batch_size=batch_size, budget=budget)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def sync_vectors(self, domain: str, provider: Any, *, batch_size: int = 64, budget: int = 20000) -> dict[str, Any]:
        """Explicitly build a local document embedding projection using a trusted encoder."""
        from . import projection
        try:
            return projection.sync(self.home, domain, provider, batch_size=batch_size, budget=budget)
        except SourceError as exc:
            _raise_source_error(exc)
            raise

    def sync_candidates(self, domain: str) -> dict[str, int]:
        from . import candidates
        try:
            return candidates.sync(self.home, domain)
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def sync_llm_concepts(self, domain: str, config: Any, *, transport: Any = None) -> dict[str, int]:
        from . import candidates
        try:
            return candidates.sync_llm_concepts(self.home, domain, config, transport=transport)
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def reader(self, token: str) -> ScopedReader:
        return ScopedReader(self.home, token, trace=self._trace)

    def describe(self) -> dict[str, Any]:
        body, status, _ = self._service.call("describe", {})
        return _check_service_reply(body, status)

    def search(
        self,
        query: str,
        *,
        domain: str | None = None,
        limit: int = 5,
        mode: str = "lexical",
    ) -> dict[str, Any]:
        """Lexical AND by default. Use auto for symbols/path: filters, literal for substrings."""
        args: dict[str, Any] = {"query": query, "limit": limit, "mode": mode}
        if domain is not None:
            args["domain"] = domain
        body, status, _ = self._service.call("search", args)
        return _check_service_reply(body, status)

    def read(self, ref: str, *, offset: int = 0, limit: int = 5) -> dict[str, Any]:
        """Read 1-20 passages starting at a zero-based document offset in the referenced revision."""
        body, status, _ = self._service.call("read", {"ref": ref, "offset": offset, "limit": limit})
        return _check_service_reply(body, status)

    def resolve(self, ref: str) -> dict[str, Any]:
        body, status, _ = self._service.call("resolve", {"ref": ref})
        return _check_service_reply(body, status)

    def pin_edition(
        self,
        name: str,
        items: Sequence[str | Mapping[str, Any]],
        claims: Sequence[Mapping[str, Any]],
        *,
        reviewer: str,
        published: str,
    ) -> dict[str, Any]:
        try:
            return editions.run(
                self.home,
                "pin",
                {
                    "name": name,
                    "reviewer": reviewer,
                    "published": published,
                    "report": {"items": _normalize_items(items), "claims": _normalize_claims(claims)},
                },
            )
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def select_edition(
        self,
        project: str,
        *,
        expected: int,
        reviewer: str,
        relation: str,
        target: str,
        scope: Sequence[int],
        published: str,
        effective_from: str | None = None,
        effective_until: str | None = None,
    ) -> dict[str, Any]:
        try:
            return editions.run(
                self.home,
                "select",
                {
                    "project": project,
                    "expected": expected,
                    "reviewer": reviewer,
                    "relation": relation,
                    "target": target,
                    "scope": list(scope),
                    "published": published,
                    "effective_from": effective_from,
                    "effective_until": effective_until,
                },
            )
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def edition_history(self, project: str) -> dict[str, Any]:
        try:
            return editions.run(self.home, "history", {"project": project})
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable

    def review_edition(
        self,
        token: str,
        project: str,
        *,
        as_of: str,
        reviewer: str,
        ticket: str,
        claim: str,
        decision: str,
    ) -> dict[str, Any]:
        try:
            return editions.run(
                self.home,
                "review",
                {
                    "project": project,
                    "as_of": as_of,
                    "reviewer": reviewer,
                    "ticket": ticket,
                    "claim": claim,
                    "decision": decision,
                },
                token=token,
            )
        except SourceError as exc:
            _raise_source_error(exc)
            raise  # unreachable
