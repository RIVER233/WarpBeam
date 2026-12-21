"""Owner-selected local files. Only bindings and fingerprints survive a request."""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from . import retrieval
from .contracts import Event, SourceError, identity
from .ingestion import extract
from .store import HEADS, SourceStore, file_domain, managed

MEDIA = {".txt": "text/plain", ".md": "text/markdown", ".markdown": "text/markdown"}
MAX_TEXT_FILE = 4 * 1024 * 1024
MAX_TEXT_VIEW = 8 * 1024 * 1024
MEDIA_TYPE = r"[a-z0-9][a-z0-9.+-]{0,62}/[a-z0-9][a-z0-9.+-]{0,126}"


@dataclass(frozen=True)
class _Object:
    source_id: str
    doc_id: str
    operation: str
    revision: int
    media_type: str
    sha256: str
    size: int
    schema: str = "object/1"

    def __post_init__(self):
        identity(self.source_id)
        identity(self.doc_id)
        if (self.schema != "object/1" or self.operation not in ("upsert", "withdraw")
                or type(self.revision) is not int or not 1 <= self.revision < 2**63
                or type(self.size) is not int or self.size < 0
                or not isinstance(self.media_type, str) or not re.fullmatch(MEDIA_TYPE, self.media_type)
                or not isinstance(self.sha256, str) or not re.fullmatch("[0-9a-f]{64}", self.sha256)):
            raise SourceError("invalid_object")

    def canonical(self):
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    def pin(self):
        return dict(domain=self.source_id, doc_id=self.doc_id, revision=self.revision,
                    media_type=self.media_type, size=self.size, sha256=self.sha256)


def validate_pin(pin):
    if not isinstance(pin, dict) or pin.keys() != {"domain", "doc_id", "revision", "media_type", "size", "sha256"}:
        raise SourceError("invalid_object")
    _Object(pin["domain"], pin["doc_id"], "upsert", pin["revision"], pin["media_type"], pin["sha256"], pin["size"])


def _parse(raw):
    data = json.loads(raw)
    if data.get("schema") == "object/1":
        return _Object(**data)
    return Event.parse(data)


