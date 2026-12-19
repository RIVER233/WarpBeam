"""Local discovery/1 and /2: check two reviewed inputs, never infer a conclusion."""
from dataclasses import asdict, dataclass
import json

from . import access, disputes, graph, graph_view, mappings, papers, semantics, segments
from .semantics import Alignment, Meaning, Measurement
from .contracts import SourceError, identity
from .contracts.evidence import Reference


@dataclass(frozen=True)
class Rule:
    name: str
    revision: int
    author: str
    alignment: Alignment
    premise: str
    observation: str
    explanation: str
    exceptions: tuple[str, ...] = ()
    meaning: Meaning | None = None
    bridge: str | None = None
    measurement_bridge: str | None = None
    opposites: tuple[str, ...] = ()
    mapping: mappings.Mapping | None = None


def _raw(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_rules(
        domain TEXT, name TEXT, revision INTEGER, digest TEXT, body TEXT,
        PRIMARY KEY(domain,name,revision))""")
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_access(
        grant_id TEXT, name TEXT, digest TEXT, PRIMARY KEY(grant_id,name))""")
    db.execute("""CREATE TABLE IF NOT EXISTS discovery_claims(
        domain TEXT, slot TEXT, link TEXT, review INTEGER, revision INTEGER,
        PRIMARY KEY(domain,slot,link,review))""")


def _valid_text(value, maximum):
    return isinstance(value, str) and len(value) <= maximum and bool(value.strip())


def publish(home, domain, rule):
    """Owner approves an immutable, declarative rule. No executable expressions."""
    identity(domain)
    if (type(rule) is not Rule or type(rule.alignment) is not Alignment
            or type(rule.revision) is not int or not 1 <= rule.revision < 2**63
            or not _valid_text(rule.explanation, 1024)
            or type(rule.exceptions) is not tuple or len(rule.exceptions) > 4
            or type(rule.opposites) is not tuple or len(rule.opposites) > 3
            or (rule.opposites and rule.meaning is None)):
        raise SourceError("invalid_rule")
    a = rule.alignment
    for item in (rule.name, rule.author, a.variable, rule.premise, rule.observation, *rule.exceptions, *rule.opposites):
        identity(item)
    if (not _valid_text(a.definition, 4096) or not _valid_text(a.unit, 128)
            or not _valid_text(a.condition, 256)
            or a.definition.strip().casefold() == a.variable.casefold()
            or len(set((rule.observation, *rule.exceptions, *rule.opposites)))
            != len(rule.exceptions) + len(rule.opposites) + 1):
        raise SourceError("invalid_rule")
    if rule.meaning is not None:
        semantics.validate(rule.meaning, a)
    fields = asdict(rule)
    if rule.mapping is None:
        del fields["mapping"]
    else:
        mappings.validate(rule)
    if not rule.opposites:
        del fields["opposites"]
    if rule.meaning is None:
        del fields["meaning"]  # Preserve discovery/1 digests and existing grants.
    for key in ("bridge", "measurement_bridge"):
        if fields[key] is None:
            del fields[key]  # Keep previous digests byte-for-byte stable.
            continue
        target, alignment = rule.meaning, a
        if key == "measurement_bridge":
            if target is None or target.measurement is None:
                raise SourceError("invalid_bridge")
            target = target.measurement
            alignment = target.alignment
        semantics.validate_bridge(fields[key], target, alignment)
    body = _raw(fields)
    digest = graph._hash(body)
    with access.owner(home) as db:
        _install(db)
        if rule.meaning:
            semantics.install(db)
        if rule.mapping:
            mappings.install(db)
        last = db.execute("""SELECT revision,digest FROM discovery_rules
            WHERE domain=? AND name=? ORDER BY revision DESC LIMIT 1""",
                          (domain, rule.name)).fetchone()
        if last and last[1] == digest:
            return digest
        if rule.revision != (last[0] if last else 0) + 1:
            raise SourceError("conflict")
        db.execute("INSERT INTO discovery_rules VALUES(?,?,?,?,?)",
                   (domain, rule.name, rule.revision, digest, body))
    return digest


def enable(home, grant_id, name, digest):
    """Separately allow this graph reader to see this exact rule text."""
    identity(name)
    with access.owner(home) as db:
        _install(db)
        if not db.execute("""SELECT 1 FROM grants g JOIN discovery_rules r ON g.domain=r.domain
                WHERE g.id=? AND g.revoked=0 AND r.name=? AND r.digest=?
                  AND r.revision=(SELECT max(revision) FROM discovery_rules
                      WHERE domain=g.domain AND name=r.name)""", (grant_id, name, digest)).fetchone():
            raise SourceError("denied")
        db.execute("INSERT OR REPLACE INTO discovery_access VALUES(?,?,?)", (grant_id, name, digest))


def _slot(alignment, kind, value, stance):
    return graph._hash(_raw([alignment, kind, value, stance]))


