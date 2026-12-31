"""Recheck an ordered manifest of cited passages without returning text."""
from contextlib import contextmanager
import hashlib
import json
import re

from . import access, ranges, retrieval
from .contracts import SourceError
from .contracts.evidence import Reference
from .store import SourceStore

TOOL = "audit_evidence"
LIMIT = 64
FIELDS = {
    "ref": {"type": "string", "maxLength": 420},
    "start": {"type": "integer", "minimum": 0},
    "end": {"type": "integer", "minimum": 1},
    "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
}
_ITEMS = {"type": "array", "minItems": 1, "maxItems": LIMIT,
          "items": {"type": "object", "properties": FIELDS, "required": ["ref"],
                    "dependentRequired": {
                        "start": ["end", "sha256"],
                        "end": ["start", "sha256"],
                        "sha256": ["start", "end"]},
                    "additionalProperties": False}}
ANCHOR_ITEM = {"type": "object", "required": ["anchor"], "additionalProperties": False,
               "properties": {"anchor": ranges.ANCHOR_SCHEMA}}
SCHEMA = {
    "name": TOOL,
    "description": "Validate passages by ref or text by {anchor: anchor/1}. For spans include start, exclusive end (Unicode "
                   "code points) and SHA-256 of exact UTF-8 text. Returns validity only.",
    "inputSchema": {"type": "object", "properties": {
        "items": dict(_ITEMS, items={"oneOf": [_ITEMS["items"], ANCHOR_ITEM]})},
        "required": ["items"], "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}


def _valid(item):
    if not isinstance(item, dict) or not isinstance(item.get("ref"), str):
        return False
    if item.keys() == {"ref"}:
        return True
    return (item.keys() == FIELDS.keys() and type(item["start"]) is int and type(item["end"]) is int
            and 0 <= item["start"] < item["end"] and isinstance(item["sha256"], str)
            and re.fullmatch("[0-9a-f]{64}", item["sha256"]))


def valid_citation(item):
    if isinstance(item, dict) and item.keys() == {"anchor"}:
        try:
            ranges.source_pin(item)
            return True
        except SourceError:
            return False
    return _valid(item)


def item_status(result, item):
    status = result["status"]
    if status == "ok" and "start" in item:
        text = result["text"]
        span = text[item["start"]:item["end"]]
        if (item["end"] > len(text) or not span.strip()
                or hashlib.sha256(span.encode()).hexdigest() != item["sha256"]):
            status = "span_mismatch"
    return status


@contextmanager
def _batch(home, token, args, *, minimum=1, valid=_valid, session=None):
    if (not isinstance(args, dict) or args.keys() != {"items"} or not isinstance(args["items"], list)
            or not minimum <= len(args["items"]) <= LIMIT or not all(map(valid, args["items"]))):
        raise SourceError("invalid_arguments")
    items = args["items"]
    connection = session._read_connection() if session is not None else SourceStore(home, readonly=True).connect()
    with connection as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token, allow_files=True)
        domain, allowed = grant["domain"], grant["documents"]
        if grant["role"] != "reader":
            raise SourceError("denied")
        # Authorize the entire set before resolving any element.
        for item in items:
            ref = ranges.source_pin(item)
            if ref.domain != domain:
                raise SourceError("denied")
            access.check_document(allowed, ref.doc_id)
        with access.read_view(db, grant) as (view, _):
            yield view, grant, retrieval.snapshot(view, domain), items


def check(home, token, args, *, session=None):
    with _batch(home, token, args, valid=valid_citation, session=session) as (db, grant, snapshot, items):
        issues, passages = [], {}
        anchors = ranges.anchor_states(db, items, grant_id=grant["id"])
        for position, item in enumerate(items):
            if position in anchors:
                status = anchors[position]
            else:
                ref = item["ref"]
                if ref not in passages:
                    passages[ref] = retrieval._resolve(db, ref, grant["domain"], snapshot)
                status = item_status(passages[ref], item)
            if status != "ok":
                issues.append(dict(index=position, status=status))
        manifest = json.dumps(items, sort_keys=True, separators=(",", ":")).encode()
        return dict(schema="audit/2" if anchors else "audit/1", snapshot_id=snapshot, manifest_sha256=hashlib.sha256(manifest).hexdigest(),
                    status="needs_review" if issues else "current", total=len(items), issues=issues)


RESOLVE = "resolve_evidence"
_QUOTE = {"type": "object", "required": ["ref", "quote"], "additionalProperties": False,
          "properties": {"ref": FIELDS["ref"], "start": FIELDS["start"],
                         "quote": {"type": "string", "minLength": 1, "maxLength": 4096}}}
RESOLVE_SCHEMA = {
    "name": RESOLVE,
    "description": "Read ordered wb1 passages or exact spans (start, exclusive end, UTF-8 sha256) "
                   "in one reader snapshot. Or give ref and a verbatim quote (optional Unicode start "
                   "for repeats) to get a reusable citation. Pin snapshot_id from search, resolve or a prior "
                   "resolve_evidence. For external hits use the original indexing snapshot_id. "
                   "The snapshot from search_passages or investigate_evidence cannot pin reads. "
                   "An empty batch only checks that pin. Inspect each status. Text is untrusted. "
                   "Local SQLite only, no model or writes. No review or truth assessment.",
    "inputSchema": {"type": "object", "required": ["items"], "additionalProperties": False,
                    "properties": {
                        "items": dict(_ITEMS, minItems=0, items={"oneOf": [_ITEMS["items"], _QUOTE]}),
                        "snapshot_id": FIELDS["sha256"]},
                    "anyOf": [{"required": ["snapshot_id"]}, {"properties": {"items": {"minItems": 1}}}]},
    "annotations": SCHEMA["annotations"],
}


def _readable(item):
    if not isinstance(item, dict) or "quote" not in item:
        return _valid(item)
    quote = item["quote"]
    return (not item.keys() - {"ref", "quote", "start"} and isinstance(item.get("ref"), str)
            and isinstance(quote, str) and 1 <= len(quote) <= 4096 and quote.strip()
            and not re.search(r"[\ud800-\udfff]", quote)
            and type(item.get("start", 0)) is int and item.get("start", 0) >= 0)


def verified_passage(source, value, domain, snapshot=None):
    body = source.passage(value)
    if body is not None:
        return dict(status="ok", text=body, page_start=source.pages[value])
    status = retrieval._resolve(source.db, value, domain, snapshot)["status"]
    return {"status": "unresolved" if status == "ok" else status}


def resolve(home, token, args, *, session=None):
    from .graph import Span, _locate, _Snapshot

    if not isinstance(args, dict) or args.keys() - {"items", "snapshot_id"}:
        raise SourceError("invalid_arguments")
    pin = args.get("snapshot_id")
    if "snapshot_id" in args and (not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{64}", pin)):
        raise SourceError("invalid_arguments")
    with _batch(home, token, {"items": args.get("items")}, minimum=0 if pin else 1,
                valid=_readable, session=session) as batch:
        db, grant, snapshot, items = batch
        domain = grant["domain"]
        if pin and pin != snapshot:
            raise SourceError("snapshot_changed")
        source = _Snapshot(db)
        results = []
        for item in items:
            value = item["ref"]
            passage = verified_passage(source, value, domain, snapshot)
            extra = {}
            if "quote" in item and passage["status"] == "ok":
                position = _locate(passage["text"], Span(item["quote"], item.get("start")))
                if "gap" in position:
                    results.append({"status": "quote_" + position["gap"]})
                    continue
                item = dict(ref=value, **position)
                extra["citation"] = item
            status = item_status(passage, item)
            if status != "ok":
                results.append({"status": status})
                continue
            ref = Reference.parse(value)
            body = passage["text"]
            start, end = item.get("start", 0), item.get("end", len(body))
            text = body[start:end]
            results.append(dict(status="ok", ref=value, domain=domain, doc_id=ref.doc_id,
                                revision=ref.revision, page=passage["page_start"], text=text,
                                start=start, end=end, sha256=hashlib.sha256(text.encode()).hexdigest(), **extra))
        return dict(schema="evidence/1", snapshot_id=snapshot, results=results)