def _stamp(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


@contextmanager
def _open(root, relative):
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise SourceError("unsupported_platform")
    path = Path(relative)
    if (not root.is_absolute() or path.is_absolute() or not path.name
            or ".." in root.parts + path.parts or "\0" in str(root / path)):
        raise SourceError("invalid_file")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    directory = os.open("/", flags | os.O_DIRECTORY)
    try:
        root_id = _stamp(os.fstat(directory))[:2] if len(root.parts) == 1 else None
        for i, part in enumerate(root.parts[1:] + path.parts[:-1], 1):
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
            if i == len(root.parts) - 1:
                root_id = _stamp(os.fstat(directory))[:2]
        info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise SourceError("invalid_file")
        fd = os.open(path.name, flags | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(fd)
            if _stamp(opened) != _stamp(info) or not stat.S_ISREG(opened.st_mode):
                raise SourceError("changed")
            yield stream, _stamp(opened) + root_id
    except FileNotFoundError:
        raise SourceError("missing" if root_id else "unavailable") from None
    finally:
        os.close(directory)


def _verify(root, relative, expected):
    try:
        with _open(root, relative) as (_, current):
            if current != expected:
                raise SourceError("changed")
    except (OSError, SourceError):
        raise SourceError("snapshot_changed") from None


def _read(root, relative, expected=None, *, stream_only=False):
    try:
        with _open(root, relative) as (stream, stamp):
            if expected is not None and stamp != expected:
                raise SourceError("changed")
            if stream_only:
                data = None
                hasher = hashlib.sha256()
                remaining = stamp[2]
                while remaining:
                    chunk = stream.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise SourceError("changed")
                    hasher.update(chunk)
                    remaining -= len(chunk)
                digest = hasher.hexdigest()
            else:
                if stamp[2] > MAX_TEXT_FILE:
                    raise SourceError("object_too_large")
                data = stream.read(MAX_TEXT_FILE + 1)
                digest = hashlib.sha256(data).hexdigest()
            if stream.tell() != stamp[2] or _stamp(os.fstat(stream.fileno())) != stamp[:5]:
                raise SourceError("changed")
            return data, stamp, digest
    except OSError:
        raise SourceError("unavailable") from None


def _record(db, domain, doc):
    return db.execute("""SELECT event,root,relative,stamp,projection FROM local_files
                         WHERE domain=? AND doc_id=?""", (domain, doc)).fetchone()


def bind(home, domain, doc, revision, root, relative, *, media_type=None):
    """An explicit same-revision relocation must preserve object identity and extraction."""
    root, relative = Path(root).absolute(), Path(relative)
    media = MEDIA.get(relative.suffix.lower())
    if media_type is None and not media:
        raise SourceError("unsupported_media")
    if (root / relative).is_relative_to(Path(home).absolute()):
        raise SourceError("invalid_file")
    if media_type is not None and (not isinstance(media_type, str) or not re.fullmatch(MEDIA_TYPE, media_type)):
        raise SourceError("unsupported_media")
    data, stamp, digest = _read(root, relative, stream_only=media_type is not None)
    if media_type is not None:
        event = _Object(domain, doc, "upsert", revision, media_type, digest, stamp[2])
        projection = None
    else:
        event = Event("source/1", domain, doc, "upsert", revision, media, digest)
        projection = retrieval.projection_digest(extract(media, data))
    record = (event.canonical(), str(root), str(relative), json.dumps(stamp), projection)
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if managed(db, domain) or db.execute("SELECT 1 FROM heads WHERE source_id=?", (domain,)).fetchone():
            raise SourceError("domain_in_use")
        db.execute("""CREATE TABLE IF NOT EXISTS local_files(
            domain TEXT, doc_id TEXT, event TEXT, root TEXT, relative TEXT, stamp TEXT,
            projection TEXT, PRIMARY KEY(domain,doc_id)) WITHOUT ROWID""")
        _verify(root, relative, stamp)
        old = _record(db, domain, doc)
        previous = _parse(old[0]) if old else None
        if previous and previous.schema != event.schema:
            raise SourceError("conflict")
        if old == record:
            return _receipt(event, "duplicate")
        moved = previous and previous.revision == revision
        if moved and old[1] is None:
            if old[0] != record[0] or old[4] != projection:
                raise SourceError("conflict")
        elif moved:
            if old[0] != record[0] or old[1] != record[1] or old[2] == record[2] or old[4] != projection:
                raise SourceError("conflict")
            prior = json.loads(old[3])
            # Renaming may update ctime. Keep the root, file identity, size and mtime pinned.
            if prior[:4] != stamp[:4] or prior[5:] != stamp[5:]:
                raise SourceError("conflict")
        elif revision != (previous.revision if previous else 0) + 1:
            raise SourceError("conflict")
        db.execute("INSERT OR REPLACE INTO local_files VALUES(?,?,?,?,?,?,?)", (domain, doc, *record))
        return _receipt(event, "relocated" if moved else "bound")


def _receipt(event, status):
    receipt = dict(status=status, domain=event.source_id, doc_id=event.doc_id,
                   revision=event.revision, sha256=event.sha256)
    if isinstance(event, _Object) and event.operation == "upsert":
        receipt["object"] = event.pin()
    return receipt


def _existing(db, domain, doc):
    identity(doc)
    row = _record(db, domain, doc) if file_domain(db, identity(domain)) else None
    if not row:
        raise SourceError("missing")
    event = _parse(row[0])
    if (event.source_id, event.doc_id) != (domain, doc):
        raise SourceError("index_mismatch")
    return row, event


def registered_objects(db, grant):
    pins = []
    for doc in grant["documents"]:
        _, event = _existing(db, grant["domain"], doc)
        if isinstance(event, _Object) and event.operation == "upsert":
            pins.append(event.pin())
    return pins


def status(home, domain, doc):
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        row, event = _existing(db, domain, doc)
        if event.operation == "withdraw":
            return _receipt(event, "withdrawn")
        try:
            _load(row, event)
            _verify(Path(row[1]), row[2], json.loads(row[3]))
        except SourceError as exc:
            return _receipt(event, str(exc))
        return _receipt(event, "current")


def withdraw(home, domain, doc, revision):
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _, old = _existing(db, domain, doc)
        event = replace(old, operation="withdraw", revision=revision)
        if old == event:
            return _receipt(event, "duplicate")
        if old.operation != "upsert" or revision != old.revision + 1:
            raise SourceError("conflict")
        db.execute("""UPDATE local_files SET event=?,root=NULL,relative=NULL,stamp=NULL,projection=NULL
                      WHERE domain=? AND doc_id=?""", (event.canonical(), domain, doc))
        return _receipt(event, "withdrawn")


def _load(row, event):
    _, root, relative, stamp, projection = row
    if root is None:
        raise SourceError("unbound")
    data, actual, digest = _read(Path(root), relative, json.loads(stamp), stream_only=isinstance(event, _Object))
    if digest != event.sha256:
        raise SourceError("changed")
    if isinstance(event, _Object):
        if actual[2] != event.size:
            raise SourceError("changed")
        return None, ()
    passages = extract(event.media_type, data)
    if retrieval.projection_digest(passages) != projection:
        raise SourceError("projection_changed")
    return data, passages


@contextmanager
def view(db, grant):
    domain = grant["domain"]
    gaps, loaded = [], []
    size = 0
    with closing(sqlite3.connect(":memory:")) as memory:
        memory.execute("PRAGMA temp_store=MEMORY")
        memory.execute(HEADS)
        for doc in grant["documents"]:
            row, event = _existing(db, domain, doc)
            if isinstance(event, _Object):
                continue
            data = None
            if event.operation == "withdraw":
                gaps.append(dict(doc_id=doc, reason="withdrawn"))
            elif row[1] is None:
                gaps.append(dict(doc_id=doc, reason="unbound"))
                continue
            else:
                size += json.loads(row[3])[2]
                if size > MAX_TEXT_VIEW:
                    raise SourceError("file_budget")
                try:
                    data, passages = _load(row, event)
                except SourceError as exc:
                    reason = str(exc) if str(exc) in ("missing", "changed", "projection_changed") else "unavailable"
                    gaps.append(dict(doc_id=doc, reason=reason))
                    if reason in ("missing", "unavailable"):
                        continue
                else:
                    loaded.append(row)
                    retrieval.write_index(memory, event, passages)
            memory.execute("INSERT INTO heads VALUES(?,?,?,?,?)", (domain, doc, event.revision, row[0], data))
        yield memory, gaps
        for _, root, relative, stamp, _ in loaded:
            _verify(Path(root), relative, json.loads(stamp))


@contextmanager
def check_objects(db, grant, pins):
    """All pins must have passed the caller's scope check before any object I/O."""
    remaining = grant.get("object_mib", 0) * 1024 * 1024
    checked, loaded = {}, []
    states = []
    for pin in pins:
        doc = pin["doc_id"]
        row, event = _existing(db, grant["domain"], doc)
        if not isinstance(event, _Object) or event.operation != "upsert" or pin != event.pin():
            states.append("stale")
            continue
        if doc not in checked:
            if event.size > remaining:
                checked[doc] = "over_budget"
            else:
                remaining -= event.size
                try:
                    _load(row, event)
                except SourceError as exc:
                    checked[doc] = "stale" if str(exc) == "changed" else "unavailable"
                else:
                    loaded.append(row)
                    checked[doc] = "current"
        states.append(checked[doc])
    yield states
    for _, root, relative, stamp, _ in loaded:
        _verify(Path(root), relative, json.loads(stamp))
