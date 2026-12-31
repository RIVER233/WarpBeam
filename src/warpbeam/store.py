"""Current source heads. No external files are needed after a successful apply."""
import hashlib
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from . import hybrid, retrieval
from .contracts import Event, SourceError, identity
from .ingestion import extract
from .retrieval import clear_index, write_index

HEADS = """CREATE TABLE IF NOT EXISTS heads (
    source_id TEXT NOT NULL, doc_id TEXT NOT NULL,
    revision INTEGER NOT NULL, event TEXT NOT NULL, payload BLOB,
    PRIMARY KEY (source_id, doc_id))"""

MAX_BYTES = 32 * 1024 * 1024


def read_object(root: Path, digest: str) -> bytes:
    path = root / digest
    if path.is_symlink() or not path.is_file():
        raise SourceError("invalid_object")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise SourceError("object_too_large")
    if hashlib.sha256(data).hexdigest() != digest:
        raise SourceError("digest_mismatch")
    return data


class CachedConnection(sqlite3.Connection):
    """SQLite connection carrying per-connection snapshot/scoped caches tied to PRAGMA data_version."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.wb_text = self.wb_read_bounds = None
        self.wb_snapshot_cache = {}
        self.wb_domain_fts_cache = {}
        self.wb_data_version = None
        self.wb_projection = None
        self.wb_scope_key = None
        self.wb_scoped_key = None

    def close(self):
        self.wb_projection = self.wb_text = None
        super().close()


class SourceStore:
    def __init__(self, home: Path, *, vectors=None, readonly=False):
        self.readonly = readonly
        self.vectors = vectors or hybrid.VectorCache()
        self.home = home

    @contextmanager
    def connect(self):
        if self.readonly:
            path = self.home / "sources.sqlite"
            if path.exists():
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)) as db:
                    db.execute("PRAGMA trusted_schema=OFF")
                    db.execute("PRAGMA busy_timeout=5000")
                    db.execute("PRAGMA temp_store=MEMORY")
                    yield db
                return
            # Preserve empty-home search semantics without creating local state.
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute(HEADS)
                db.execute("PRAGMA query_only=ON")
                yield db
            return
        self.home.mkdir(parents=True, exist_ok=True)
        db_path = self.home / "sources.sqlite"
        is_new = not db_path.exists()
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("PRAGMA synchronous=FULL")
            if is_new:
                for attempt in range(8):
                    try:
                        if db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                            db.execute("PRAGMA journal_mode=WAL")
                        break
                    except sqlite3.OperationalError as exc:
                        if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                            raise
                        if attempt == 7:
                            raise
                        time.sleep(0.01 * (attempt + 1))
            db.execute(HEADS)
            with db:
                yield db

    def status(self, source_id: str, doc_id: str) -> dict:
        key = identity(source_id), identity(doc_id)
        with self.connect() as db:
            row = db.execute("SELECT event FROM heads WHERE source_id=? AND doc_id=?", key).fetchone()
        if not row:
            raise SourceError("missing")
        return json.loads(row[0])

    def apply_bytes(self, event: Event, payload: bytes | None) -> str:
        """Atomic owner write. No storage-specific connection escapes to the caller."""
        if self.readonly:
            raise SourceError("denied")
        if not isinstance(event, Event):
            raise SourceError("invalid_event")
        if event.operation == "upsert":
            if type(payload) is not bytes:
                raise SourceError("invalid_object")
            if len(payload) > MAX_BYTES:
                raise SourceError("object_too_large")
            if hashlib.sha256(payload).hexdigest() != event.sha256:
                raise SourceError("digest_mismatch")
        elif payload is not None:
            raise SourceError("invalid_object")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return apply_locked(db, event, lambda: payload)

    def apply(self, event: Event, objects: Path) -> str:
        return self._apply(event, objects, index=False)

    def ingest(self, event: Event, objects: Path) -> str:
        return self._apply(event, objects, index=True)

    def search(self, query: str, *, domain=None, limit=10, mode="lexical", strict=False):
        with self.connect() as db:
            db.execute("BEGIN")
            return retrieval.search(db, query, domain, limit, mode, self.vectors, strict)

    def resolve(self, ref: str, *, domain=None):
        with self.connect() as db:
            db.execute("BEGIN")
            return retrieval.resolve(db, ref, domain)

    def read(self, ref, *, domain=None, offset=0, limit=5):
        with self.connect() as db:
            db.execute("BEGIN")
            return retrieval.read(db, ref, domain, offset, limit)

    def _apply(self, event, objects, *, index):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return apply_locked(db, event, lambda: read_object(objects, event.sha256), index)


def file_domain(db, domain):
    return (db.execute("SELECT 1 FROM sqlite_master WHERE name='local_files'").fetchone()
            and db.execute("SELECT 1 FROM local_files WHERE domain=?", (domain,)).fetchone())


def managed(db, domain):
    return (db.execute("SELECT 1 FROM sqlite_master WHERE name='import_domains'").fetchone()
            and db.execute("SELECT 1 FROM import_domains WHERE domain=?", (domain,)).fetchone())


def apply_locked(db, event, load_payload, index=True, *, prepared=None):
    """Caller holds the writer lock and supplies verified bytes only if needed."""
    if file_domain(db, event.source_id):
        raise SourceError("denied")
    if managed(db, event.source_id) and not db.execute(
            "SELECT 1 FROM import_permit WHERE event=?", (event.canonical(),)).fetchone():
        raise SourceError("denied")
    key = event.source_id, event.doc_id
    encoded = event.canonical()
    head = db.execute("SELECT revision, event FROM heads WHERE source_id=? AND doc_id=?",
                      key).fetchone()
    if head and event.revision < head[0]:
        raise SourceError("stale")
    if head and event.revision == head[0]:
        if encoded != head[1]:
            raise SourceError("conflict")
        if not index or event.operation == "withdraw":
            return "duplicate"
        if retrieval.initialized(db) and db.execute(
                "SELECT 1 FROM indexed WHERE domain=? AND doc_id=? AND revision=?",
                (*key, event.revision)).fetchone():
            return "duplicate"
        payload = db.execute("SELECT payload FROM heads WHERE source_id=? AND doc_id=?",
                             key).fetchone()[0]
        if payload is None or hashlib.sha256(payload).hexdigest() != event.sha256:
            raise SourceError("digest_mismatch")
        write_index(db, event, extract(event.media_type, payload))
        return "indexed"
    # A withdrawal is a source-level tombstone even if intermediate events
    # never arrived. Its digest identifies what the producer withdrew.
    payload = load_payload() if event.operation == "upsert" else None
    passages = prepared
    if passages is None and index and payload is not None:
        passages = extract(event.media_type, payload)
    # A new logical document has no projection to remove. An FTS5
    # predicate on its UNINDEXED doc_id would otherwise scan every row.
    if head:
        from .passage_index import invalidate
        invalidate(db, *key, passages)
        clear_index(db, key)
    db.execute("""INSERT INTO heads VALUES(?,?,?,?,?)
        ON CONFLICT(source_id,doc_id) DO UPDATE SET revision=excluded.revision,
        event=excluded.event, payload=excluded.payload""",
               (*key, event.revision, encoded, payload))
    if head:
        from . import parse_cache
        previous = Event.parse(json.loads(head[1]))
        if event.operation == "withdraw" or previous.sha256 != event.sha256:
            parse_cache.prune(db, event.source_id, previous.sha256)
    if passages is not None:
        write_index(db, event, passages)
    return "applied"
