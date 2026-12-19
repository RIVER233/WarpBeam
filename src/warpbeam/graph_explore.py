"""Bounded local graph/1 traversal without transitive inference."""
from time import monotonic

from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .graph_view import _view, counts


def _join(first, second):
    """The join node is a candidate key, never sufficient for identity by itself."""
    before, after = first["right_key"], second["left_key"]
    gaps = []
    if not before:
        gaps.append("missing_right_key")
    if not after:
        gaps.append("missing_left_key")
    mention = first["kind"] == second["kind"] == "mentions"
    if not gaps:
        a, b = before["text"], after["text"]
        if mention:
            a, b = a.casefold(), b.casefold()
        elif a.strip().casefold() == first["right"].casefold():
            gaps.append("bare_label")
        if a != b:
            return None
    if any(item["decision"] != "accepted" for item in (first, second)):
        gaps.append("pending_review")
    return {"nodes": [first["left"], first["right"], second["right"]],
            "basis": "shared_term" if mention else "matching_key",
            "steps": [first, second], "gaps": gaps}


def _rank(paths):
    # Prefer a new source before repeated paths from one document.
    groups = {}
    for path in paths:
        doc = Reference.parse(path["steps"][1]["source"]).doc_id
        groups.setdefault(doc, []).append(path)
    return [path for _, _, path in sorted(
        (n, doc, path) for doc, paths in groups.items() for n, path in enumerate(paths))]


def _contrast(paths):
    observations = [p["steps"][1] for p in paths if p["steps"][1]["kind"] == "association"]
    result = []
    for i, a in enumerate(observations):
        for b in observations[i + 1:]:
            if (a["left"] != b["left"] or a["right"] != b["right"]
                    or a["left_key"]["text"] != b["left_key"]["text"] or a["stance"] == b["stance"]):
                continue
            conditions = [a["condition"], b["condition"]]
            comparison = ("unknown" if not all(conditions) else
                          "same" if conditions[0] == conditions[1] else "different")
            result.append({"links": [a["id"], b["id"]], "conditions": conditions,
                           "comparison": comparison, "stances": [a["stance"], b["stance"]]})
    return result


def explore(home, token, start, goal=None, *, budget=256, limit=10, timeout_ms=2000):
    """Two directed steps only. Budget counts visible expansions, including cycles."""
    with _view(home, token) as view:
        return walk(view, start, goal, budget=budget, limit=limit, timeout_ms=timeout_ms)


def walk(view, start, goal=None, *, ref=None, budget=256, limit=10, timeout_ms=2000):
    identity(start)
    if goal is not None:
        identity(goal)
    if (type(budget) is not int or not 1 <= budget <= 4096
            or type(limit) is not int or not 1 <= limit <= 50
            or type(timeout_ms) is not int or not 1 <= timeout_ms <= 10000):
        raise SourceError("invalid_budget")
    paths, leads = [], []
    spent = 0
    exhausted = None
    until = monotonic() + timeout_ms / 1000

    def expired():
        nonlocal exhausted
        if monotonic() >= until:
            exhausted = "time"
            return True
        return False

    def expand(node):
        nonlocal spent, exhausted
        for link in view.links(left=node, stop=expired):
            if expired():
                return
            if spent >= budget:
                exhausted = "expansions"
                return
            spent += 1
            yield link
            if exhausted:
                return

    for first in expand(start):
        if ref is not None and first["source"] != ref:
            continue
        bridge = first["right"]
        if bridge == start:
            continue
        for second in expand(bridge):
            end = second["right"]
            if end in (start, bridge) or (goal is not None and end != goal):
                continue
            path = _join(first, second)
            if path:
                (leads if path["gaps"] else paths).append(path)
    if not exhausted and monotonic() >= until:
        exhausted = "time"

    shown = _rank(paths)[:limit]
    return dict(schema="graph/1", status="exhausted" if exhausted else "found" if paths else "no_path",
                exhausted=exhausted, expansions=spent, paths=shown, leads=_rank(leads)[:limit],
                truncated=len(paths) > limit or len(leads) > limit,
                contrasts=_contrast(shown), **counts([p["steps"][1] for p in shown]))
