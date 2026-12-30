"""Opt-in managed source history. One receipt per publication transaction."""
import json
import secrets
import sqlite3

from . import intake, publication, vault
from .contracts import Event, SourceError, identity
from .ingestion import extract
from .service import decode
from .store import SourceStore, apply_locked, managed, read_object

FORMAT = "managed-sources/1"
MAX_LINE = 1024 * 1024


def _require(ok, error="invalid_delta"):
    if not ok:
        raise SourceError(error)


def _count(db, domain):
    return db.execute("SELECT count(*) FROM import_receipts WHERE json_extract(result,'$.domain')=?",
                      (domain,)).fetchone()[0]


def _check_baseline(db, domain):
    """Pre-management heads have no import record. Only their native index can pin replay."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    native = """EXISTS(SELECT 1 FROM indexed i WHERE i.domain=h.source_id
        AND i.doc_id=h.doc_id AND i.revision=h.revision AND typeof(i.digest)='text'
        AND length(i.digest)=64 AND i.digest NOT GLOB '*[^0-9a-f]*')""" if "indexed" in tables else "0"
    if "parse_history" in tables:
        native += """ AND NOT EXISTS(SELECT 1 FROM parse_history p
            WHERE p.domain=h.source_id AND p.doc_id=h.doc_id)"""
    # A lost managed binding must never be treated as an SDK import.
    invalid = db.execute(f"""SELECT 1 FROM heads h LEFT JOIN import_bindings b
        ON b.domain=h.source_id AND b.doc=h.doc_id
        WHERE h.source_id=? AND h.payload IS NOT NULL AND b.doc IS NULL
        AND (NOT ({native}) OR h.doc_id IN (SELECT json_extract(result,'$.doc_id')
            FROM import_receipts WHERE json_extract(result,'$.domain')=?)) LIMIT 1""", (domain, domain))
    _require(not invalid.fetchone(), "projection_mismatch")


def enable(home, domain):
    identity(domain)
    _require((home / vault.DB).is_file(), "missing")
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _require(managed(db, domain), "managed_domain_required")
        _check_baseline(db, domain)
        db.execute("""CREATE TABLE IF NOT EXISTS source_streams(
            domain TEXT PRIMARY KEY, stream TEXT, prior INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS source_history(
            domain TEXT, seq INTEGER, receipt TEXT UNIQUE, event TEXT, payload BLOB,
            PRIMARY KEY(domain,seq))""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS record_publication AFTER INSERT ON import_receipts
            BEGIN
              INSERT INTO source_history
              SELECT h.source_id, 1+coalesce((SELECT max(seq) FROM source_history
                     WHERE domain=h.source_id),0), NEW.id, h.event,
                     CASE WHEN json_extract(NEW.result,'$.operation')!='duplicate'
                          THEN h.payload END
              FROM heads h JOIN source_streams s ON s.domain=h.source_id
              WHERE h.source_id=json_extract(NEW.result,'$.domain')
                AND h.doc_id=json_extract(NEW.result,'$.doc_id');
            END""")
        db.execute("INSERT OR IGNORE INTO source_streams VALUES(?,?,?)",
                   (domain, secrets.token_hex(16), _count(db, domain)))
        return _position(db, domain)


def _stream(db, domain):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='source_streams'").fetchone():
        raise SourceError("history_not_enabled")
    row = db.execute("SELECT stream,prior FROM source_streams WHERE domain=?", (domain,)).fetchone()
    _require(row, "history_not_enabled")
    return row


def _position(db, domain):
    stream, prior = _stream(db, domain)
    count, end = db.execute("SELECT count(*),coalesce(max(seq),0) FROM source_history WHERE domain=?",
                            (domain,)).fetchone()
    _require(count == end and prior + end == _count(db, domain), "history_gap")
    return dict(domain=domain, stream=stream, position=end)


def verify_journal(db):
    for domain, in db.execute("SELECT domain FROM source_streams"):
        _position(db, domain)
    for raw, result, data in db.execute("""SELECT h.event,r.result,h.payload FROM source_history h
            LEFT JOIN import_receipts r ON r.id=h.receipt"""):
        _require(result, "history_gap")
        event = Event.parse(json.loads(raw))
        if event.operation == "upsert" and json.loads(result)["operation"] != "duplicate":
            _require(data is not None and intake.sha(data) == event.sha256, "digest_mismatch")


def log(home, domain, after=0):
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        info = _position(db, identity(domain))
        _require(0 <= after <= info["position"], "invalid_position")
        rows = db.execute("""SELECT h.seq,r.result FROM source_history h
            JOIN import_receipts r ON r.id=h.receipt WHERE h.domain=? AND h.seq>?
            ORDER BY h.seq LIMIT 50""", (domain, after))
        return dict(info, entries=[dict(position=n, receipt=json.loads(raw)) for n, raw in rows])


def forget(home, domain, stream):
    _require((home / vault.DB).is_file(), "missing")
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _require(_stream(db, identity(domain))[0] == stream, "history_fork")
        db.execute("DELETE FROM source_streams WHERE domain=?", (domain,))
        db.execute("DELETE FROM source_history WHERE domain=?", (domain,))
        return dict(domain=domain, stopped=True)


def _prefix(db, domain, end):
    return db.execute("""SELECT seq,receipt FROM source_history
                         WHERE domain=? AND seq<=? ORDER BY seq""", (domain, end))


def export(home, domain, snapshot, target):
    _require(not target.resolve().is_relative_to(snapshot.resolve()), "new_destination_required")
    vault.verify(snapshot)
    with SourceStore(snapshot, readonly=True).connect() as base, SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        start = _position(base, identity(domain))
        stop = _position(db, domain)
        first = start["position"]
        _require(start["stream"] == stop["stream"] and first <= stop["position"]
                 and all(a == b for a, b in zip(_prefix(base, domain, first), _prefix(db, domain, first))),
                 "history_fork")
        _check_baseline(base, domain)
        header = dict(format=FORMAT, base=vault.digest(snapshot / "manifest.json"),
                      start=first, **stop)
        with vault.destination(home, target) as out:
            path = out / "changes.jsonl"
            with path.open("wb") as f:
                f.write((intake.canonical(header)+"\n").encode())
                rows = db.execute("""SELECT h.seq,h.event,h.payload,r.result,r.binding
                    FROM source_history h JOIN import_receipts r ON r.id=h.receipt
                    WHERE h.domain=? AND h.seq>? ORDER BY h.seq""", (domain, first))
                last = first
                for seq, raw, data, result, binding in rows:
                    _require(seq == last + 1, "history_gap")
                    record, receipt = json.loads(raw), json.loads(result)
                    event = Event.parse(record)
                    if event.operation == "upsert" and receipt["operation"] != "duplicate":
                        _require(data is not None, "history_gap")
                        _require(intake.sha(data) == event.sha256, "digest_mismatch")
                        (out / event.sha256).write_bytes(data)
                    item = dict(seq=seq, event=record, receipt=receipt, binding=binding)
                    line = (intake.canonical(item)+"\n").encode()
                    _require(len(line) <= MAX_LINE, "record_too_large")
                    f.write(line)
                    last = seq
                _require(last == stop["position"], "history_gap")
            return dict(header, sha256=vault.digest(path))


def _apply(db, event, data, binding):
    passages = None
    if event.operation == "upsert":
        _require(data is not None and intake.sha(data) == event.sha256, "digest_mismatch")
        if event.media_type == "application/pdf" and binding and "quality" in json.loads(binding):
            # Owner confirmation can include partially indexed or scanned PDFs.
            from .document_quality import inspect_pdf
            passages, _ = inspect_pdf(data)
        else:
            passages = extract(event.media_type, data)
        projection = intake.projection_digest(passages)
        _require(binding and json.loads(binding)["projection"] == projection, "projection_mismatch")
    db.execute("INSERT INTO import_permit VALUES(?)", (event.canonical(),))
    _require(apply_locked(db, event, lambda: data, prepared=passages) == "applied")
    db.execute("DELETE FROM import_permit WHERE event=?", (event.canonical(),))
    if binding:
        db.execute("INSERT OR REPLACE INTO import_bindings VALUES(?,?,?)",
                   (event.source_id, event.doc_id, binding))


def _seed(base, db, domain):
    _check_baseline(base, domain)
    rows = base.execute("""SELECT h.event,h.payload,b.record FROM heads h LEFT JOIN import_bindings b
        ON h.source_id=b.domain AND h.doc_id=b.doc WHERE h.source_id=?""", (domain,))
    for raw, data, binding in rows:
        event = Event.parse(json.loads(raw))
        _require(event.source_id == domain)
        if binding is None and data is not None and event.operation == "upsert":
            digest = base.execute("SELECT digest FROM indexed WHERE domain=? AND doc_id=? AND revision=?",
                                  (domain, event.doc_id, event.revision)).fetchone()
            _require(digest, "projection_mismatch")
            binding = intake.canonical(dict(kind="note", metadata=dict(record_key=event.doc_id),
                                            policy=intake.POLICY, projection=digest[0]))
        _apply(db, event, data, binding)
    db.executemany("INSERT INTO import_receipts VALUES(?,?,?,?)", base.execute(
        "SELECT id,plan,result,binding FROM import_receipts WHERE json_extract(result,'$.domain')=?", (domain,)))


def _step(db, domain, folder, item):
    event = Event.parse(item["event"])
    r = item["receipt"]
    doc = event.doc_id
    _require(r["schema"] == "receipt/1" and r["domain"] == event.source_id == domain
             and r["doc_id"] == doc and r["revision"] == event.revision and r["sha256"] == event.sha256)
    old = intake.head(db, domain, doc)
    if r["operation"] == "duplicate":
        _require(old == item["event"] and event.operation == "upsert")
    else:
        _require(event.revision == (old["revision"] if old else 0) + 1)
        if event.operation == "withdraw":
            _require(r["operation"] == "withdraw" and item["binding"] is None
                     and old and old["operation"] == "upsert" and old["sha256"] == event.sha256)
            data = None
        else:
            expected = "create" if not old else "restore" if old["operation"] == "withdraw" else "update"
            _require(r["operation"] == expected)
            data = read_object(folder, event.sha256)
        _apply(db, event, data, item["binding"])
    db.execute("INSERT INTO import_receipts VALUES(?,?,?,?)",
               (r["id"], r["plan"], intake.canonical(r), item["binding"]))


def replay(snapshot, folder, target, sha256, *, until=None):
    """Materialize one prefix in a fresh paused domain. Never advance an existing library."""
    _require(not target.resolve().is_relative_to(folder.resolve()), "new_destination_required")
    path = folder / "changes.jsonl"
    _require(not path.is_symlink() and path.is_file() and vault.digest(path) == sha256, "delta_mismatch")
    vault.verify(snapshot)
    try:
        with path.open("rb") as f, SourceStore(snapshot, readonly=True).connect() as base:
            header = decode(f.readline(4096))
            domain = identity(header["domain"])
            start = _position(base, domain)
            _require(header["format"] == FORMAT and header["base"] == vault.digest(snapshot / "manifest.json")
                     and header["stream"] == start["stream"] and header["start"] == start["position"],
                     "baseline_mismatch")
            end = header["position"]
            limit = end if until is None else until
            _require(type(end) is int and type(limit) is int and header["start"] <= limit <= end,
                     "invalid_position")
            with vault.destination(snapshot, target) as out:
                publication.manage(out, domain)
                publication.manage(out, domain, paused=True)
                with SourceStore(out).connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    _seed(base, db, domain)
                    for seq in range(header["start"] + 1, end + 1):
                        line = f.readline(MAX_LINE)
                        _require(line.endswith(b"\n"), "history_gap")
                        item = decode(line)
                        _require(item["seq"] == seq, "history_gap")
                        if seq <= limit:
                            _step(db, domain, folder, item)
                    _require(not f.read(1))
                _require(vault.digest(path) == sha256, "delta_mismatch")
                count = vault.check(out / vault.DB)
            return dict(format=FORMAT, domain=domain, position=limit, documents=count, paused=True)
    except SourceError:
        raise
    except (TypeError, ValueError, KeyError, RecursionError, sqlite3.IntegrityError):
        raise SourceError("invalid_delta") from None
