"""Check literal values inside a reader's citations, without inferring claim meaning."""
import re

from . import audit, ranges, retrieval
from .contracts import SourceError, identity

TOOL = "verify_values"
SCHEMA = {
    "name": TOOL,
    "description": "Find exact case-sensitive values in the supplied citations. Optionally restrict each "
                   "value to specified document IDs. Inspect status and issues. A match only confirms "
                   "text occurrence, never meaning. Item indices and offsets within cited text are zero-based.",
    "inputSchema": {
        "type": "object", "additionalProperties": False, "required": ["items", "checks"],
        "properties": {
            **audit.SCHEMA["inputSchema"]["properties"],
            "snapshot_id": audit.FIELDS["sha256"],
            "checks": {"type": "array", "minItems": 1, "maxItems": audit.LIMIT, "items": {
                "type": "object", "required": ["value"], "additionalProperties": False,
                "properties": {
                    "value": {"type": "string", "minLength": 1, "maxLength": 256},
                    "documents": {"type": "array", "minItems": 1, "maxItems": 256, "uniqueItems": True,
                                  "items": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"}},
                },
            }},
        },
    },
    "annotations": audit.SCHEMA["annotations"],
}


def _pattern(value):
    """Respect ASCII token edges, signs and decimals, allowing e.g. Chinese unit suffixes."""
    left = r"(?<![a-zA-Z0-9_])" if re.match("[a-zA-Z0-9_]", value[0]) else ""
    right = r"(?![a-zA-Z0-9_])" if re.match("[a-zA-Z0-9_]", value[-1]) else ""
    if value.startswith(("-", "−")) and value[1:2].isdigit():
        left += r"(?<![0-9])"
    if value[0].isdigit():
        # The right endpoint in 1-20 is positive. A leading minus sign belongs to the number.
        left += r"(?<![0-9][.,])(?<!−)(?<![^0-9]-)(?<!\A-)"
    if value[-1].isdigit():
        right += r"(?![.,][0-9])"
    return re.compile(left + re.escape(value) + right)


def _validate(args):
    if not isinstance(args, dict) or args.keys() - {"items", "checks", "snapshot_id"}:
        raise SourceError("invalid_arguments")
    if "snapshot_id" in args and (not isinstance(args["snapshot_id"], str) or
                                  not re.fullmatch("[0-9a-f]{64}", args["snapshot_id"])):
        raise SourceError("invalid_arguments")
    checks = args.get("checks")
    if not isinstance(checks, list) or not 1 <= len(checks) <= audit.LIMIT:
        raise SourceError("invalid_arguments")
    for check in checks:
        if not isinstance(check, dict) or check.keys() - {"value", "documents"}:
            raise SourceError("invalid_arguments")
        value = check.get("value")
        if (not isinstance(value, str) or not 1 <= len(value) <= 256 or not value.strip()
                or re.search(r"[\ud800-\udfff]", value)):
            raise SourceError("invalid_arguments")
        if "documents" in check:
            docs = check["documents"]
            if not isinstance(docs, list) or not 1 <= len(docs) <= 256:
                raise SourceError("invalid_arguments")
            try:
                unique = {identity(d) for d in docs}
            except SourceError:
                raise SourceError("invalid_arguments") from None
            if len(unique) != len(docs):
                raise SourceError("invalid_arguments")


def _find(check, citations):
    pattern = _pattern(check["value"])
    docs = check.get("documents")
    status = "source_missing"
    for i, (doc, text) in enumerate(citations):
        if docs is not None and doc not in docs:
            continue
        if text is None:
            status = "unavailable"
            continue
        match = pattern.search(text)
        if match:
            return dict(status="found", index=i, start=match.start(), end=match.end())
        if status != "unavailable":
            status = "unmatched"
    return dict(status=status)


def verify(service, token, args):
    """Authorize the entire manifest, then check all values against a single snapshot."""
    _validate(args)
    with audit._batch(service.store.home, token, {"items": args.get("items")},
                      valid=audit.valid_citation, session=service) as (db, grant, snapshot, items):
        if args.get("snapshot_id", snapshot) != snapshot:
            raise SourceError("snapshot_changed")
        texts = {}
        anchors = ranges.anchor_states(db, items, grant_id=grant["id"], texts=texts)
        citations, issues, passages = [], [], {}
        for i, item in enumerate(items):
            doc = ranges.source_pin(item).doc_id
            if i in anchors:
                status = anchors[i]
                text = texts.get(i)
            else:
                ref = item["ref"]
                if ref not in passages:
                    passages[ref] = retrieval._resolve(db, ref, grant["domain"], snapshot)
                hit = passages[ref]
                status = audit.item_status(hit, item)
                text = hit["text"][item.get("start"):item.get("end")] if status == "ok" else None
            citations.append((doc, text))
            if status != "ok":
                issues.append(dict(index=i, status=status))
    results = [_find(check, citations) for check in args["checks"]]
    review = issues or any(row["status"] != "found" for row in results)
    return dict(schema="values/1", snapshot_id=snapshot, status="needs_review" if review else "found",
                results=results, issues=issues)
