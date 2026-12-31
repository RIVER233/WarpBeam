"""Canonical text and exact window provenance. Internal to a scoped transaction."""
from bisect import bisect_right
from dataclasses import dataclass
from itertools import groupby
import hashlib
import json

from .contracts import SourceError


@dataclass(frozen=True)
class Piece:
    """Each run maps (local start, document start, length). Gaps are synthetic."""
    text: str
    runs: tuple

    def cut(self, start, end, *, strip=False):
        text = self.text[start:end]
        if strip:
            start += len(text) - len(text.lstrip())
            text = text.strip()
            end = start + len(text)
        runs = []
        for pos, origin, size in self.runs:
            lo, hi = max(start, pos), min(end, pos + size)
            if lo < hi:
                runs.append((lo - start, origin + lo - pos, hi - lo))
        return Piece(text, tuple(runs))

    def join(self, other, separator=""):
        shift = len(self.text) + len(separator)
        return Piece(self.text + separator + other.text,
                     self.runs + tuple((p + shift, o, n) for p, o, n in other.runs))


class Extraction(list):
    """Keep the compatibility Passage sequence separate from its source blocks."""
    def __init__(self, recipe):
        super().__init__()
        self.recipe = recipe
        self.blocks = []
        self.windows = []
        self.size = 0

    def block(self, page, kind, text):
        start = self.size
        self.blocks.append((start, page, kind, text))
        self.size += len(text)
        return Piece(text, ((0, start, len(text)),) if text else ())

    def add(self, passage, piece):
        self.append(passage)
        self.windows.append(piece.runs)

    def snapshot(self):
        data = dict(recipe=self.recipe, blocks=self.blocks, windows=self.windows)
        return dict(data, digest=_digest(data))

    @classmethod
    def restore(cls, passages, state):
        _check(state.get("digest") == _digest({k: v for k, v in state.items() if k != "digest"}))
        result = cls(state["recipe"])
        result.extend(passages)
        result.blocks = [tuple(row) for row in state["blocks"]]
        result.size = sum(len(row[3]) for row in result.blocks)
        result.windows = [tuple(map(tuple, runs)) for runs in state["windows"]]
        return result

    def location(self, ordinal, start, end):
        """Return one exact range, never bridge a synthetic gap or a repeated header."""
        if not 0 <= ordinal < len(self.windows) or not 0 <= start < end <= len(self[ordinal].text):
            return None
        first = last = None
        for pos, origin, size in self.windows[ordinal]:
            if pos + size <= start:
                continue
            if pos > start or (first is not None and origin != last):
                return None
            if first is None:
                first = origin + start - pos
            last = origin + size
            if end <= pos + size:
                return first, origin + end - pos
            start = pos + size
        return None


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def identity(key, source_digest, parts):
    return _digest(("text/1", key, source_digest, parts.recipe, parts.blocks))


def _check(condition):
    if not condition:
        raise SourceError("index_mismatch")


def _validate(parts):
    size = 0
    for start, page, kind, text in parts.blocks:
        _check(start == size)
        size += len(text)
    _check(len(parts.windows) == len(parts))
    body = "".join(row[3] for row in parts.blocks)
    for part, runs in zip(parts, parts.windows):
        _check(bool(runs))
        cursor = 0
        for pos, origin, n in runs:
            _check((pos == cursor or (pos == cursor + 1 and part.text[cursor:pos] == "\n"))
                   and n > 0 and 0 <= origin <= size - n
                   and pos + n <= len(part.text)
                   and body[origin:origin+n] == part.text[pos:pos+n])
            cursor = pos + n
        _check(cursor == len(part.text))


def exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='representations'").fetchone()


def clear(db, key):
    if exists(db):
        for table in ("window_spans", "text_blocks", "representations"):
            db.execute(f"DELETE FROM {table} WHERE domain=? AND doc_id=?", key)


def save(db, key, source_digest, parts, projection):
    # Legacy snapshots without coordinates must stay unmapped.
    if not isinstance(parts, Extraction):
        return
    _validate(parts)
    db.execute("""CREATE TABLE IF NOT EXISTS representations(
        domain TEXT, doc_id TEXT, revision INTEGER, representation_id TEXT NOT NULL,
        recipe TEXT NOT NULL, mapping_digest TEXT NOT NULL,
        PRIMARY KEY(domain,doc_id)) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS text_blocks(
        domain TEXT, doc_id TEXT, revision INTEGER, start INTEGER, seq INTEGER,
        page INTEGER, kind TEXT, body TEXT,
        PRIMARY KEY(domain,doc_id,revision,start,seq)) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS window_spans(
        domain TEXT, doc_id TEXT, revision INTEGER, ordinal INTEGER, local_start INTEGER,
        origin INTEGER, size INTEGER,
        PRIMARY KEY(domain,doc_id,revision,ordinal,local_start)) WITHOUT ROWID""")
    rid = identity(key, source_digest, parts)
    mapping = _digest(("chunk/1", rid, projection, parts.windows))
    db.execute("INSERT INTO representations VALUES(?,?,?,?,?,?)",
               (*key, rid, json.dumps(parts.recipe, sort_keys=True), mapping))
    db.executemany("INSERT INTO text_blocks VALUES(?,?,?,?,?,?,?,?)",
                   ((*key, start, i, page, kind, text)
                    for i, (start, page, kind, text) in enumerate(parts.blocks)))
    db.executemany("INSERT INTO window_spans VALUES(?,?,?,?,?,?,?)",
                   ((*key, i, pos, origin, size) for i, runs in enumerate(parts.windows)
                    for pos, origin, size in runs))


