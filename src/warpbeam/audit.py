"""Recheck an ordered manifest of cited passages without returning text."""
import hashlib
import json
import re

from . import access, retrieval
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
SCHEMA = {
    "name": TOOL,
    "description": "Recheck up to 64 wb1 passages together. For an exact span also provide "
                   "start, end (exclusive Unicode code points) and SHA-256 of its UTF-8 text. "
                   "Returns positions and validity only. Does not judge meaning or approve.",
    "inputSchema": {"type": "object", "properties": {
        "items": {"type": "array", "minItems": 1, "maxItems": LIMIT,
                  "items": {"type": "object", "properties": FIELDS, "required": ["ref"],
                            "additionalProperties": False}}},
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


def item_status(result, item):
    status = result["status"]
    if status == "ok" and "start" in item:
        text = result["text"]
        span = text[item["start"]:item["end"]]
        if (item["end"] > len(text) or not span.strip()
                or hashlib.sha256(span.encode()).hexdigest() != item["sha256"]):
            status = "span_mismatch"
    return status


def check(home, token, args):
    if (not isinstance(args, dict) or args.keys() != {"items"} or not isinstance(args["items"], list)
            or not 1 <= len(args["items"]) <= LIMIT or not all(map(_valid, args["items"]))):
        raise SourceError("invalid_arguments")
    items = args["items"]
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        domain, allowed = grant["domain"], grant["documents"]
        if grant["role"] != "reader":
            raise SourceError("denied")
        # Authorize the entire set before resolving any element.
        for item in items:
            ref = Reference.parse(item["ref"])
            if ref.domain != domain:
                raise SourceError("denied")
            access.check_document(allowed, ref.doc_id)
        if allowed is not None:
            access.restrict_reads(db, allowed)
        snapshot = retrieval.snapshot(db, domain)
        issues = []
        for position, item in enumerate(items):
            result = retrieval._resolve(db, item["ref"], domain, snapshot)
            status = item_status(result, item)
            if status != "ok":
                issues.append(dict(index=position, status=status))
        manifest = json.dumps(items, sort_keys=True, separators=(",", ":")).encode()
        return dict(schema="audit/1", snapshot_id=snapshot, manifest_sha256=hashlib.sha256(manifest).hexdigest(),
                    status="needs_review" if issues else "current", total=len(items), issues=issues)
