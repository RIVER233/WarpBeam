"""Paper-Schema progressive disclosure tools for MCP Agents and ScopedReader.

Implements a 4-step Agent-friendly protocol strictly enforcing scoped ACL isolation:
  1. `list_documents`  -> compact document/outline/asset overview cards (low tokens, zero raw dump)
  2. `search` / `investigate_evidence` / `discover_candidates` (existing tools)
  3. `get_resource`    -> on-demand single table/formula/figure retrieval (optional single-asset image)
  4. `propose_finding` -> grounded Agent proposal into owner's unverified Inbox (never auto-enters graph_links)
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from typing import Any

from . import access, graph_view, intake, parser_adapter, retrieval, suggestions
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .store import SourceStore

LIST_TOOL = "list_documents"
LIST_SCHEMA = {
    "name": LIST_TOOL,
    "description": "Step 1 (Paper Schema progressive disclosure): list compact overview cards "
                   "(title, revision, section outline, tables/figures/formulas index) for documents "
                   "visible within the authorized scope without dumping full text or image bytes.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "query": {"type": "string", "maxLength": 200},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        },
    },
    "annotations": {"readOnlyHint": True},
}

RESOURCE_TOOL = "get_resource"
RESOURCE_SCHEMA = {
    "name": RESOURCE_TOOL,
    "description": "Step 3 (Paper Schema on-demand asset fetch): retrieve one specific table, formula, "
                   "figure, or passage by `ref` or (`doc_id`, `ordinal`) within the authorized scope. "
                   "Set `include_image=true` only when visual inspection of that specific figure is needed.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "ref": {"type": "string"},
            "doc_id": {"type": "string"},
            "ordinal": {"type": "integer", "minimum": 0, "maximum": 10000},
            "include_image": {"type": "boolean"},
        },
    },
    "annotations": {"readOnlyHint": True},
}

PROPOSE_TOOL = "propose_finding"
PROPOSE_SCHEMA = {
    "name": PROPOSE_TOOL,
    "description": "Step 4 (Grounded Agent Proposal): submit a structured cross-document discovery "
                   "proposal to the owner's Approval Inbox. Every `source_ref`, `target_ref`, and "
                   "`verbatim_quote` is deterministically verified against the live authorized snapshot "
                   "(fail-closed on hallucination or stale refs). Proposals NEVER auto-enter the approved graph.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["headline", "why", "source_ref", "verbatim_quote"],
        "properties": {
            "headline": {"type": "string", "minLength": 2, "maxLength": 140},
            "why": {"type": "string", "minLength": 2, "maxLength": 400},
            "relation": {"type": "string", "maxLength": 40},
            "risk_note": {"type": "string", "maxLength": 180},
            "source_ref": {"type": "string"},
            "target_ref": {"type": "string"},
            "target_quote": {"type": "string", "minLength": 1, "maxLength": 600,
                             "description": "Optional unique literal excerpt of target_ref. Defaults to its opening text."},
            "verbatim_quote": {"type": "string", "minLength": 4, "maxLength": 600},
            "left_concept": {"type": "string", "maxLength": 100},
            "right_concept": {"type": "string", "maxLength": 100},
            "condition": {"type": "string", "maxLength": 200},
        },
    },
    "annotations": {"readOnlyHint": False},
}


def _install_inbox(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS inbox_proposals (
        id TEXT PRIMARY KEY,
        domain TEXT NOT NULL,
        grant_id TEXT NOT NULL,
        agent TEXT NOT NULL,
        created INTEGER NOT NULL,
        status TEXT NOT NULL,
        payload TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS inbox_prop_domain ON inbox_proposals(domain, status, created)")


def _doc_card(db, domain: str, doc_id: str, rev: int, raw_event: str, passages_count: int) -> dict[str, Any]:
    ev = json.loads(raw_event)
    binding = intake.binding(db, domain, doc_id)
    meta = binding["metadata"] if binding else {}
    title = meta.get("title") or meta.get("file") or doc_id
    media_type = ev.get("media_type", "text/plain")
    sha256 = ev.get("sha256", "")
    asset_map = retrieval.read_assets(db, domain, doc_id, rev)
    chunk_lookup: dict[int, tuple[str, int | None]] = {}
    if asset_map and retrieval.initialized(db):
        for ordinal, cid, page in db.execute(
            "SELECT ordinal, chunk_id, page FROM passages WHERE domain=? AND doc_id=? AND revision=? ORDER BY ordinal",
            (domain, doc_id, rev),
        ):
            if ordinal in asset_map:
                chunk_lookup[ordinal] = (cid, page)
    outline: list[dict[str, Any]] = []
    seen_sec: set[str] = set()
    asset_counts = {"table": 0, "figure": 0, "formula": 0}
    assets_index: list[dict[str, Any]] = []
    for ordinal, info in sorted(asset_map.items()):
        sec = info.get("section", "")
        cid, page = chunk_lookup.get(ordinal, ("", None))
        if sec and sec not in seen_sec and len(outline) < 16:
            seen_sec.add(sec)
            outline.append({"section": sec, "ordinal": ordinal, "page": page})
        atype = info.get("asset_type", "text")
        if atype in asset_counts:
            asset_counts[atype] += 1
            if len(assets_index) < 32:
                entry: dict[str, Any] = {
                    "ordinal": ordinal,
                    "asset_type": atype,
                    "asset_label": info.get("asset_label", ""),
                    "page": page,
                    "headers": info.get("headers", []),
                }
                if cid and sha256:
                    entry["ref"] = str(Reference(domain, doc_id, rev, sha256, cid))
                assets_index.append(entry)
    return {
        "doc_id": doc_id,
        "title": title,
        "revision": rev,
        "media_type": media_type,
        "sha256": sha256,
        "passages_count": passages_count,
        "outline": outline,
        "asset_counts": asset_counts,
        "assets": assets_index,
    }


def list_documents(home, token, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return scoped Paper-Schema overview cards without dumping body text or image payloads."""
    args = args or {}
    if not isinstance(args, dict):
        raise SourceError("invalid_arguments")
    query = str(args.get("query") or "").strip().casefold()
    limit = args.get("limit", 20)
    if type(limit) is not int or not 1 <= limit <= 50:
        raise SourceError("invalid_arguments")

    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        if grant["documents"] is not None:
            access.restrict_reads(db, grant["documents"])
        domain = grant["domain"]
        rows = db.execute(
            "SELECT doc_id, revision, event FROM heads WHERE source_id=? AND payload IS NOT NULL ORDER BY doc_id",
            (domain,),
        ).fetchall()
        cards: list[dict[str, Any]] = []
        counts = retrieval.passage_counts(db, domain)
        for doc_id, rev, raw_event in rows:
            card = _doc_card(db, domain, doc_id, rev, raw_event, counts.get(doc_id, 0))
            if query:
                hay = " ".join([
                    card["doc_id"],
                    card["title"],
                    *(o["section"] for o in card["outline"]),
                    *(a["asset_label"] for a in card["assets"]),
                    *(" ".join(a.get("headers") or []) for a in card["assets"]),
                ]).casefold()
                if query not in hay:
                    continue
            cards.append(card)
            if len(cards) >= limit:
                break
    return {
        "schema": "paper_schema/1",
        "domain": domain,
        "count": len(cards),
        "documents": cards,
    }