def _binding(item):
    if (item["status"] != "anchored" or item["decision"] != "accepted"
            or (item["source"] != item["target"] and not item.get("segmented"))
            or item["kind"] not in ("mentions", "association")
            or not item["left_key"] or not item["right_key"] or not item["study"]
            or not item["condition"].strip()
            or not any(item["condition"] in q["text"] for q in item["evidence"])):
        raise SourceError("incomplete_claim")
    definition, unit = item["left_key"]["text"], item["right_key"]["text"]
    if (definition.strip().casefold() in (item["left"].casefold(), unit.strip().casefold())
            or item["right_key"]["start"] < item["left_key"]["start"]
            or item["right_key"]["end"] > item["left_key"]["end"] or len(unit) > 128):
        raise SourceError("incomplete_claim")
    alignment = Alignment(item["left"], definition, unit, item["condition"])
    return _slot(asdict(alignment), item["kind"], item["right"], item["stance"])


def index_claim(home, link, *, review, parents):
    """Owner projects only primary graph assertions. Derived inputs are ineligible."""
    if type(parents) is not tuple or parents:
        raise SourceError("derived_input")
    if type(review) is not int or review < 1:
        raise SourceError("invalid_review")
    with access.owner(home) as db:
        return _index_claim(db, link, review)


def _index_claim(db, link, review):
    _install(db)
    if not graph._installed(db):
        raise SourceError("missing")
    item = graph._inspect(graph._Snapshot(db), link)
    if len(item["reviews"]) != review:
        raise SourceError("conflict")
    slot = _binding(item)
    source = Reference.parse(item["source"])
    db.execute("INSERT OR IGNORE INTO discovery_claims VALUES(?,?,?,?,?)",
               (source.domain, slot, link, review, source.revision))


def _rule(view, token, name):
    db = view.snapshot.db
    grant = access.authorize(db, token)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='discovery_access'").fetchone():
        raise SourceError("denied")
    row = db.execute("""SELECT r.digest,r.body FROM discovery_rules r
        JOIN discovery_access a ON r.name=a.name AND r.digest=a.digest
        WHERE r.domain=? AND r.name=? AND a.grant_id=?
          AND r.revision=(SELECT max(revision) FROM discovery_rules WHERE domain=? AND name=?)""",
                     (view.domain, name, grant["id"], view.domain, name)).fetchone()
    if not row or graph._hash(row[1]) != row[0]:
        raise SourceError("denied")
    return row[0], json.loads(row[1])


def _candidates(view, slot):
    # The scoped heads view filters documents before ordering or charging the budget.
    rows = view.snapshot.db.execute("""SELECT c.link,c.review,g.src FROM discovery_claims c
        JOIN graph_links g ON g.id=c.link AND g.domain=c.domain AND g.src=g.dst
        JOIN heads h ON h.source_id=c.domain AND h.doc_id=g.src AND h.revision=c.revision
        JOIN graph_reviews r ON r.link=c.link AND r.version=c.review
        WHERE c.domain=? AND c.slot=? AND h.payload IS NOT NULL AND r.decision='accepted'
          AND NOT EXISTS (SELECT 1 FROM graph_reviews newer
                          WHERE newer.link=c.link AND newer.version>c.review)
        ORDER BY c.link""", (view.domain, slot))
    yield from rows


def _read(view, slot, row, *, item=None):
    link, review, doc = row
    if item is None:
        item = graph._inspect(view.snapshot, link)
    if item["status"] != "anchored":
        # A current but unreadable exception must not turn into a clean match.
        raise SourceError("unresolved")
    src = Reference.parse(item["source"])
    if (item["id"] != link or src.domain != view.domain or src.doc_id != doc or _binding(item) != slot
            or len(item["reviews"]) != review):
        raise SourceError("index_mismatch")
    refs = {"definition_source": item["target"]} if item.get("segmented") else {}
    return dict(**refs, link=link, review=review, reviewer=item["reviews"][-1]["reviewer"],
                study=item["study"], source=item["source"], evidence=item["evidence"],
                definition=item["left_key"], unit=item["right_key"], condition=item["condition"],
                variable=item["left"], value=item["right"], stance=item["stance"])

def _independent(a, b):
    x, y = Reference.parse(a["source"]), Reference.parse(b["source"])
    return a["study"] != b["study"] and x.doc_id != y.doc_id and x.sha256 != y.sha256


def _pin(digest, a, b):
    fields = [digest, a["link"], a["review"], b["link"], b["review"]]
    if "mapping_ticket" in b:
        fields.append(b["mapping_ticket"])
    if "semantic" in a:
        fields.extend([a["semantic"]["ticket"], b["semantic"]["ticket"]])
    if a.get("concern_version") or b.get("concern_version"):
        fields.extend([a.get("concern_version", 0), b.get("concern_version", 0)])
    return graph._hash(_raw(fields))


