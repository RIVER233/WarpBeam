"""Literal evidence checks and owner decisions. No classifier or inferred synonymy."""
from dataclasses import dataclass
import re
import time

from . import graph
from .contracts import SourceError, identity


@dataclass(frozen=True)
class Alignment:
    variable: str
    definition: str
    unit: str
    condition: str


@dataclass(frozen=True)
class Measurement:
    alignment: Alignment
    value: str
    subject: str
    quantity: str
    operation: str
    cue: str
    unit_phrase: str


@dataclass(frozen=True)
class Meaning:
    subject: str
    quantity: str
    operation: str
    premise: str
    observation: str
    measurement: Measurement | None = None
    unit_phrase: str | None = None


def validate(profile, alignment):
    if type(profile) is not Meaning:
        raise SourceError("invalid_meaning")
    test = profile.measurement
    if test is not None:
        if type(test) is not Measurement or type(test.alignment) is not Alignment:
            raise SourceError("invalid_meaning")
        a = test.alignment
        identity(a.variable)
        identity(test.value)
        if (a.condition != alignment.condition or not isinstance(a.definition, str)
                or not 1 <= len(a.definition) <= 4096 or not isinstance(a.unit, str)
                or not 1 <= len(a.unit) <= 128 or a.unit not in a.definition
                or not isinstance(test.unit_phrase, str)):
            raise SourceError("invalid_meaning")
    checks = [(profile, alignment, (profile.premise, profile.observation))]
    if test:
        checks.append((test, test.alignment, (test.cue,)))
    for obj, a, cues in checks:
        unit = obj.unit_phrase if obj.unit_phrase is not None else a.unit
        if (not isinstance(unit, str) or len(unit) > 256 or not _literal(unit, a.unit)
                or (a.unit.isnumeric() and unit == a.unit)):
            raise SourceError("invalid_meaning")
        terms = (obj.subject, obj.quantity, obj.operation, unit, a.condition, *cues)
        if (any(not isinstance(t, str) or not 1 <= len(t) <= 256 or t != t.strip()
                or not t.isprintable() or not any(c.isalnum() for c in t) for t in terms)
                or len(set(terms)) != len(terms)):
            raise SourceError("invalid_meaning")


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS meaning_reviews(
        digest TEXT, link TEXT, review INTEGER, version INTEGER,
        reviewer TEXT, decision TEXT, note TEXT, at INTEGER,
        PRIMARY KEY(digest,link,review,version)) WITHOUT ROWID""")


# Keep case, ratios, signed numbers and decimal units distinct. CJK has no word spaces.
def _literal(text, term):
    edge = r"A-Za-z0-9_/"
    left = rf"(?<![{edge}])" if term[0].isascii() and term[0].isalnum() else ""
    right = rf"(?![{edge}])" if term[-1].isascii() and term[-1].isalnum() else ""
    if term[0].isdigit():
        left += r"(?<![.+\-−])"
    if term[-1].isdigit():
        right += r"(?!\.\d)"
    return list(re.finditer(left + re.escape(term) + right, text))


def validate_bridge(phrase, profile, alignment):
    if (not profile or not isinstance(phrase, str) or not 1 <= len(phrase) <= 256
            or phrase.strip() != phrase or not phrase.isprintable()
            or len(_literal(phrase, profile.subject)) != 1
            or len(_literal(phrase, profile.quantity)) != 1
            or len(_literal(alignment.definition, phrase)) != 1):
        raise SourceError("invalid_bridge")


def _witness(body, evidence, terms, *, isolated=False):
    best = list(terms)
    for quote in evidence:
        # Do not let a selected substring crop away a qualification or negation.
        before, after = body[:quote["start"]].rstrip(" \t"), body[quote["end"]:].lstrip(" \t")
        stops = "。！？!?\r\n."
        if ((before and before[-1] not in stops)
                or (after and after[0] not in stops and quote["text"].rstrip()[-1] not in stops)):
            continue
        sentences = [m for m in re.finditer(r"(?:[^。！？!?\r\n.]|\.(?=\d))+", quote["text"])
                     if m.group().strip()]
        if isolated and len(sentences) != 1:
            continue
        for match in sentences:
            sentence = match.group()
            positions = {}
            gaps = []
            for name, term in terms.items():
                hits = _literal(sentence, term)
                if len(hits) != 1:
                    gaps.append(name)
                    continue
                start, end = hits[0].span()
                if any(start < b and a < end for a, b in positions.values()):
                    gaps.append(name)
                    continue
                positions[name] = (start, end)
            if not gaps:
                offset = quote["start"] + match.start()
                return dict(gaps=[], anchors={k: [offset+a, offset+b] for k, (a, b) in positions.items()})
            if len(gaps) < len(best):
                best = gaps
    return dict(gaps=best, anchors={})


def screen(snapshot, item, profile, role, bridge=None):
    """Keep the two reference coordinate systems separate, even within one passage."""
    body = snapshot.passage(item["source"])
    terms = dict(subject=profile["subject"], quantity=profile["quantity"],
                 operation=profile["operation"], unit=profile.get("unit_phrase") or item["unit"]["text"],
                 condition=item["condition"], cue=profile[role])
    if "definition_source" not in item:
        return _witness(body, item["evidence"], terms)

    definition = item["definition"]
    result, = item["evidence"]
    target = snapshot.passage(item["definition_source"])
    if (not bridge or len(_literal(result["text"], bridge)) != 1
            or len(_literal(definition["text"], bridge)) != 1):
        return dict(gaps=["bridge"], anchors={}, definition_anchors={})
    if (item["source"] == item["definition_source"] and
            max(definition["start"], result["start"]) < min(definition["end"], result["end"])):
        return dict(gaps=["overlap"], anchors={}, definition_anchors={})
    meaning = _witness(target, [definition], {k: terms[k] for k in
                       ("subject", "quantity", "operation", "unit")}, isolated=True)
    claim = _witness(body, [result], {k: v for k, v in terms.items() if k != "operation"}, isolated=True)
    gaps = list(dict.fromkeys(meaning["gaps"] + claim["gaps"]))
    # A second occurrence of the unit string inside e.g. a model ID is not the unit anchor.
    if not meaning["gaps"]:
        start, end = meaning["anchors"]["unit"]
        if not start <= item["unit"]["start"] < item["unit"]["end"] <= end:
            gaps.append("unit")
    return dict(gaps=gaps, anchors=claim["anchors"], definition_anchors=meaning["anchors"])


def card(snapshot, digest, profile, role, item, owner, bridge=None):
    db = snapshot.db
    proof = screen(snapshot, item, profile, role, bridge)
    if proof["gaps"]:
        return dict(role=role, item=item, decision="insufficient", **proof)
    row = db.execute("""SELECT version,reviewer,decision,note FROM meaning_reviews
        WHERE digest=? AND link=? AND review=? ORDER BY version DESC LIMIT 1""",
                     (digest, item["link"], item["review"])).fetchone()
    version, reviewer, decision, note = row or (0, None, "pending", None)
    ticket = graph._hash(f"meaning/1:{digest}:{item['link']}:{item['review']}:{version}")
    return dict(role=role, item=item, ticket=ticket, version=version, reviewer=reviewer,
                decision=decision, **proof, **({"note": note} if owner else {}))


def record(db, result, ticket, reviewer, decision, note):
    """Caller recomputes the visible cards inside the same owner transaction."""
    identity(reviewer)
    if (decision not in ("accepted", "rejected") or not isinstance(note, str)
            or not note.strip() or len(note) > 512):
        raise SourceError("invalid_review")
    for entry in result["cards"]:
        if not ticket or entry.get("ticket") != ticket:
            continue
        item = entry["item"]
        if reviewer.casefold() == item["reviewer"].casefold():
            raise SourceError("second_reader_required")
        if decision == entry["decision"]:
            raise SourceError("conflict")
        db.execute("INSERT INTO meaning_reviews VALUES(?,?,?,?,?,?,?,?)",
                   (result["digest"], item["link"], item["review"], entry["version"]+1,
                    reviewer, decision, note, int(time.time())))
        return
    raise SourceError("stale")