def resource(db, ref, ordinal, page, *, include_image=False):
    key = ref.domain, ref.doc_id, ref.revision
    asset = retrieval.read_assets(db, *key, ordinal=ordinal).get(ordinal, {})
    provider = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='parsed_documents'").fetchone():
        row = db.execute("""SELECT sha256, provider FROM parsed_documents
            WHERE domain=? AND doc_id=? AND revision=?""", key).fetchone()
        if row:
            if row[0] != ref.sha256:
                raise SourceError("resource_unavailable")
            provider = identity(row[1])

    pin = dict(ordinal=ordinal, asset_type=asset.get("asset_type", "text"))
    if provider:
        pin["provider"] = provider
    if page is not None:
        if type(page) is not int or not 1 <= page < 2**53:
            raise SourceError("resource_unavailable")
        pin["page"] = page
    images = []
    media_key = asset.pop("image_key", "")
    metadata = dict(asset)
    if provider:
        from .parse_session import meta
        info = meta(db, ref.domain, ref.doc_id)
        if info:
            if info.get("provider") != provider:
                raise SourceError("resource_unavailable")
            metadata.update(version=info.get("version"), config_sha256=info.get("config_sha256"))
    if media_key:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='parsed_media'").fetchone():
            raise SourceError("resource_unavailable")
        media = db.execute("""SELECT media_type, data FROM parsed_media
            WHERE domain=? AND doc_id=? AND revision=? AND media_key=?""", (*key, media_key)).fetchone()
        if not media or not media[1]:
            raise SourceError("resource_unavailable")
        mime, data = media
        metadata["media_type"] = mime
        pin["media_sha256"] = hashlib.sha256(data).hexdigest()
        if include_image:
            images.append(f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}")
    try:
        raw = json.dumps(metadata, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        raise SourceError("resource_unavailable") from None
    pin["metadata_sha256"] = hashlib.sha256(raw.encode()).hexdigest()
    return pin, asset, images


def get_resource_locked(db, domain: str, args: dict[str, Any]) -> dict[str, Any]:
    """Fetch a single resource (table/formula/figure/passage) inside an active scoped transaction."""
    include_image = bool(args.get("include_image", False))
    ref_str = args.get("ref")
    if ref_str is not None:
        if not isinstance(ref_str, str):
            raise SourceError("invalid_arguments")
        parsed = Reference.parse(ref_str)
        if parsed.domain != domain:
            raise SourceError("denied")
        res = retrieval.resolve(db, ref_str, domain)
        if res["status"] != "ok":
            raise SourceError(res["status"])
        doc_id = parsed.doc_id
        rev = parsed.revision
        prow = db.execute(
            "SELECT ordinal, chunk_id, page, body FROM passages WHERE domain=? AND doc_id=? AND revision=? AND chunk_id=?",
            (domain, doc_id, rev, parsed.chunk_id),
        ).fetchone()
        if not prow:
            raise SourceError("unresolved")
        ordinal, chunk_id, page, body = prow
        hrow = db.execute(
            "SELECT event, payload FROM heads WHERE source_id=? AND doc_id=? AND revision=? AND payload IS NOT NULL",
            (domain, doc_id, rev),
        ).fetchone()
        if not hrow:
            raise SourceError("missing")
        raw_event, payload = hrow
    else:
        doc_id = identity(args.get("doc_id"))
        ordinal = args.get("ordinal")
        if type(ordinal) is not int or not 0 <= ordinal <= 10000:
            raise SourceError("invalid_arguments")
        hrow = db.execute(
            "SELECT revision, event, payload FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
            (domain, doc_id),
        ).fetchone()
        if not hrow:
            raise SourceError("missing")
        rev, raw_event, payload = hrow
        prow = db.execute(
            "SELECT chunk_id, page, body FROM passages WHERE domain=? AND doc_id=? AND revision=? AND ordinal=?",
            (domain, doc_id, rev, ordinal),
        ).fetchone()
        if not prow:
            raise SourceError("missing")
        chunk_id, page, body = prow
        sha256 = json.loads(raw_event)["sha256"]
        ref_str = str(Reference(domain, doc_id, rev, sha256, chunk_id))

    ev = json.loads(raw_event)
    media_type = ev.get("media_type", "text/plain")
    pin, asset, image_urls = resource(db, Reference.parse(ref_str), ordinal, page, include_image=include_image)
    if include_image and not image_urls and media_type == "application/pdf" and page:
        image_urls = parser_adapter.extract_page_figures(payload, page, max_images=4)

    return {
        "schema": "resource/1",
        "ref": ref_str,
        "doc_id": doc_id,
        "revision": rev,
        "ordinal": ordinal,
        "page": page,
        "media_type": media_type,
        "asset_type": asset.get("asset_type", "text"),
        "asset_label": asset.get("asset_label", ""),
        "section": asset.get("section", ""),
        "headers": asset.get("headers", []),
        "bbox": asset.get("bbox"),
        "text": body,
        "asset_item": dict(ref=ref_str, resource=pin),
        "image_match": ("bound" if pin.get("media_sha256") else "candidate") if image_urls else "none",
        "image_urls": image_urls,
    }


def get_resource(home, token, args: dict[str, Any]) -> dict[str, Any]:
    """Scoped MCP / SDK entry point for on-demand single resource retrieval."""
    if not isinstance(args, dict):
        raise SourceError("invalid_arguments")
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        if grant["documents"] is not None:
            access.restrict_reads(db, grant["documents"])
        return get_resource_locked(db, grant["domain"], args)


def require_quote(body, quote):
    if not isinstance(quote, str) or not quote.strip() or quote not in body:
        raise SourceError("missing_quote")
    if body.find(quote, body.index(quote) + 1) >= 0:
        raise SourceError("ambiguous_quote")


def _can_propose(db, grant):
    return graph_view.enabled(db, grant) and suggestions.enabled(db, grant["id"])


def proposal_catalog(home, token):
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        return [PROPOSE_SCHEMA] if _can_propose(db, access.authorize(db, token)) else []


def propose_finding(home, token, args: dict[str, Any]) -> dict[str, Any]:
    """Verify verbatim anchors inside caller's scope and queue an unverified proposal in owner's Inbox."""
    if not isinstance(args, dict):
        raise SourceError("invalid_arguments")
    headline = str(args.get("headline") or "").strip()
    why = str(args.get("why") or "").strip()
    source_ref = args.get("source_ref")
    target_ref = args.get("target_ref")
    verbatim_quote = str(args.get("verbatim_quote") or "").strip()
    if (not 2 <= len(headline) <= 140 or not 2 <= len(why) <= 400
            or not isinstance(source_ref, str) or not 4 <= len(verbatim_quote) <= 600):
        raise SourceError("invalid_arguments")
    excerpt = args.get("target_quote")
    if excerpt is not None and (not target_ref or not isinstance(excerpt, str)
                                or not excerpt.strip() or len(excerpt) > 600):
        raise SourceError("invalid_arguments")
    if target_ref is not None and (not isinstance(target_ref, str) or not target_ref):
        raise SourceError("invalid_arguments")

    # Avoid creating a database for an unauthenticated request. Serialize
    # the final permission check with grant revocation and the inbox write.
    if not proposal_catalog(home, token):
        raise SourceError("denied")
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = access.authorize(db, token)
        if not _can_propose(db, grant):
            raise SourceError("denied")
        domain = grant["domain"]
        if grant["documents"] is not None:
            access.restrict_reads(db, grant["documents"])
        agent_row = db.execute("SELECT agent FROM grants WHERE id=?", (grant["id"],)).fetchone()
        agent_name = agent_row[0] if agent_row else "mcp-agent"

        # Hard fail-closed verification of source_ref, optional target_ref, and verbatim quote
        src_parsed = Reference.parse(source_ref)
        if src_parsed.domain != domain:
            raise SourceError("denied")
        access.check_document(grant["documents"], src_parsed.doc_id)
        src_res = retrieval.resolve(db, source_ref, domain)
        if src_res["status"] != "ok":
            raise SourceError(src_res["status"])
        require_quote(src_res["text"], verbatim_quote)

        tgt_doc = ""
        tgt_quote = ""
        if target_ref:
            tgt_parsed = Reference.parse(target_ref)
            if tgt_parsed.domain != domain:
                raise SourceError("denied")
            access.check_document(grant["documents"], tgt_parsed.doc_id)
            if tgt_parsed.doc_id == src_parsed.doc_id:
                raise SourceError("invalid_arguments")
            tgt_res = retrieval.resolve(db, target_ref, domain)
            if tgt_res["status"] != "ok":
                raise SourceError(tgt_res["status"])
            tgt_doc = tgt_parsed.doc_id
            tgt_quote = excerpt.strip() if excerpt else tgt_res["text"][:320]
            require_quote(tgt_res["text"], tgt_quote)

        _install_inbox(db)
        pid = "prop-" + secrets.token_hex(8)
        now = int(time.time())
        payload = {
            "headline": headline,
            "why": why,
            "relation": str(args.get("relation") or "跨文档洞察").strip()[:40] if target_ref else "单段标注",
            "risk_note": str(args.get("risk_note") or "").strip()[:180],
            "source_ref": source_ref,
            "source_doc": src_parsed.doc_id,
            "source_quote": verbatim_quote,
            "target_ref": target_ref or "",
            "target_doc": tgt_doc,
            "target_quote": tgt_quote,
            "left_concept": str(args.get("left_concept") or src_parsed.doc_id).strip()[:100],
            "right_concept": str(args.get("right_concept") or tgt_doc or headline[:48]).strip()[:100],
            "condition": str(args.get("condition") or "").strip()[:200],
        }
        db.execute(
            "INSERT INTO inbox_proposals VALUES(?,?,?,?,?,?,?)",
            (pid, domain, grant["id"], agent_name, now, "pending", json.dumps(payload, ensure_ascii=False)),
        )
    return {
        "schema": "proposal/1",
        "id": pid,
        "status": "pending_owner_review",
        "domain": domain,
        "verified_refs": [source_ref] + ([target_ref] if target_ref else []),
    }


def list_inbox_proposals(db, domain: str, offset: int = 0) -> list[dict[str, Any]]:
    """Owner helper: list pending Agent proposals for the Discovery Inbox with live freshness check."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='inbox_proposals'").fetchone():
        return []
    out: list[dict[str, Any]] = []
    for pid, agent, created, raw_payload in db.execute(
        "SELECT id, agent, created, payload FROM inbox_proposals WHERE domain=? AND status='pending' ORDER BY created DESC, id LIMIT 30 OFFSET ?",
        (domain, offset),
    ):
        p = json.loads(raw_payload)
        src_ok = retrieval.resolve(db, p["source_ref"], domain)["status"] == "ok"
        tgt_ok = (not p.get("target_ref")) or (retrieval.resolve(db, p["target_ref"], domain)["status"] == "ok")
        out.append({
            "id": pid,
            "agent": agent,
            "created": created,
            "current": src_ok and tgt_ok,
            **p,
        })
    return out


def set_proposal_status(db, domain: str, pid: str, status: str) -> dict[str, Any]:
    if status not in ("accepted", "dismissed"):
        raise SourceError("invalid_arguments")
    _install_inbox(db)
    row = db.execute(
        "SELECT payload FROM inbox_proposals WHERE id=? AND domain=? AND status='pending'",
        (pid, domain),
    ).fetchone()
    if not row:
        raise SourceError("missing")
    db.execute("UPDATE inbox_proposals SET status=? WHERE id=? AND domain=?", (status, pid, domain))
    return json.loads(row[0])