def suggest(home, token, name, doc, role):
    """Find an unreviewed two-span proposal inside one authorized document."""
    identity(name)
    with graph_view._view(home, token) as view:
        digest, rule = _rule(view, token, name)
        return segments.suggest(view, digest, rule, doc, role)


def check(home, token, name, *, per_slot=4, pinned=None, require_meaning=False):
    """List missing roles in scope. A pinned group never silently switches to a fallback."""
    identity(name)
    if type(require_meaning) is not bool:
        raise SourceError("invalid_rule")
    if type(per_slot) is not int or not 1 <= per_slot <= 16:
        raise SourceError("invalid_budget")
    with graph_view._view(home, token) as view:
        digest, rule = _rule(view, token, name)
        return _evaluate(view, digest, rule, per_slot, pinned, owner=False,
                         strict=require_meaning or bool(rule.get("meaning")))


def _evaluate(view, digest, rule, per_slot, pinned, *, owner=True, strict=True):
    profile = rule.get("meaning")
    cards = []
    slots = [("premise", "mentions", rule["premise"], "neutral"),
             ("observation", "association", rule["observation"], "observed"),
             ("counter", "association", rule["observation"], "not_observed")]
    slots.extend(("exception", "association", value, "observed") for value in rule["exceptions"])
    slots.extend(("opposite", "association", value, "observed") for value in rule.get("opposites", ()))
    groups = {"premise": [], "observation": [], "counter": [], "exception": [], "opposite": []}
    truncated, spent = [], 0
    mapping = mappings.review(view, digest, owner) if rule.get("mapping") else None
    # Veto evidence under either wording must remain visible. Each lookup is indexed and bounded.
    lookups = []
    for role, kind, value, stance in slots:
        meaning, alignment = mappings.inputs(rule, role)
        lookups.append((role, value, meaning, _slot(alignment, kind, value, stance)))
        if mapping and role not in ("premise", "observation"):
            _, other = mappings.inputs(rule, "observation")
            lookups.append((role, value, meaning, _slot(other, kind, value, stance)))
    for role, value, meaning, slot in lookups:
        for index, row in enumerate(_candidates(view, slot)):
            if index == per_slot:
                truncated.append([role, value])
                break
            spent += 1
            item = _read(view, slot, row)
            # Uncertainty about a counterexample must never clear a veto.
            if role not in ("premise", "observation"):
                groups[role].append(item)
                continue
            if owner:
                papers.citation(view, row[2], item)
            concern = disputes.concern(view.snapshot, digest, item, owner)
            if not strict and ("definition_source" in item or concern["state"] == "open"):
                continue
            if strict:
                if not profile:
                    continue
                entry = semantics.card(view.snapshot, digest, meaning, role, item, owner, rule.get("bridge"))
                entry["concern"] = concern
                cards.append(entry)
                if entry["decision"] != "accepted" or concern["state"] == "open":
                    continue
                fields = ("ticket", "anchors", "reviewer", "definition_anchors")
                item = dict(item, semantic={k: entry[k] for k in fields if k in entry})
            if concern["version"]:
                item = dict(item, concern_version=concern["version"])
            if mapping and role == "observation":
                item["mapping_ticket"] = mapping["ticket"]
            groups[role].append(item)

    gaps = [role for role in ("premise", "observation") if not groups[role]]
    pair = None
    for first in groups["premise"]:
        for second in groups["observation"]:
            if not _independent(first, second):
                continue
            key = _pin(digest, first, second)
            if pinned is None or pinned == key:
                pair = dict(pin=key, premise=first, observation=second)
                break
        if pair:
            break
    if not gaps and not pair and pinned is None:
        gaps.append("independence")
    if truncated:
        status = "exhausted"
    elif groups["exception"]:
        status = "blocked"
    elif mapping and mapping["decision"] != "accepted":
        status = "needs_review"
    elif pinned is not None and not pair:
        status = "needs_review"
    elif strict and (not profile or any(c["role"] in gaps for c in cards)):
        status = "needs_review"
    elif gaps:
        status = "missing"
    elif groups["counter"] or groups["opposite"]:
        status = "contested"
    else:
        status = "matched"
    # A gap query can show the material already in hand. Never substitute a
    # different source when the caller is rechecking a pinned result.
    available = {}
    if status == "missing":
        available = {role: groups[role][0] for role in ("premise", "observation") if groups[role]}
    result = dict(schema="discovery/1", available=available, rule=rule,
                  digest=digest, status=status, inspected=spent,
                  truncated=truncated, gaps=[] if truncated else gaps,
                  pair=pair if status in ("matched", "contested") else None,
                  counters=groups["counter"], exceptions=groups["exception"])
    if mapping:
        result["mapping_review"] = mapping
        if owner:
            result["mapping_domain"] = view.domain
    if strict:
        result.update(schema="discovery/2", cards=cards, requires_meaning=not profile,
                      opposites=groups["opposite"],
                      contrasts=disputes.contrasts(cards, groups["counter"], groups["opposite"]))
    return result
