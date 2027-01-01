"""Scoped, code-point based reading and citations over approved text/1 blocks."""
from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from . import access, retrieval, text_projection
from .contracts import Event, SourceError, identity
from .contracts.evidence import Reference

READ = "read_continuous"
LOCATE = "locate_evidence"
RESOLVE = "resolve_anchor"
NAMES = (READ, LOCATE, RESOLVE)
_HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_POS = {"type": "integer", "minimum": 0}
_REF = {"type": "string", "maxLength": 420}
_PINS = dict(representation_id=_HASH, snapshot_id=_HASH)
_ANCHOR = dict(schema={"const": "anchor/1"}, domain={"type": "string"}, doc_id={"type": "string"},
               revision={"type": "integer", "minimum": 1}, source_sha256=_HASH,
               representation_id=_HASH, start=_POS, end=_POS, quote_sha256=_HASH)


def _schema(name, description, fields, required):
    return dict(name=name, description=description, annotations={"readOnlyHint": True},
                inputSchema=dict(type="object", properties=fields, required=required,
                                 additionalProperties=False))


ANCHOR_SCHEMA = dict(type="object", properties=_ANCHOR, required=list(_ANCHOR), additionalProperties=False)
SCHEMAS = (
    _schema(READ, "Read normalized text. Start at the hit or specify start=0. Continue with "
            "next_start and both pins. Offsets are Unicode code points. Check gaps.",
            dict(ref=_REF, start=_POS, next_start=_POS, limit={"type":"integer","minimum":1,"maximum":8000},
                 **_PINS), ["ref"]),
    _schema(LOCATE, "Map a passage start/end and UTF-8 sha256, or find an exact quote with optional "
            "start. For document coordinates specify scope=document and representation_id.",
            dict(ref=_REF, scope={"enum":["passage","document"]}, start=_POS, end=_POS,
                 quote={"type":"string","minLength":1,"maxLength":4096}, sha256=_HASH, **_PINS), ["ref"]),
    _schema(RESOLVE, "Verify a text anchor against the current authorized representation.",
            dict(anchor=ANCHOR_SCHEMA), ["anchor"]),
)


def _require(ok, code="invalid_arguments"):
    if not ok:
        raise SourceError(code)


def _hash(text):
    return sha256(text.encode()).hexdigest()


def _validate(args, operation):
    schema = SCHEMAS[NAMES.index(operation)]["inputSchema"]
    _require(isinstance(args, dict) and set(schema["required"]) <= args.keys() <= schema["properties"].keys())
    values = args.get("anchor", args)
    if operation == RESOLVE:
        _require(isinstance(values, dict) and values.keys() == _ANCHOR.keys()
                 and values["schema"] == "anchor/1" and type(values["revision"]) is int
                 and 0 < values["revision"] < 2**63)
        identity(values["domain"])
        identity(values["doc_id"])
    for field in ("sha256", "source_sha256", "quote_sha256", *_PINS):
        if field in values:
            _require(isinstance(values[field], str) and re.fullmatch("[0-9a-f]{64}", values[field]))
    for field in ("start", "end", "next_start", "limit"):
        if field in values:
            _require(type(values[field]) is int and values[field] >= 0)
    if operation == READ:
        _require(1 <= args.get("limit", 2000) <= 8000)
        if "next_start" in args:
            _require("start" not in args and _PINS.keys() <= args.keys())
    if operation == LOCATE:
        _require(args.get("scope", "passage") in ("passage", "document"))
        if args.get("scope") == "document":
            _require("representation_id" in args)
        if "quote" in args:
            q = args["quote"]
            _require(isinstance(q, str) and 1 <= len(q) <= 4096 and q.strip()
                     and not re.search(r"[\ud800-\udfff]", q) and "end" not in args)
        else:
            _require({"start", "end", "sha256"} <= args.keys())


