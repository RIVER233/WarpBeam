"""Owner-pinned reports and read-only edition comparisons in one SQLite snapshot."""
from datetime import date
import json
import re
import secrets

from . import access, audit, clauses, ranges, report, retrieval
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .store import SourceStore

TOOL = "compare_edition"
SCHEMA = {
    "name": TOOL,
    "description": "Review likely changes for an owner-shared report on a date. "
                   "Resolve candidate references before interpretation. No approvals or rebinding.",
    "inputSchema": {"type": "object", "additionalProperties": False,
                    "required": ["project", "as_of"], "properties": {
                        "project": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                        "as_of": {"type": "string", "format": "date"}}},
    "annotations": audit.SCHEMA["annotations"],
}
FIELDS = {
    "pin": "name reviewer published report",
    "select": "project expected reviewer relation target scope published effective_from effective_until",
    "compare": "project as_of",
    "review": "project as_of reviewer ticket claim decision",
    "history": "project",
}


def _require(condition, reason="invalid_arguments"):
    if not condition:
        raise SourceError(reason)


def _date(value):
    _require(isinstance(value, str) and re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", value))
    try:
        date.fromisoformat(value)
    except ValueError:
        raise SourceError("invalid_arguments") from None


def _validate(action, args):
    _require(isinstance(args, dict) and args.keys() == set(FIELDS[action].split()))
    if "project" in args:
        _require(isinstance(args["project"], str) and re.fullmatch("[0-9a-f]{32}", args["project"]))
    for key in ("name", "reviewer"):
        if key in args:
            identity(args[key])
    for key in ("published", "as_of"):
        if key in args:
            _date(args[key])


def _append(db, key, seq, kind, body):
    db.execute("INSERT INTO edition_log VALUES(?,?,?,?)", (key, seq, kind, json.dumps(body)))
    return dict(project=key, seq=seq, action=kind)


def _log(db, key):
    _require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='edition_log'").fetchone(),
             "denied")
    rows = db.execute("SELECT seq,kind,body FROM edition_log WHERE project=? ORDER BY seq", (key,))
    events = [dict(seq=i, action=k, data=json.loads(body)) for i, k, body in rows]
    _require(events, "denied")
    return events


def _pin(db, args):
    data = args["report"]
    report.validate(data)
    items = data["items"]
    _require(all(map(audit.valid_citation, items)))
    refs = [ranges.source_pin(item) for item in items]
    base = refs[0]
    _require(all(ref.domain == base.domain for ref in refs))
    anchors = ranges.anchor_states(db, items)
    profiles = {}
    passages = None
    for i, (ref, item) in enumerate(zip(refs, items)):
        _require(citation_status(db, item, base.domain, "pin", anchors.get(i)) == "ok", "stale")
        if ref.doc_id == base.doc_id:
            if i in anchors:
                # An arbitrary quote is not a whole clause. Its replacement
                # requires review, never a fuzzy match on an unrelated window.
                profiles[str(i)] = None
            else:
                if passages is None:
                    passages = dict(clauses.passages(db, base))
                profiles[str(i)] = passages[str(ref)]
    db.execute("""CREATE TABLE IF NOT EXISTS edition_log(
        project TEXT,seq INTEGER,kind TEXT,body TEXT,PRIMARY KEY(project,seq))""")
    return _append(db, secrets.token_hex(16), 1, "pin", dict(args, profiles=profiles))


def _base(pin):
    return ranges.source_pin(pin["report"]["items"][0])


def citation_status(db, item, domain, snapshot, anchor_status=None):
    if "anchor" in item:
        if ranges.source_pin(item).domain != domain:
            raise SourceError("denied")
        return anchor_status or ranges.anchor_states(db, [item])[0]
    return audit.item_status(retrieval._resolve(db, item["ref"], domain, snapshot), item)


def _select(db, args, events):
    _require(type(args["expected"]) is int and args["expected"] == len(events), "conflict")
    pin = events[0]["data"]
    base = _base(pin)
    target = Reference.parse(args["target"])
    relation, scope = args["relation"], args["scope"]
    _require(relation in ("revision", "updates", "supersedes", "partial"))
    _require(target.domain == base.domain and args["published"] >= pin["published"])
    if relation == "revision":
        _require(target.doc_id == base.doc_id and target.revision > base.revision)
    else:
        _require(target.doc_id != base.doc_id)
    supported = {int(i) for i in pin["profiles"]}
    _require(isinstance(scope, list) and scope and all(type(i) is int and i in supported for i in scope)
             and len(scope) == len(set(scope)))
    if relation in ("revision", "supersedes"):
        _require(set(scope) == supported)
    start, end = args["effective_from"], args["effective_until"]
    if start is not None:
        _date(start)
    if end is not None:
        _date(end)
        _require(start and start < end)
    _require(retrieval._resolve(db, str(target), base.domain, "select")["status"] == "ok", "stale")
    return _append(db, args["project"], len(events)+1, "select", args)


