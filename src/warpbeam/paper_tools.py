"""Paper-Schema progressive disclosure tools for MCP Agents and ScopedReader.

Implements a 4-step Agent-friendly protocol strictly enforcing scoped ACL isolation:
  1. `list_documents`  -> compact document/outline/asset overview cards (low tokens, zero raw dump)
  2. `search` / `investigate_evidence` / `discover_candidates` (existing tools)
  3. `read_page` / `get_resource` -> page passages or a single asset (optional image)
  4. `propose_finding` -> grounded Agent proposal into owner's unverified Inbox (never auto-enters graph_links)
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from typing import Any

from . import access, assets, graph, graph_view, intake, parser_adapter, retrieval, suggestions
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .store import SourceStore

LIST_TOOL = "list_documents"
LIST_SCHEMA = {
    "name": LIST_TOOL,
    "description": "List visible documents by ID. Query matches card metadata by substring. "
                   "Use next_offset as offset with the same query and listing_id until null. "
                   "Restart on snapshot_changed. Count covers this page, total covers all matches.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "query": {"type": "string", "maxLength": 200},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            "offset": {"type": "integer", "minimum": 0, "default": 0},
            "listing_id": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        },
    },
    "annotations": {"readOnlyHint": True},
}

PAGE_TOOL = "read_page"
PAGE_SCHEMA = {
    "name": PAGE_TOOL,
    "description": "Read physical PDF page (1-based, covers count). Check originals for gaps. "
                   "Cite each ref. Continue with next_offset and a returned ref.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["doc_id", "page"],
        "properties": {
            "doc_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "page": {"type": "integer", "minimum": 1, "maximum": 2**53 - 1},
            "ref": {"type": "string", "maxLength": 420,
                    "description": "Pin revision with a live passage ref."},
            "offset": {"type": "integer", "minimum": 0, "maximum": retrieval.MAX_CHUNKS, "default": 0,
                       "description": "Passage ordinal from document start."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 20},
        },
    },
    "annotations": {"readOnlyHint": True},
}

RESOURCE_TOOL = "get_resource"
RESOURCE_SCHEMA = {
    "name": RESOURCE_TOOL,
    "description": "Get a table, formula, figure or passage by ref or (doc_id, ordinal). "
                   "Request images only for visual inspection.",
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
                   "before saving. Optional pack_asset record uses only hosted references in this domain. "
                   "Same-grant retries reuse the ID. Shared limit of 50 submissions. No auto-approval.",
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
                             "description": "Optional unique literal excerpt of target_ref. Defaults to the whole passage up to 600 characters."},
            "verbatim_quote": {"type": "string", "minLength": 4, "maxLength": 600},
            "left_concept": {"type": "string", "maxLength": 100},
            "right_concept": {"type": "string", "maxLength": 100},
            "condition": {"type": "string", "maxLength": 200},
            "asset": assets.HOSTED_SCHEMA,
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


def list_documents(home, token, args: dict[str, Any]) -> dict[str, Any]:
    """Return scoped Paper-Schema overview cards without dumping body text or image payloads."""
    if not isinstance(args, dict) or args.keys() - LIST_SCHEMA["inputSchema"]["properties"].keys():
        raise SourceError("invalid_arguments")
    query = args.get("query", "")
    limit, offset = args.get("limit", 20), args.get("offset", 0)
    pin = args.get("listing_id")
    if (type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or offset < 0
            or not isinstance(query, str) or len(query) > 200 or re.search(r"[\ud800-\udfff]", query)
            or ("listing_id" in args and (not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{64}", pin)))):
        raise SourceError("invalid_arguments")
    query = query.strip().casefold()

    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        if grant["documents"] is not None:
            access.restrict_reads(db, grant["documents"])
        domain = grant["domain"]
        rows = db.execute(
            "SELECT doc_id, revision, event FROM heads WHERE source_id=? AND payload IS NOT NULL ORDER BY doc_id",
            (domain,),
        )
        # The lexical snapshot alone omits unindexed heads and the metadata filter.
        # Pin the ordered matching revisions too. Never hash a row outside this grant.
        digest = hashlib.sha256(json.dumps(["listing/1", domain, query, retrieval.snapshot(db, domain)]).encode())
        cards: list[dict[str, Any]] = []
        counts = retrieval.passage_counts(db, domain)
        total = 0
        for doc_id, rev, raw_event in rows:
            card = None
            if query or offset <= total < offset + limit:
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
            digest.update(raw_event.encode() + b"\0")
            if offset <= total < offset + limit:
                cards.append(card)
            total += 1
        listing_id = digest.hexdigest()
        if pin is not None and pin != listing_id:
            raise SourceError("snapshot_changed")
    end = offset + len(cards)
    return {
        "schema": "paper_schema/1",
        "domain": domain,
        "listing_id": listing_id,
        "offset": offset,
        "next_offset": end if end < total else None,
        "total": total,
        "truncated": end < total,
        "count": len(cards),
        "documents": cards,
    }


def read_page(home, token, args):
    """Read a single indexed page within one authorized, read-only transaction."""
    schema = PAGE_SCHEMA["inputSchema"]
    if (not isinstance(args, dict) or args.keys() - schema["properties"].keys()
            or not set(schema["required"]) <= args.keys()):
        raise SourceError("invalid_arguments")
    for key in ("page", "offset", "limit"):
        spec = schema["properties"][key]
        value = args.get(key, spec.get("default"))
        if type(value) is not int or not spec["minimum"] <= value <= spec["maximum"]:
            raise SourceError("invalid_arguments")
    doc_id, page = identity(args["doc_id"]), args["page"]
    offset, limit = args.get("offset", 0), args.get("limit", 20)
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        domain = grant["domain"]
        access.check_document(grant["documents"], doc_id)
        with access.read_view(db, grant) as (view, _):
            if "ref" in args:
                ref = Reference.parse(args["ref"])
                if (ref.domain, ref.doc_id) != (domain, doc_id):
                    raise SourceError("denied")
                anchor = retrieval.resolve(view, args["ref"], domain)
                if anchor["status"] != "ok":
                    raise SourceError(anchor["status"])
                revision, snapshot = ref.revision, anchor["snapshot_id"]
            else:
                row = view.execute("""SELECT revision FROM heads WHERE source_id=? AND doc_id=?
                    AND payload IS NOT NULL""", (domain, doc_id)).fetchone()
                if not row:
                    raise SourceError("missing")
                revision, snapshot = row[0], retrieval.snapshot(view, domain)
            hits = retrieval.page_hits(view, domain, doc_id, revision, page, offset, limit + 1)
    return dict(schema="page/1", doc_id=doc_id, revision=revision, page=page, snapshot_id=snapshot,
                offset=offset, next_offset=hits[limit]["ordinal"] if len(hits) > limit else None,
                passages=hits[:limit])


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


def _can_propose(db, grant):
    return graph_view.enabled(db, grant) and suggestions.enabled(db, grant["id"])


def proposal_catalog(home, token):
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        return [PROPOSE_SCHEMA] if _can_propose(db, access.authorize(db, token)) else []


def _payload(source, grant, args):
    schema = PROPOSE_SCHEMA["inputSchema"]
    if (not isinstance(args, dict) or args.keys() - schema["properties"].keys()
            or not set(schema["required"]) <= args.keys()):
        raise SourceError("invalid_arguments")
    for key, value in args.items():
        if key == "asset" or (key == "target_ref" and value is None):
            continue
        spec = schema["properties"][key]
        if (not isinstance(value, str) or not spec.get("minLength", 0) <= len(value.strip())
                or len(value) > spec.get("maxLength", 420) or any(0xd800 <= ord(c) <= 0xdfff for c in value)):
            raise SourceError("invalid_arguments")
    target = args.get("target_ref")
    if target == "" or ("target_quote" in args and not target):
        raise SourceError("invalid_arguments")
    refs = [args["source_ref"]] + ([target] if target else [])
    docs = []
    for value in refs:
        ref = Reference.parse(value)
        if ref.domain != grant["domain"]:
            raise SourceError("denied")
        access.check_document(grant["documents"], ref.doc_id)
        docs.append(ref.doc_id)
    quote = args.get("target_quote", "")
    if target and not quote:
        quote = source.passage(target)
        if quote is None:
            raise SourceError("stale")
        if len(quote) > 600:
            raise SourceError("target_quote_required")
    title = args["headline"].strip()
    payload = dict(headline=title, why=args["why"].strip(),
                   relation=(args.get("relation", "").strip() or "跨文档洞察") if target else "单段标注",
                   risk_note=args.get("risk_note", "").strip(), condition=args.get("condition", "").strip(),
                   source_ref=refs[0], source_doc=docs[0], source_quote=args["verbatim_quote"],
                   target_ref=target or "", target_doc=docs[1] if target else "", target_quote=quote,
                   left_concept=args.get("left_concept", "").strip() or docs[0][:100],
                   right_concept=args.get("right_concept", "").strip() or (docs[1][:100] if target else title[:48]))
    if "asset" in args:
        payload["asset"] = args["asset"]
    return payload


def check_anchors(source, grant, payload):
    args = dict(kind="claim", ref=payload["source_ref"], quote=payload.get("source_quote"))
    if payload["target_ref"]:
        args.update(kind="link", other_ref=payload["target_ref"], other_quote=payload.get("target_quote"))
    if not args["quote"] or (payload["target_ref"] and not args["other_quote"]):
        raise SourceError("missing_quote")
    try:
        evidence = suggestions.anchors(source, grant, args)
    except SourceError as exc:
        code = {"quote_missing": "missing_quote", "quote_ambiguous": "ambiguous_quote",
                "quote_blank": "missing_quote", "same_document": "invalid_arguments"}.get(str(exc))
        if code:
            raise SourceError(code) from None
        raise
    for item, side in zip(evidence, ("source", "target")):
        if item["doc_id"] != payload.get(side + "_doc", item["doc_id"]):
            raise SourceError("proposal_mismatch")
    return evidence


def _verify(source, grant, payload):
    if not _can_propose(source.db, grant):
        raise SourceError("denied")
    evidence = check_anchors(source, grant, payload)
    if "asset" in payload and assets.check_hosted(source, grant, payload["asset"])["issues"]:
        raise SourceError("stale")
    return evidence


def propose_finding(home, token, args):
    if not proposal_catalog(home, token):
        raise SourceError("denied")
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        grant = access.authorize(db, token)
        key, domain = grant["id"], grant["domain"]
        with access.read_view(db, grant) as (view, _):
            source = graph._Snapshot(view)
            payload = _payload(source, grant, args)
            evidence = _verify(source, grant, payload)
            snapshot = retrieval.snapshot(view, domain)
        pid, created = suggestions.enqueue(db, key, payload, snapshot, finding=True)
        _install_inbox(db)
        # Older reviewers only read 'pending' and cannot check additional evidence.
        if created:
            db.execute("""INSERT INTO inbox_proposals
                SELECT ?,domain,id,agent,?,'queued',? FROM grants WHERE id=?""",
                       (pid, int(time.time()), json.dumps(payload, ensure_ascii=False), key))
        row = db.execute("SELECT status,payload FROM inbox_proposals WHERE id=? AND grant_id=?", (pid, key)).fetchone()
        if not row:
            raise SourceError("proposal_mismatch")
        status, raw = row
        existing = json.loads(raw)
        existing.pop("publication", None)
        if existing != payload:
            raise SourceError("proposal_mismatch")
        return dict(schema="proposal/1", id=pid, domain=domain, verified_refs=[e["ref"] for e in evidence],
                    status="pending_owner_review" if status == "queued" else status)


def _read(source, grant, pid, raw):
    payload = json.loads(raw)
    publication = payload.pop("publication", None)
    evidence = _verify(source, grant, payload)
    legacy = re.fullmatch(r"prop-[0-9a-f]{16}", pid)
    if not legacy and pid != "prop-" + suggestions.submission_id(grant["id"], payload):
        raise SourceError("proposal_mismatch")
    return payload, evidence, publication


def inspect_finding(db, grant, pid):
    row = db.execute("SELECT payload FROM inbox_proposals WHERE id=? AND grant_id=? AND domain=?",
                     (pid, grant["id"], grant["domain"])).fetchone()
    if not row:
        raise SourceError("unavailable")
    payload, evidence, publication = _read(graph._Snapshot(db), grant, pid, row[0])
    return dict(schema="proposal/1", proposal=payload, evidence=evidence,
                publication=publication, snapshot=retrieval.snapshot(db, grant["domain"]))


def _pending(db, domain, pid=None, offset=0):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='inbox_proposals'").fetchone():
        return
    sql = """SELECT p.id,g.id,g.agent,g.digest,p.created,p.payload,s.review FROM inbox_proposals p
        JOIN grants g ON p.grant_id=g.id AND p.agent=g.agent AND p.domain=g.domain
        JOIN suggestion_access a ON a.grant_id=g.id JOIN graph_access t ON t.grant_id=g.id
        LEFT JOIN suggestions s ON s.id=p.id AND s.grant_id=g.id
        WHERE g.domain=? AND g.revoked=0 AND g.expires>? AND g.role='reader'
        AND (p.status='pending' OR (p.status='queued' AND s.id IS NOT NULL))"""
    params = [domain, int(time.time())]
    if pid is not None:
        sql += " AND p.id=?"
        params.append(pid)
    sql += " ORDER BY p.created DESC,p.id LIMIT 30 OFFSET ?"
    for uid, key, agent, digest, created, raw, vote in db.execute(sql, (*params, offset)):
        grant = dict(id=key, domain=domain, role="reader", documents=access.scope(db, key, digest))
        yield dict(id=uid, agent=agent, created=created), grant, raw, json.loads(vote) if vote else None


def list_inbox_proposals(db, domain, offset=0):
    source = graph._Snapshot(db)
    out = []
    for meta, grant, raw, vote in _pending(db, domain, offset=offset):
        try:
            payload, _, _ = _read(source, grant, meta["id"], raw)
        except (SourceError, ValueError, KeyError, TypeError):
            out.append(dict(id=meta["id"], current=False))
        else:
            if vote:
                meta["assessment"] = vote["decision"]
            out.append(dict(payload, **meta, current=True))
    return out


def decide(db, domain, pid, reviewer, publish=None):
    row = next(_pending(db, domain, pid), None)
    if not row:
        raise SourceError("missing")
    meta, grant, raw, _ = row
    if meta["agent"] == reviewer:
        raise SourceError("denied")
    link = None
    if publish:
        payload, _, _ = _read(graph._Snapshot(db), grant, pid, raw)
        link = publish(dict(payload, agent=meta["agent"], proposal_id=pid))
    status = "accepted" if link else "dismissed"
    decision = dict(status=status, reviewer=reviewer, link=link, at=int(time.time()))
    db.execute("UPDATE inbox_proposals SET status=?,payload=? WHERE id=?",
               (status, json.dumps(dict(json.loads(raw), publication=decision), ensure_ascii=False), pid))
    return dict(id=link or pid, proposal_id=pid, status=status)