class Document:
    """One verified representation per pooled connection. No database handle retained."""
    def __init__(self, db, event):
        self.key = event.source_id, event.doc_id, event.revision
        self.source = event.sha256
        loaded = text_projection.load_text(db, self.key, self.source)
        _require(loaded is not None, "unmapped")
        self.rid, self.parts = loaded
        self.body = "".join(row[3] for row in self.parts.blocks)
        self.starts = [row[0] for row in self.parts.blocks]
        self.incomplete = bool(self.parts.recipe.get("missing_pages")) or any(
            not text and kind != "blank" for _, _, kind, text in self.parts.blocks)
        self.hint = None
        self.mapped = False

    def windows(self, db):
        if not self.mapped:
            row = db.execute("""SELECT i.digest,r.mapping_digest FROM indexed i
                JOIN representations r USING(domain,doc_id,revision)
                WHERE i.domain=? AND i.doc_id=? AND i.revision=?""", self.key).fetchone()
            _require(row, "unmapped")
            text_projection.load_windows(db, self.key, self.parts, self.rid, *row)
            self.mapped = True
        return self.parts

    def hit(self, db, ref):
        row = retrieval._chunk(db, ref, self.hint)
        _require(row is not None, "unresolved")
        self.hint = row[0]
        return row[3], row[1]

    def page(self, args, snapshot, ordinal):
        start = args.get("next_start", args.get("start"))
        if start is None:
            _require(0 <= ordinal < len(self.parts.windows), "unmapped")
            start = self.parts.windows[ordinal][0][1]
        _require(start <= len(self.body))
        end = min(len(self.body), start + args.get("limit", 2000))
        spans, gaps = [], []
        i = max(0, bisect_right(self.starts, start)-1)
        # Empty blocks immediately before the first returned character are gaps too.
        while i and self.starts[i-1] == start:
            i -= 1
        while i < len(self.starts):
            pos, pg, kind, text = self.parts.blocks[i]
            if pos >= end and end < len(self.body):
                break
            if len(spans) + len(gaps) >= 48 and pos > start:
                end = pos
                break
            stop = min(pos+len(text), end)
            if text and stop > start:
                spans.append(dict(block=i, page=pg, kind=kind, start=max(start,pos), end=stop))
            if not text or kind == "separator":
                gaps.append(dict(page=pg, kind=kind, start=max(pos, start), end=stop))
            i += 1
        return dict(schema="continuous/1", status="ok", representation_id=self.rid,
                    snapshot_id=snapshot, start=start, end=end, length=len(self.body),
                    text=self.body[start:end], blocks=spans, gaps=gaps, incomplete=self.incomplete,
                    next_start=end if end < len(self.body) else None)

    def span(self, start, end):
        _require(0 <= start < end <= len(self.body) and end-start <= 4096, "unresolved")
        index = bisect_right(self.starts, start)-1
        pos, page, kind, text = self.parts.blocks[index]
        _require(kind != "separator" and end <= pos + len(text), "unmapped")
        quote = self.body[start:end]
        _require(quote.strip(), "unresolved")
        return quote, page

    def unique(self, quote):
        # Count real occurrences (including intersecting ones), never FTS windows.
        found = None
        for pos, _, kind, text in self.parts.blocks:
            if kind == "separator":
                continue
            local = text.find(quote)
            if local >= 0:
                _require(found is None and text.find(quote, local+1) < 0, "ambiguous_quote")
                found = pos+local
        _require(found is not None, "missing_quote")
        return found

    def witness(self, db, start, end):
        parts = self.windows(db)
        for i, runs in enumerate(parts.windows):
            for local, origin, n in runs:
                if origin <= start < origin+n:
                    a = local+start-origin
                    b = a+end-start
                    if parts.location(i, a, b) == (start, end):
                        ref = Reference(*self.key, self.source, parts[i].chunk_id)
                        row = retrieval._chunk(db, ref)
                        _require(row and row[3] == i and row[1][a:b] == self.body[start:end], "unresolved")
                        return dict(ref=str(ref), start=a, end=b, sha256=_hash(self.body[start:end]))
        return None

    def locate(self, db, args, ordinal, passage, snapshot):
        document = args.get("scope") == "document"
        text = self.body if document else passage
        start = args.get("start")
        if "quote" in args:
            quote = args["quote"]
            if start is None:
                if document:
                    start = self.unique(quote)
                else:
                    start = text.find(quote)
                    _require(start >= 0, "missing_quote")
                    _require(text.find(quote, start+1) < 0, "ambiguous_quote")
            _require(text.startswith(quote, start), "missing_quote")
            end = start+len(quote)
        else:
            end = args["end"]
        if not document:
            parts = self.windows(db)
            _require(0 <= ordinal < len(parts) and parts[ordinal].text == passage, "unresolved")
            location = parts.location(ordinal, start, end)
            _require(location is not None, "unmapped")
            start, end = location
        quote, page = self.span(start, end)
        digest = _hash(quote)
        _require(args.get("sha256", digest) == digest, "unresolved")
        anchor = dict(schema="anchor/1", domain=self.key[0], doc_id=self.key[1], revision=self.key[2],
                      source_sha256=self.source, representation_id=self.rid, start=start, end=end,
                      quote_sha256=digest)
        return dict(schema="location/1", status="ok", anchor=anchor, text=quote, page=page,
                    citation=self.witness(db, start, end), snapshot_id=snapshot)