def _window(plan, day):
    if not plan:
        return "pinned"
    if plan["published"] > day:
        return "unpublished"
    if not plan["effective_from"]:
        return "unknown"
    if day < plan["effective_from"]:
        return "upcoming"
    if plan["effective_until"] and day >= plan["effective_until"]:
        return "expired"
    return "active"


def _compare(db, args, events, grant):
    pin = events[0]["data"]
    base, data = _base(pin), pin["report"]
    plan = next((e["data"] for e in reversed(events) if e["action"] == "select"), None)
    domain, allowed = grant["domain"], grant["documents"]
    _require(base.domain == domain and args["as_of"] >= pin["published"], "denied")
    # The randomly shared project key alone never grants document access.
    for item in data["items"] + ([{"ref": plan["target"]}] if plan else []):
        ref = ranges.source_pin(item)
        _require(ref.domain == domain, "denied")
        access.check_document(allowed, ref.doc_id)
    if allowed is not None:
        access.restrict_reads(db, allowed)
    snapshot = retrieval.snapshot(db, domain)
    window = _window(plan, args["as_of"])
    candidates = []
    if plan:
        target = Reference.parse(plan["target"])
        current = retrieval._resolve(db, plan["target"], domain, snapshot)
        if current["status"] != "ok":
            window = "target_stale"
        elif window == "active" and any(pin["profiles"].get(str(i)) for i in plan["scope"]):
            candidates = clauses.passages(db, target)
    head = db.execute("SELECT event FROM heads WHERE source_id=? AND doc_id=?",
                      (domain, base.doc_id)).fetchone()
    withdrawn = bool(head and json.loads(head[0])["operation"] == "withdraw")
    details, urgent, affected = [], set(), set()
    anchors = ranges.anchor_states(db, data["items"])
    basis = report.validate(data)
    for i, item in enumerate(data["items"]):
        status = citation_status(db, item, domain, snapshot, anchors.get(i))
        entry = dict(index=i, citation=status, change="none")
        if status == "ok":
            entry["source"] = item.get("anchor", item.get("ref"))
        profile = pin["profiles"].get(str(i))
        if str(i) in pin["profiles"] and withdrawn:
            entry["change"] = "withdrawn"
        elif plan and i in plan["scope"]:
            if window in ("active", "unknown", "expired", "target_stale"):
                affected.add(i)
                if window == "active" and profile is None:
                    entry["change"] = "review_anchor"
                else:
                    entry.update(clauses.align(profile, candidates) if candidates else {"change": window})
        if status != "ok":
            affected.add(i)
            if entry["change"] == "none":
                entry["change"] = "unavailable"
        if i in affected and entry["change"] not in ("identical", "format", "moved", "renumbered"):
            urgent.add(i)
        details.append(entry)
    review = []
    for row in data["claims"]:
        indexes = [i for i in basis[row["id"]] if i in affected]
        if indexes:
            review.append(dict(id=row["id"], indexes=indexes, requires=row["requires"],
                               priority="first" if urgent.intersection(indexes) else "verify"))
    review.sort(key=lambda row: row["priority"])
    extended = bool(anchors) or any("depends_on" in row for row in data["claims"])
    out = dict(schema="edition/2" if extended else "edition/1", project=args["project"], seq=len(events), as_of=args["as_of"],
               snapshot_id=snapshot, applicability=window, relation=plan["relation"] if plan else None,
               items=details, review=review, status="needs_review" if review else "current")
    if plan:
        out["selection"] = {k:plan[k] for k in ("published","effective_from","effective_until","scope")}
        if window != "target_stale":
            out["basis"] = plan["target"]
    out["ticket"] = clauses.digest(json.dumps(out, sort_keys=True, separators=(",", ":")))
    return out


def run(home, action, args, token=None):
    _validate(action, args)
    readonly = action in ("compare", "history")
    with SourceStore(home, readonly=readonly).connect() as db:
        db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
        if action == "pin":
            return _pin(db, args)
        if action in ("compare", "review"):
            grant = access.authorize(db, token)
            _require(grant["role"] == "reader", "denied")
        events = _log(db, args["project"])
        if action == "history":
            events[0]["data"].pop("profiles")
            return {"events": events}
        if action == "select":
            return _select(db, args, events)
        out = _compare(db, args, events, grant)
        if action == "compare":
            return out
        _require(args["ticket"] == out["ticket"], "conflict")
        _require(args["decision"] in ("revise", "retain", "defer") and
                 any(r["id"] == args["claim"] for r in out["review"]))
        return _append(db, args["project"], len(events)+1, "review", dict(args, snapshot_id=out["snapshot_id"]))


def compare(home, token, args):
    return run(home, "compare", args, token)
