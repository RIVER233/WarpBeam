"""Opt-in graph/1. Only trusted local owners call the write and audit APIs."""
import hashlib
import json
import re
from dataclasses import dataclass

from . import retrieval
from .contracts import Event, SourceError, identity
from .contracts.evidence import Reference
from .ingestion import REFERENCES
from .store import SourceStore


@dataclass(frozen=True)
class Span:
    text: str
    start: int | None = None


@dataclass(frozen=True)
class Link:
    left: str
    right: str
    kind: str
    source: str
    target: str
    quotes: tuple[Span, ...]
    proposer: str
    condition: str = ""
    stance: str = "neutral"
    study: str | None = None
    left_key: Span | None = None
    right_key: Span | None = None
    bibliography: bool = False
    segmented: bool = False
    relation: str = ""
    target_quote: Span | None = None
    finding: dict | None = None


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS graph_links(
        id TEXT PRIMARY KEY, domain TEXT, src TEXT, dst TEXT,
        source TEXT, target TEXT, node TEXT, record TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS graph_node ON graph_links(domain,node,id)")
    for column in ("source", "target"):
        db.execute(f"CREATE INDEX IF NOT EXISTS graph_{column} ON graph_links({column})")
    db.execute("""CREATE TABLE IF NOT EXISTS graph_reviews(
        link TEXT, version INTEGER, reviewer TEXT, decision TEXT,
        PRIMARY KEY(link, version))""")


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _locate(body, span):
    if (not isinstance(span, Span) or not isinstance(span.text, str)
            or len(span.text) > 4096 or (span.start is not None and type(span.start) is not int)):
        raise SourceError("invalid_span")
    text = span.text
    position = {"sha256": _hash(text), "start": span.start}
    if not text.strip():
        return dict(position, gap="blank")
    start = span.start
    if start is None:
        start = body.find(text)
        if start >= 0 and body.find(text, start + 1) >= 0:
            return dict(position, gap="ambiguous")
    if start < 0 or not body.startswith(text, start):
        return dict(position, gap="missing")
    return dict(position, start=start, end=start + len(text))


def _read(body, position):
    if not position or "gap" in position:
        return None
    start, end = position["start"], position["end"]
    if 0 <= start < end <= len(body):
        text = body[start:end]
        if text.strip() and _hash(text) == position["sha256"]:
            return dict(position, text=text)
    return None


# A narrow veto for conflicting positive annotations, never a semantic classifier.
_NEGATIVE = re.compile(r"未观察到|未发现|无相关|不相关|\b(?:no|not|never|without)\b", re.I)


class _Snapshot:
    """Cache only inside one transaction, after any document restrictions."""

    def __init__(self, db):
        self.db = db
        self.passages = {}
        self.tails = {}
        self.checked = {}
        self.positions = {}
        self.pages = {}
        self.ordinals = {}
        self.indexed = None

    def passage(self, value, hint=None):
        if value not in self.passages:
            ref = Reference.parse(value)
            key = ref.domain, ref.doc_id, ref.revision, ref.sha256
            if key not in self.checked:
                row = self.db.execute("""SELECT event,payload FROM heads
                    WHERE source_id=? AND doc_id=? AND revision=?""", key[:3]).fetchone()
                event = Event.parse(json.loads(row[0])) if row else None
                self.checked[key] = bool(event and event.operation == "upsert" and row[1] is not None
                                         and (event.source_id, event.doc_id, event.revision, event.sha256) == key
                                         and hashlib.sha256(row[1]).hexdigest() == ref.sha256)
            if self.indexed is None:
                self.indexed = retrieval.initialized(self.db)
            # No domain-wide snapshot digest needed inside an existing read transaction.
            chunk = retrieval._chunk(self.db, ref, hint) if self.checked[key] and self.indexed else None
            self.passages[value] = chunk[1] if chunk else None
            if chunk:
                self.positions[value] = chunk[0]
                self.pages[value] = chunk[2]
                self.ordinals[value] = chunk[3]
        return self.passages[value]

    def bibliography(self, value):
        if value not in self.tails:
            ref = Reference.parse(value)
            row = self.db.execute("""SELECT event,payload FROM heads
                WHERE source_id=? AND doc_id=? AND revision=?""",
                (ref.domain, ref.doc_id, ref.revision)).fetchone()
            if (not row or Event.parse(json.loads(row[0])).media_type not in ("text/plain", "text/markdown")
                    or row[1] is None or hashlib.sha256(row[1]).hexdigest() != ref.sha256):
                return None
            raw = row[1].decode("utf-8-sig").replace("\r\n", "\n")
            heading = REFERENCES.search(raw)
            self.tails[value] = raw[heading.end():] if heading else ""
        return self.tails[value]


def _record(snapshot, link):
    src, dst = Reference.parse(link.source), Reference.parse(link.target)
    if src.domain != dst.domain:
        raise SourceError("denied")
    for name in (link.left, link.right, link.proposer):
        identity(name)
    if link.study is not None:
        identity(link.study)
    if (link.kind not in ("estimates", "association", "mentions", "cites")
            or link.stance not in ("neutral", "observed", "not_observed")
            or (link.kind == "association") != (link.stance != "neutral")
            or type(link.bibliography) is not bool
            or (link.bibliography and link.kind != "cites")
            or not isinstance(link.condition, str) or len(link.condition) > 256
            or not isinstance(link.quotes, tuple) or len(link.quotes) > 32):
        raise SourceError("invalid_link")
    if type(link.segmented) is not bool:
        raise SourceError("invalid_link")
    if link.segmented:
        if (link.kind not in ("mentions", "association") or len(link.quotes) != 1
                or not link.left_key or not link.right_key or not link.study
                or (src.doc_id, src.revision, src.sha256) != (dst.doc_id, dst.revision, dst.sha256)):
            raise SourceError("invalid_segments")
    first, last = snapshot.passage(link.source), snapshot.passage(link.target)
    if first is None or last is None:
        raise SourceError("unresolved")
    area = snapshot.bibliography(link.source) if link.bibliography else first
    if area is None:
        raise SourceError("unsupported_bibliography")
    record = dict(schema="graph/1", left=link.left, right=link.right, kind=link.kind,
                  source=link.source, target=link.target, proposer=link.proposer,
                  condition=link.condition, stance=link.stance, study=link.study,
                  region="bibliography" if link.bibliography else "passage",
                  quotes=[_locate(area, q) for q in link.quotes],
                  left_key=_locate(last if link.segmented else first, link.left_key) if link.left_key is not None else None,
                  right_key=_locate(last, link.right_key) if link.right_key is not None else None)
    # Optional additions keep pre-existing graph/1 record hashes stable.
    # An excerpt from the second document is evidence, not a concept key.
    if link.relation:
        if not isinstance(link.relation, str) or len(link.relation) > 40:
            raise SourceError("invalid_link")
        record["relation"] = link.relation
    if link.finding is not None:
        record["finding"] = link.finding
        if "asset" in link.finding:
            from . import assets
            asset = link.finding["asset"]
            grant = dict(role="reader", domain=src.domain, documents=None)
            if assets.check_hosted(snapshot, grant, asset)["issues"]:
                raise SourceError("stale")
    if link.target_quote is not None:
        record["target_quote"] = _locate(last, link.target_quote)
    if link.segmented:
        record["segmented"] = True
    return src, dst, json.dumps(record, sort_keys=True, separators=(",", ":"))


def propose(home, link):
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        return _propose(db, link)


def _propose(db, link):
    snapshot = _Snapshot(db)
    src, dst, raw = _record(snapshot, link)
    key = _hash(raw)
    _install(db)
    asset = (link.finding or {}).get("asset")
    # Two-endpoint readers must skip edges that require additional permissions.
    source_doc = None if asset else src.doc_id
    db.execute("INSERT OR IGNORE INTO graph_links VALUES(?,?,?,?,?,?,?,?)",
               (key, src.domain, source_doc, dst.doc_id, link.source, link.target, link.left, raw))
    if asset:
        db.execute("""CREATE TABLE IF NOT EXISTS graph_inputs(
            link TEXT, ref TEXT, doc TEXT, PRIMARY KEY(link,ref)) WITHOUT ROWID""")
        db.execute("CREATE INDEX IF NOT EXISTS input_ref ON graph_inputs(ref,link)")
        from . import ranges
        inputs = {link.source: src.doc_id}
        for item in asset["items"]:
            pin = ranges.source_pin(item)
            locator = _input_key(item["anchor"]) if "anchor" in item else item["ref"]
            inputs[locator] = pin.doc_id
        db.executemany("INSERT OR IGNORE INTO graph_inputs VALUES(?,?,?)",
                       ((key, locator, doc) for locator, doc in inputs.items()))
    if link.segmented:
        db.execute("""CREATE TABLE IF NOT EXISTS graph_positions(
            link TEXT PRIMARY KEY, first_row INTEGER, last_row INTEGER) WITHOUT ROWID""")
        db.execute("""INSERT INTO graph_positions VALUES(?,?,?) ON CONFLICT(link) DO UPDATE SET
                    first_row=excluded.first_row,last_row=excluded.last_row
                    WHERE first_row<>excluded.first_row OR last_row<>excluded.last_row""",
                   (key, snapshot.positions[link.source], snapshot.positions[link.target]))
    return key


def _inspect(snapshot, key):
    db = snapshot.db
    row = db.execute("SELECT record FROM graph_links WHERE id=?", (key,)).fetchone()
    if not row or _hash(row[0]) != key:
        raise SourceError("missing")
    record = json.loads(row[0])
    history = [dict(version=v, reviewer=r, decision=d) for v, r, d in db.execute(
        "SELECT version,reviewer,decision FROM graph_reviews WHERE link=? ORDER BY version", (key,))]
    summary = dict(id=key, schema="graph/1", source=record["source"], target=record["target"],
                   reviews=history, decision=history[-1]["decision"] if history else "pending")
    hints = None
    if record.get("segmented"):
        hints = db.execute("SELECT first_row,last_row FROM graph_positions WHERE link=?", (key,)).fetchone()
    first = snapshot.passage(record["source"], hints[0] if hints else None)
    last = snapshot.passage(record["target"], hints[1] if hints else None)
    area = snapshot.bibliography(record["source"]) if record["region"] == "bibliography" else first
    if first is None or last is None or area is None:
        return dict(summary, status="stale")
    asset = record.get("finding", {}).get("asset")
    if asset:
        from . import assets
        grant = dict(role="reader", domain=Reference.parse(record["source"]).domain, documents=None)
        receipt = assets.check_hosted(snapshot, grant, asset)
        if receipt["issues"]:
            return dict(summary, status="stale", asset_audit=receipt)
    positions = record.pop("quotes")
    quotes = [q for pos in positions if (q := _read(area, pos))]
    record.update(summary)
    segmented = record.get("segmented", False)
    record.update(evidence=quotes, left_key=_read(last if segmented else first, record["left_key"]),
                  right_key=_read(last, record["right_key"]))
    record["status"] = "anchored" if quotes else "unresolved"
    if "target_quote" in record:
        record["target_evidence"] = _read(last, record.pop("target_quote"))
        if not record["target_evidence"]:
            record["status"] = "unresolved"
    if segmented and (not record["left_key"] or not record["right_key"]):
        record["status"] = "unresolved"
    if not quotes:
        record["gaps"] = [p.get("gap", "invalid") for p in positions] or ["missing"]
    return record


def review(home, key, reviewer, decision, *, expected=0):
    identity(reviewer)
    if decision not in ("accepted", "rejected") or type(expected) is not int:
        raise SourceError("invalid_review")
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        return _review(db, key, reviewer, decision, expected)


def _review(db, key, reviewer, decision, expected):
    _install(db)
    entry = _inspect(_Snapshot(db), key)
    if len(entry["reviews"]) != expected:
        raise SourceError("conflict")
    if decision == "accepted" and entry["status"] != "anchored":
        raise SourceError("unresolved")
    if (decision == "accepted" and entry["stance"] == "observed"
            and any(_NEGATIVE.search(q["text"]) for q in entry["evidence"])):
        raise SourceError("stance_conflict")
    db.execute("INSERT INTO graph_reviews VALUES(?,?,?,?)",
               (key, expected + 1, reviewer, decision))
    return expected + 1


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_links'").fetchone()


def inspect(home, key):
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        if not _installed(db):
            raise SourceError("missing")
        return _inspect(_Snapshot(db), key)


def _has_inputs(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_inputs'").fetchone()


def _input_key(ref):
    """Internal exact reverse key. Never synthesize a passage ID for a text range."""
    if isinstance(ref, dict):
        from . import ranges
        pin = ranges.source_pin({"anchor": ref})
        digest = _hash(json.dumps(ref, sort_keys=True, separators=(",", ":")))
        return f"anchor/1:{pin.domain}:{pin.doc_id}:{pin.revision}:{digest}"
    Reference.parse(ref)
    return ref


def _related(db, ref):
    if _has_inputs(db):
        return "(g.source=? OR g.target=? OR g.id IN (SELECT link FROM graph_inputs WHERE ref=?))", (ref, ref, ref)
    return "(g.source=? OR g.target=?)", (ref, ref)


def reverse(home, ref):
    ref = _input_key(ref)
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        if not _installed(db):
            return []
        snapshot = _Snapshot(db)
        match, args = _related(db, ref)
        return [_inspect(snapshot, key) for key, in db.execute(
            "SELECT id FROM graph_links g WHERE " + match + " ORDER BY id", args)]