def current(db, domain, doc_id, revision, digest=None, grant_id=None):
    row = db.execute("SELECT event FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
                     (domain, doc_id)).fetchone()
    _require(row, "stale")
    event = Event.parse(json.loads(row[0]))
    _require(event.operation == "upsert" and (event.source_id,event.doc_id,event.revision)
             == (domain,doc_id,revision) and (digest is None or digest == event.sha256), "stale")
    cached = getattr(db, "wb_text", None)
    if cached and cached[:2] == (grant_id,event):
        return cached[2]
    payload, = db.execute("SELECT payload FROM heads WHERE source_id=? AND doc_id=?", (domain,doc_id)).fetchone()
    _require(sha256(payload).hexdigest() == event.sha256, "unresolved")
    doc = Document(db, event)
    if grant_id and hasattr(db, "wb_text"):
        db.wb_text = (grant_id,event,doc)
    return doc


@dataclass(frozen=True)
class SourcePin:
    domain: str
    doc_id: str
    revision: int
    sha256: str


def source_pin(item):
    """Return source identity without manufacturing a passage ref for an anchor."""
    if "anchor" not in item:
        return Reference.parse(item["ref"])
    a = item["anchor"]
    _validate({"anchor": a}, RESOLVE)
    _require(0 < a["end"] - a["start"] <= 4096)
    return SourcePin(a["domain"], a["doc_id"], a["revision"], a["source_sha256"])


def _verified_span(doc, pin):
    _require(pin["representation_id"] == doc.rid, "representation_changed")
    text, page = doc.span(pin["start"], pin["end"])
    _require(_hash(text) == pin["quote_sha256"], "unresolved")
    return text, page


def anchor_states(db, items, *, grant_id=None, texts=None):
    """After whole-manifest authorization, check each source once in this transaction."""
    groups = {}
    for i, item in enumerate(items):
        if "anchor" in item:
            groups.setdefault(source_pin(item), []).append(i)
    states = {}
    if groups and grant_id and hasattr(db, "wb_text"):
        # Only pooled read-only handles retain a document across transactions.
        retrieval._sync_connection_cache(db)
        cached = db.wb_text
        if cached and cached[0] == grant_id:
            # Check the resident document before another source can evict it.
            event = cached[1]
            resident = SourcePin(event.source_id, event.doc_id, event.revision, event.sha256)
            if resident in groups:
                groups = {resident: groups[resident], **groups}
        del cached
    for key, indexes in groups.items():
        try:
            doc = current(db, key.domain, key.doc_id, key.revision, key.sha256, grant_id)
        except SourceError as exc:
            if str(exc) not in ("stale", "unresolved", "unmapped", "index_mismatch"):
                raise
            states.update((i, str(exc)) for i in indexes)
            continue
        for i in indexes:
            try:
                text, _ = _verified_span(doc, items[i]["anchor"])
                if texts is not None:
                    texts[i] = text
                states[i] = "ok"
            except SourceError as exc:
                states[i] = str(exc)
        del doc
    return states


def call(service, token, operation, args, *, fits=None):
    _validate(args, operation)
    pin = args.get("anchor", args)
    if operation == RESOLVE:
        key = pin["domain"], pin["doc_id"], pin["revision"], pin["source_sha256"]
    else:
        ref = Reference.parse(args["ref"])
        key = ref.domain, ref.doc_id, ref.revision, ref.sha256
    with service._read_connection() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token, allow_files=True)
        _require(grant["role"] == "reader" and grant["domain"] == key[0], "denied")
        access.check_document(grant["documents"], key[1])
        with access.read_view(db, grant) as (view, _):
            snapshot = retrieval.snapshot(view, key[0])
            _require(args.get("snapshot_id", snapshot) == snapshot, "snapshot_changed")
            doc = current(view, *key, grant_id=grant["id"])
            _require(pin.get("representation_id", doc.rid) == doc.rid, "representation_changed")
            if operation == RESOLVE:
                text, page = _verified_span(doc, pin)
                return dict(schema="anchor-resolution/1", status="ok", anchor=dict(pin),
                            snapshot_id=snapshot, text=text, page=page)
            ordinal, passage = doc.hit(view, ref)
            if operation == READ:
                if "start" not in args and "next_start" not in args:
                    parts = doc.windows(view)
                    _require(0 <= ordinal < len(parts) and parts[ordinal].text == passage, "unresolved")
                page = doc.page(args, snapshot, ordinal)
                while fits and not fits(page):
                    size = page["end"] - page["start"]
                    _require(size > 1, "response_too_large")
                    page = doc.page(dict(args, limit=size//2), snapshot, ordinal)
                return page
            return doc.locate(view, args, ordinal, passage, snapshot)
