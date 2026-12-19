"""Evidence tensions are review tasks. Never resolve them by counting papers."""
from dataclasses import dataclass
from decimal import Decimal
import re
import time

from . import graph, graph_view, semantics
from .contracts import SourceError, identity
from .contracts.evidence import Reference


def relation(a, b):
    x, y = Reference.parse(a["source"]), Reference.parse(b["source"])
    if x.sha256 == y.sha256 or x.doc_id == y.doc_id:
        return "same_source"
    if a["study"] == b["study"]:
        return "same_study"
    return "distinct_studies"


def contrasts(cards, counters, opposites):
    """References only. The scoped, budgeted evidence is already in the current result."""
    pairs = []
    for card in cards:
        if card["role"] != "observation" or card["decision"] != "accepted":
            continue
        item = card["item"]
        for kind, others in (("not_observed", counters), ("opposite", opposites)):
            for other in others:
                pairs.append(dict(kind=kind, relation=relation(item, other),
                                  claim=item["link"], challenge=other["link"]))
    return pairs


def concern(snapshot, digest, item, owner):
    """A concern follows the immutable graph assertion across rules and graph re-review."""
    db = snapshot.db
    if not hasattr(snapshot, "has_concerns"):
        snapshot.has_concerns = bool(db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='claim_concerns'").fetchone())
    row = None
    if snapshot.has_concerns:
        row = db.execute("""SELECT version,state,reviewer,note,at FROM claim_concerns
            WHERE link=? ORDER BY version DESC LIMIT 1""", (item["link"],)).fetchone()
    version, state, reviewer, note, at = row or (0, "unflagged", None, None, None)
    result = dict(version=version, state=state)
    if owner:
        ticket = graph._hash(f"concern/1:{digest}:{item['link']}:{item['review']}:{version}")
        result.update(ticket=ticket, reviewer=reviewer, note=note, at=at)
        if state == "cleared":
            previous = db.execute("""SELECT reviewer,note FROM claim_concerns
                WHERE link=? AND version=?""", (item["link"], version-1)).fetchone()
            if previous:
                result["original"] = dict(reviewer=previous[0], note=previous[1])
    return result


def record(db, fresh, ticket, reviewer, decision, note):
    identity(reviewer)
    if decision not in ("open", "cleared") or not isinstance(note, str) or not note.strip() or len(note) > 512:
        raise SourceError("invalid_review")
    for card in fresh["cards"]:
        info = card["concern"]
        if info["ticket"] != ticket:
            continue
        if (info["state"] == "open") != (decision == "cleared"):
            raise SourceError("conflict")
        if decision == "cleared" and reviewer.casefold() == info["reviewer"].casefold():
            raise SourceError("second_reader_required")
        db.execute("""CREATE TABLE IF NOT EXISTS claim_concerns(
            link TEXT, version INTEGER, state TEXT, reviewer TEXT, note TEXT, at INTEGER,
            PRIMARY KEY(link,version)) WITHOUT ROWID""")
        db.execute("INSERT INTO claim_concerns VALUES(?,?,?,?,?,?)",
                   (card["item"]["link"], info["version"]+1, decision, reviewer, note, int(time.time())))
        return
    raise SourceError("stale")


def outcomes(tests):
    """Only current independent measurements of this exact plan count."""
    live = {test["data"]["result"] for test in tests if test["live"]}
    if {"support", "refute"} <= live:
        return "mixed"
    if "refute" in live:
        return "refute"
    if "support" in live:
        return "support"
    return "inconclusive" if live else "none"


@dataclass(frozen=True)
class Reading:
    """A reported numeral, with analyst-supplied series, method and edition labels."""
    source: str
    value: graph.Span
    metric: str
    unit: str
    condition: str
    study: str
    basis: str
    edition: str


def _read(view, reading):
    if type(reading) is not Reading or type(reading.value) is not graph.Span:
        raise SourceError("invalid_reading")
    for field in (reading.study, reading.basis, reading.edition):
        identity(field)
    ref = Reference.parse(reading.source)
    if ref.domain != view.domain:
        raise SourceError("unresolved")
    body = view.snapshot.passage(reading.source)
    if not body:
        raise SourceError("unresolved")
    value = graph._read(body, graph._locate(body, reading.value))
    if (not value or not re.fullmatch(r"[+-]?[0-9]{1,24}(?:\.[0-9]{1,16})?", value["text"])
            or re.search(r"[\w.,+\-−]$", body[:value["start"]])
            or re.match(r"(?:\w|[.,][0-9])", body[value["end"]:])):
        raise SourceError("invalid_reading")
    for term in (reading.metric, reading.unit, reading.condition):
        if (not isinstance(term, str) or not 1 <= len(term) <= 256
                or term != term.strip() or not semantics._literal(body, term)):
            raise SourceError("invalid_reading")
    return dict(source=reading.source, study=reading.study, basis=reading.basis, edition=reading.edition,
                metric=reading.metric, unit=reading.unit, condition=reading.condition, value=value, excerpt=body)


def _revision_phrase(a, b):
    """Recognize only a direct report of a revision, never an inference from two numbers."""
    if a["source"] != b["source"]:
        return False
    first, last = sorted((a["value"], b["value"]), key=lambda v: v["start"])
    metric, condition, unit = (re.escape(a[k]) for k in ("metric", "condition", "unit"))
    pattern = (rf"(?:^|[.!?]\s+|\n)(?:{condition} {metric}|{metric} in {condition}) "
               rf"was revised(?P<direction> up| down)? from (?P<currency>\$?)"
               rf"(?P<old>{re.escape(first['text'])}) {unit} to (?P=currency)"
               rf"(?P<new>{re.escape(last['text'])}) {unit}(?=[.,;]|\s*$)")
    for match in re.finditer(pattern, a["excerpt"]):
        if (match.span("old") != (first["start"], first["end"])
                or match.span("new") != (last["start"], last["end"])):
            continue
        delta = Decimal(last["text"]) - Decimal(first["text"])
        return match["direction"] in (None, " up" if delta > 0 else " down")
    return False


def compare(home, token, left, right):
    """Flag possible differences for a reader. No inference, ranking or durable decisions."""
    with graph_view._view(home, token) as view:
        a, b = _read(view, left), _read(view, right)
        provenance = relation(a, b)
        differences = [k for k in ("metric", "unit", "condition", "basis") if a[k] != b[k]]
        if differences:
            kind = "different_scope"
        elif Decimal(a["value"]["text"]) == Decimal(b["value"]["text"]):
            kind = "same_numeral"
        elif provenance == "same_source":
            kind = "possible_revision" if _revision_phrase(a, b) else "internal_mismatch"
        elif provenance == "same_study" and a["edition"] != b["edition"]:
            kind = "possible_revision"
        else:
            kind = "possible_conflict"
        multiple = any(len(re.findall(r"[0-9]+(?:[.][0-9]+)?", r["excerpt"])) > 1 for r in (a, b))
        return dict(schema="comparison/1", kind=kind, differences=differences, relation=provenance,
                    multiple_numbers=multiple,
                    left=a, right=b)
