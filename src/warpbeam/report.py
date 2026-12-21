"""Map invalid evidence to the report claims that require it."""
import hashlib
import json
import re

from . import audit
from .contracts import SourceError

TOOL = "audit_report"
ID = "[A-Za-z][A-Za-z0-9_-]{0,47}"
SCHEMA = {
    "name": TOOL,
    "description": "Check report citations in one reader snapshot. Give each claim a unique opaque ID "
                   "and all required zero-based indexes. Link every item to at least one claim. "
                   "Read structuredContent.status even on success. current confirms reference validity "
                   "only, never claim meaning. For needs_review, inspect review and issues.",
    "inputSchema": {"type": "object", "additionalProperties": False,
                    "required": ["items", "claims"], "properties": {
        **audit.SCHEMA["inputSchema"]["properties"],
        "claims": {"type": "array", "minItems": 1, "maxItems": audit.LIMIT, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "requires"],
            "properties": {
                "id": {"type": "string", "pattern": "^" + ID + "$"},
                "requires": {"type": "array", "minItems": 1, "maxItems": audit.LIMIT,
                             "uniqueItems": True, "items": {"type": "integer", "minimum": 0,
                                                           "maximum": audit.LIMIT - 1}}
            }}}}},
    "annotations": audit.SCHEMA["annotations"],
}


def validate(args):
    if (not isinstance(args, dict) or args.keys() != {"items", "claims"}
            or not isinstance(args["items"], list) or not 1 <= len(args["items"]) <= audit.LIMIT
            or not isinstance(args["claims"], list) or not 1 <= len(args["claims"]) <= audit.LIMIT):
        raise SourceError("invalid_arguments")
    ids, used = set(), set()
    for row in args["claims"]:
        if (not isinstance(row, dict) or row.keys() != {"id", "requires"}
                or not isinstance(row["id"], str) or not re.fullmatch(ID, row["id"])
                or row["id"] in ids):
            raise SourceError("invalid_arguments")
        indexes = row["requires"]
        if (not isinstance(indexes, list) or not 1 <= len(indexes) <= audit.LIMIT
                or any(type(i) is not int or not 0 <= i < len(args["items"]) for i in indexes)
                or len(set(indexes)) != len(indexes)):
            raise SourceError("invalid_arguments")
        ids.add(row["id"])
        used.update(indexes)
    if len(used) != len(args["items"]):
        raise SourceError("invalid_arguments")


def check(home, token, args):
    validate(args)
    result = audit.check(home, token, {"items": args["items"]})
    broken = {i["index"] for i in result["issues"]}
    review = []
    for row in args["claims"]:
        if affected := [i for i in row["requires"] if i in broken]:
            review.append({"id": row["id"], "indexes": affected})
    payload = json.dumps(args, sort_keys=True, separators=(",", ":")).encode()
    return {**result, "schema": "report/1", "claim_count": len(args["claims"]), "review": review,
            "report_sha256": hashlib.sha256(payload).hexdigest()}