def _replay(parts, assets):
    """Materialize chunk/1 from source ranges, including its synthetic caption LF."""
    from .ingestion import Passage, chunk_digest
    body = "".join(row[3] for row in parts.blocks)
    starts = [row[0] for row in parts.blocks]
    for i, runs in enumerate(parts.windows):
        fragments = []
        cursor = 0
        page = None
        for pos, origin, size in runs:
            _check(pos in (cursor, cursor+1) and size > 0 and 0 <= origin <= len(body)-size)
            block = parts.blocks[bisect_right(starts, origin)-1]
            _check(origin+size <= block[0]+len(block[3]) and block[2] != "separator")
            if cursor:
                _check(page == block[1])
            page = block[1]
            if pos != cursor:
                fragments.append("\n")
            fragments.append(body[origin:origin+size])
            cursor = pos+size
        text = "".join(fragments)
        parts.append(Passage(page, text, chunk_digest(page, i, text), **assets.get(i, {})))


def load_text(db, key, source_digest):
    """Verify one representation without consulting the current search projection."""
    if not exists(db):
        return None
    row = db.execute("""SELECT representation_id,recipe FROM representations
        WHERE domain=? AND doc_id=? AND revision=?""", key).fetchone()
    if not row:
        return None
    rid, recipe = row
    try:
        parts = Extraction(json.loads(recipe))
    except (ValueError, TypeError):
        raise SourceError("index_mismatch") from None
    for start, seq, page, kind, text in db.execute("""SELECT start,seq,page,kind,body
            FROM text_blocks WHERE domain=? AND doc_id=? AND revision=? ORDER BY start,seq""", key):
        _check(seq == len(parts.blocks) and start == parts.size and isinstance(text, str))
        parts.block(page, kind, text)
    _check(identity(key, source_digest, parts) == rid)
    return rid, parts


def load(db, key, passages=None, *, assets=None):
    """Load verified text. Optionally compare against the stored compatibility rows."""
    if not exists(db):
        return None
    row = db.execute("""SELECT r.mapping_digest,h.event,i.digest
        FROM representations r JOIN heads h ON h.source_id=r.domain AND h.doc_id=r.doc_id
        AND h.revision=r.revision JOIN indexed i ON i.domain=r.domain AND i.doc_id=r.doc_id
        AND i.revision=r.revision
        WHERE r.domain=? AND r.doc_id=? AND r.revision=? AND h.payload IS NOT NULL""", key).fetchone()
    if not row:
        return None
    mapping, raw, projection = row
    rid, parts = load_text(db, key, json.loads(raw)["sha256"])
    load_windows(db, key, parts, rid, projection, mapping, assets)
    if passages is not None:
        _check(len(passages) == len(parts))
        for p, stored in zip(parts, passages):
            _check((p.page, p.text, p.chunk_id) == (stored.page, stored.text, stored.chunk_id))
    return parts


def load_windows(db, key, parts, rid, projection, mapping, assets=None):
    """Attach verified compatibility windows to previously verified text."""
    for i, pos, origin, size in db.execute("""SELECT ordinal,local_start,origin,size
            FROM window_spans WHERE domain=? AND doc_id=? AND revision=? ORDER BY ordinal,local_start""", key):
        if i == len(parts.windows):
            parts.windows.append([])
        _check(i == len(parts.windows)-1 and i >= 0)
        parts.windows[i].append((pos, origin, size))
    _check(_digest(("chunk/1", rid, projection, parts.windows)) == mapping)
    _replay(parts, assets or {})
    actual = "".join(p.chunk_id for p in parts)
    _check(hashlib.sha256(actual.encode()).hexdigest() == projection)


def verify(db):
    from .ingestion import Passage
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    required = {"representations", "window_spans", "text_blocks"}
    if not required.intersection(tables):
        return
    _check(required <= tables)
    for table in ("text_blocks", "window_spans"):
        _check(not db.execute(f"""SELECT 1 FROM {table} t LEFT JOIN representations r
            USING(domain,doc_id,revision) WHERE r.domain IS NULL LIMIT 1""").fetchone())
    # One ordered scan. Filtering FTS5 by its unindexed document ID per head
    # would turn a backup into quadratic work.
    remaining = set(db.execute("SELECT domain,doc_id,revision FROM representations"))
    rows = db.execute("""SELECT domain,doc_id,revision,page,body,chunk_id,ordinal
                         FROM passages ORDER BY domain,doc_id,revision,ordinal""")
    for key, group in groupby(rows, lambda row: row[:3]):
        if key not in remaining:
            continue
        remaining.remove(key)
        passages = []
        for row in group:
            _check(row[6] == len(passages))
            passages.append(Passage(*row[3:6]))
        _check(load(db, key, passages) is not None)
    for key in remaining:
        _check(load(db, key, []) is not None)
