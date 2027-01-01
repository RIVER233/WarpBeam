"""Map invalid evidence to the report claims that require it."""
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import re

from . import audit, impact
from .contracts import SourceError

TOOL = "audit_report"
ID = "[A-Za-z][A-Za-z0-9_-]{0,47}"
SCHEMA = {
    "name": TOOL,
    "description": "Check refs and {anchor: anchor/1} items. Use zero-based requires and optional depends_on claim IDs. "
                   "Cover every item. Check status even on success. current validates refs only. "
                   "For needs_review see review and issues. Optional explain {claim, index} traces one dependency path.",
    "inputSchema": {"type": "object", "additionalProperties": False,
                    "required": ["items", "claims"], "properties": {
        **audit.SCHEMA["inputSchema"]["properties"],
        "explain": {"type": "object", "additionalProperties": False, "required": ["claim", "index"],
                    "properties": {"claim": {"type": "string", "pattern": "^" + ID + "$"},
                                   "index": {"type": "integer", "minimum": 0, "maximum": audit.LIMIT - 1}}},
        "claims": {"type": "array", "minItems": 1, "maxItems": audit.LIMIT, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "requires"],
            "properties": {
                "id": {"type": "string", "pattern": "^" + ID + "$"},
                "depends_on": {"type": "array", "minItems": 1, "maxItems": audit.LIMIT,
                               "uniqueItems": True, "items": {"type": "string", "pattern": "^" + ID + "$"}},
                "requires": {"type": "array", "minItems": 0, "maxItems": audit.LIMIT,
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
    for row in args["claims"]:
        if not isinstance(row, dict) or row.keys() not in ({"id", "requires"}, {"id", "requires", "depends_on"}):
            raise SourceError("invalid_arguments")
    return claim_basis(args["claims"], len(args["items"]))


def dependency_order(graph):
    try:
        return tuple(TopologicalSorter(graph).static_order())
    except CycleError:
        raise SourceError("dependency_cycle") from None


def claim_basis(claims, size, *, ancestors=None, error="invalid_arguments"):
    """Validate the DAG and expand claim and derived-item dependencies once."""
    graph, direct, used = {}, {}, set()
    for row in claims:
        key, indexes, deps = row.get("id"), row.get("requires"), row.get("depends_on", [])
        if (not isinstance(key, str) or not re.fullmatch(ID, key) or key in graph
                or not isinstance(deps, list) or len(deps) > len(claims)
                or not all(isinstance(d, str) for d in deps) or len(set(deps)) != len(deps)
                or ("depends_on" in row and not deps) or not (indexes or deps)
                or not isinstance(indexes, list) or len(indexes) > size
                or any(type(i) is not int or not 0 <= i < size for i in indexes)
                or len(set(indexes)) != len(indexes)):
            raise SourceError(error)
        graph[key] = deps
        direct[key] = indexes
        used.update(indexes)
    if any(d not in graph for deps in graph.values() for d in deps):
        raise SourceError(error)
    basis = {}
    for key in dependency_order(graph):
        indexes = set(direct[key])
        if ancestors is not None:
            for i in direct[key]:
                indexes.update(ancestors[i])
        for parent in graph[key]:
            indexes.update(basis[parent])
        used.update(indexes)
        basis[key] = sorted(indexes) if graph[key] or ancestors is not None else direct[key]
    if len(used) != size:
        raise SourceError(error)
    return basis


def check(home, token, args, *, session=None):
    # The optional view is not part of the pinned manifest or its digest.
    selector = None
    if isinstance(args, dict) and "explain" in args:
        args = args.copy()
        selector = args.pop("explain")
        if (not isinstance(selector, dict) or selector.keys() != {"claim", "index"}
                or not isinstance(selector["claim"], str) or type(selector["index"]) is not int):
            raise SourceError("invalid_arguments")
    basis = validate(args)
    if selector and selector["index"] not in basis.get(selector["claim"], ()):
        raise SourceError("invalid_arguments")
    result = audit.check(home, token, {"items": args["items"]}, session=session)
    if selector:
        index = selector["index"]
        status = next((i["status"] for i in result["issues"] if i["index"] == index), "current")
        result["explanation"] = dict(index=index, status=status,
                                     path=impact.path(args["claims"], selector["claim"], index))
    extended = result["schema"] == "audit/2" or any("depends_on" in c for c in args["claims"])
    if extended:
        result["basis"] = basis
    broken = {i["index"] for i in result["issues"]}
    review = impact.review(args["claims"], basis, broken)
    payload = json.dumps(args, sort_keys=True, separators=(",", ":")).encode()
    return {**result, "schema": "report/2" if extended else "report/1", "claim_count": len(args["claims"]), "review": review,
            "report_sha256": hashlib.sha256(payload).hexdigest()}
