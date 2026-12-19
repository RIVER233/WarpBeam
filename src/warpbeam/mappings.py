from dataclasses import dataclass, replace

from . import graph, semantics
from .contracts import SourceError, identity


@dataclass(frozen=True)
class Mapping:
    """Only the definition sentence and operation wording may differ."""
    definition: str
    operation: str
    reason: str


def validate(rule):
    m, a = rule.mapping, rule.alignment
    if (type(m) is not Mapping or not rule.meaning or not rule.bridge
            or any(type(s) is not str or not s.strip() or len(s) > n for s, n in
                   ((m.definition, 4096), (m.operation, 256), (m.reason, 1024)))
            or m.definition.strip() == a.definition.strip()
            or not semantics._literal(m.definition, a.unit)
            or not semantics._literal(m.definition, m.operation)):
        raise SourceError("invalid_mapping")
    target = replace(a, definition=m.definition)
    profile = replace(rule.meaning, operation=m.operation)
    semantics.validate(profile, target)
    semantics.validate_bridge(rule.bridge, profile, target)


def inputs(rule, role):
    profile, a = rule.get("meaning"), rule["alignment"]
    if role == "observation" and (m := rule.get("mapping")):
        return dict(profile, operation=m["operation"]), dict(a, definition=m["definition"])
    return profile, a


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS definition_reviews(
        domain TEXT, digest TEXT, version INTEGER, reviewer TEXT, decision TEXT, note TEXT,
        PRIMARY KEY(domain,digest,version)) WITHOUT ROWID""")


def review(view, digest, owner):
    row = view.snapshot.db.execute("""SELECT version,reviewer,decision,note FROM definition_reviews
        WHERE domain=? AND digest=? ORDER BY version DESC LIMIT 1""", (view.domain, digest)).fetchone()
    version, reviewer, decision, note = row or (0, None, "pending", None)
    ticket = graph._hash(f"mapping/1:{view.domain}:{digest}:{version}")
    result = dict(version=version, decision=decision, ticket=ticket)
    if owner:
        result.update(reviewer=reviewer, note=note)
    return result


def record(db, result, ticket, reviewer, decision, note):
    identity(reviewer)
    current = result.get("mapping_review")
    if not current or ticket != current["ticket"]:
        raise SourceError("stale")
    if (decision not in ("accepted", "rejected") or not isinstance(note, str)
            or not note.strip() or len(note) > 512 or decision == current["decision"]):
        raise SourceError("invalid_review")
    if reviewer.casefold() == result["rule"]["author"].casefold():
        raise SourceError("second_reader_required")
    db.execute("INSERT INTO definition_reviews VALUES(?,?,?,?,?,?)",
               (result["mapping_domain"], result["digest"], current["version"]+1,
                reviewer, decision, note))
