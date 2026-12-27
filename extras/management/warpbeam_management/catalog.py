"""Owner-only, local SQLite catalog. Never stores paths, payloads or grants."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat

from warpbeam.contracts import identity, unique_keys

APP_ID = 0x57424D47
VERSION = 1
CAPABILITIES = {"warpbeam": {"review", "history", "backup_all"}, "file": {"observe", "analyze"},
                "sqlite": {"observe", "analyze"}}
ROLES = {"live", "development", "backup", "archive", "derived", "unknown"}

SCHEMA = """
CREATE TABLE binding(
    id TEXT PRIMARY KEY, source TEXT NOT NULL, epoch INTEGER NOT NULL,
    host TEXT NOT NULL, role TEXT NOT NULL, kind TEXT NOT NULL, scope TEXT NOT NULL,
    capabilities TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','active','frozen')),
    physical TEXT, proof TEXT, created TEXT NOT NULL, UNIQUE(source,epoch));
CREATE UNIQUE INDEX current_source ON binding(source) WHERE state != 'frozen';
CREATE UNIQUE INDEX current_file ON binding(physical) WHERE state='active';
CREATE TABLE alias(binding TEXT REFERENCES binding(id), name TEXT, PRIMARY KEY(binding,name));
CREATE TABLE observation(
    seq INTEGER PRIMARY KEY, binding TEXT NOT NULL REFERENCES binding(id),
    seen TEXT NOT NULL, coverage TEXT NOT NULL, reason TEXT, size INTEGER, fingerprint TEXT);
CREATE INDEX scans ON observation(binding,seq);
CREATE TABLE revision(
    id INTEGER PRIMARY KEY, binding TEXT NOT NULL REFERENCES binding(id), domain TEXT NOT NULL,
    doc TEXT NOT NULL, number INTEGER NOT NULL, digest TEXT NOT NULL, operation TEXT NOT NULL,
    UNIQUE(binding,domain,doc,number));
CREATE TABLE output(
    id INTEGER PRIMARY KEY, binding TEXT NOT NULL REFERENCES binding(id), run TEXT NOT NULL,
    name TEXT NOT NULL, number INTEGER NOT NULL, digest TEXT NOT NULL, transform TEXT NOT NULL,
    created TEXT NOT NULL, UNIQUE(binding,run), UNIQUE(binding,name,number));
CREATE TABLE use_edge(
    output INTEGER REFERENCES output(id), ordinal INTEGER, input INTEGER NOT NULL REFERENCES revision(id),
    locator TEXT NOT NULL, quote_digest TEXT, extraction TEXT NOT NULL, PRIMARY KEY(output,ordinal));
CREATE INDEX downstream ON use_edge(input,output);
CREATE INDEX recipes ON use_edge(extraction,output);
CREATE INDEX transforms ON output(binding,transform);
CREATE TABLE feed(
    binding TEXT PRIMARY KEY REFERENCES binding(id), stream TEXT NOT NULL,
    applied INTEGER NOT NULL, observed INTEGER NOT NULL);
CREATE TABLE receipt(
    binding TEXT REFERENCES feed(binding), position INTEGER, event TEXT NOT NULL,
    fingerprint TEXT NOT NULL, revision INTEGER REFERENCES revision(id),
    PRIMARY KEY(binding,position), UNIQUE(binding,event));
CREATE TABLE outbox(
    output INTEGER REFERENCES output(id), change INTEGER REFERENCES revision(id), acknowledged TEXT,
    PRIMARY KEY(output,change));
"""


class CatalogError(ValueError):
    """Short stable codes without source details."""


def require(condition, code):
    if not condition:
        raise CatalogError(code)


def read_plan(path, limit=65536, code="invalid_plan"):
    with path.open("rb") as file:
        raw = file.read(limit + 1)
    require(len(raw) <= limit, code)
    return json.loads(raw, object_pairs_hook=unique_keys)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Target:
    """Trusted owner input. instance is an independent, non-secret deployment label."""
    path: Path
    instance: str

    def __post_init__(self):
        object.__setattr__(self, "path", Path(self.path).absolute())

    def file(self, kind):
        path = Path(self.path)
        return path / "sources.sqlite" if kind == "warpbeam" else path

    def keys(self, binding):
        path = self.file(binding["kind"])
        try:
            st = path.stat()
            if not stat.S_ISREG(st.st_mode) or not st.st_ino or path.is_symlink():
                raise CatalogError("unavailable")
            physical = fingerprint([os.name, st.st_dev, st.st_ino])
            # A hard link in a different directory need not share the same WAL.
            location = os.path.normcase(str(path.resolve(strict=True)))
            proof = fingerprint([binding["host"], identity(self.instance), location,
                                 getattr(st, "st_birthtime_ns", None)])
            return physical, proof
        except OSError:
            raise CatalogError("unavailable") from None


class Catalog:
    def __init__(self, path):
        self.path = Path(path).absolute()

    @classmethod
    def create(cls, path):
        catalog = cls(path)
        # Never initialize a caller's existing DB, even an empty one.
        os.close(os.open(catalog.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(catalog.path)) as db:
            db.executescript(f"BEGIN IMMEDIATE; PRAGMA application_id={APP_ID};"
                             f"PRAGMA user_version={VERSION};" + SCHEMA + "COMMIT;")
        return catalog

    @contextmanager
    def _db(self, *, write=False, timeout=2):
        if self.path.is_symlink() or not self.path.is_file():
            raise CatalogError("invalid_catalog")
        # Reject an accidental source path before SQLite can open its WAL or SHM.
        with self.path.open("rb") as file:
            header = file.read(72)
        if header[:16] != b"SQLite format 3\x00" or int.from_bytes(header[68:72], "big") != APP_ID:
            raise CatalogError("unsupported_catalog")
        uri = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=timeout)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            if (db.execute("PRAGMA application_id").fetchone()[0] != APP_ID
                    or db.execute("PRAGMA user_version").fetchone()[0] != VERSION):
                raise CatalogError("unsupported_catalog")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def register(self, source, *, host, role, kind, scope, capabilities):
        """Metadata only. No source path or token is needed at registration."""
        for value in (source, host, scope):
            identity(value)
        caps = sorted(set(capabilities))
        if (kind not in CAPABILITIES or role not in ROLES or not caps
                or ("analyze" in caps and role != "backup")
                or not set(caps) <= CAPABILITIES[kind]):
            raise CatalogError("invalid_registration")
        with self._db(write=True) as db:
            if db.execute("SELECT 1 FROM binding WHERE source=? AND state!='frozen'", (source,)).fetchone():
                raise CatalogError("binding_exists")
            epoch = db.execute("SELECT coalesce(max(epoch),0)+1 FROM binding WHERE source=?",
                               (source,)).fetchone()[0]
            key = secrets.token_hex(16)
            db.execute("""INSERT INTO binding(id,source,epoch,host,role,kind,scope,capabilities,state,created)
                          VALUES(?,?,?,?,?,?,?,?,'pending',?)""",
                       (key, source, epoch, host, role, kind, scope, json.dumps(caps), now()))
        return self.describe(key)

    @staticmethod
    def _row(db, key):
        row = db.execute("SELECT * FROM binding WHERE id=?", (key,)).fetchone()
        if not row:
            raise CatalogError("unavailable")
        return row

    def describe(self, key):
        with self._db() as db:
            data = dict(self._row(db, key))
            del data["physical"], data["proof"]
            data["capabilities"] = json.loads(data["capabilities"])
            data["aliases"] = [r[0] for r in db.execute(
                "SELECT name FROM alias WHERE binding=? ORDER BY name", (key,))]
            return data

    def claim(self, key, target, *, alias=None):
        """Explicit owner action. Retrying cannot silently move a binding."""
        record = self.describe(key)
        if record["role"] == "unknown" or record["state"] == "frozen":
            raise CatalogError("claim_denied")
        physical, proof = target.keys(record)
        if target.file(record["kind"]).samefile(self.path):
            raise CatalogError("claim_denied")
        with self._db(write=True) as db:
            row = self._row(db, key)
            if row["state"] == "pending":
                if db.execute("SELECT 1 FROM binding WHERE physical=? AND state='active'",
                              (physical,)).fetchone():
                    raise CatalogError("already_claimed")
                db.execute("UPDATE binding SET physical=?,proof=?,state='active' WHERE id=?",
                           (physical, proof, key))
            elif row["state"] != "active" or (physical, proof) != (row["physical"], row["proof"]):
                raise CatalogError("identity_changed")
            if alias is not None:
                db.execute("INSERT OR IGNORE INTO alias VALUES(?,?)", (key, identity(alias)))
        return self.describe(key)

    def recheck(self, key, target):
        """Owner verification. A failed identity check requires a fresh epoch."""
        with self._db(write=True) as db:
            row = self._row(db, key)
            if row["state"] != "active":
                raise CatalogError("unavailable")
            if target.keys(row) != (row["physical"], row["proof"]):
                db.execute("UPDATE binding SET state='frozen' WHERE id=?", (key,))
                return {"state": "frozen", "reason": "identity_changed"}
        return {"state": "active"}

    def freeze(self, key):
        with self._db(write=True) as db:
            self._row(db, key)
            db.execute("UPDATE binding SET state='frozen' WHERE id=?", (key,))

    def _checked(self, db, key, target, capability):
        row = self._row(db, key)
        if row["state"] != "active" or capability not in json.loads(row["capabilities"]):
            raise CatalogError("unavailable")
        if target.keys(row) != (row["physical"], row["proof"]):
            raise CatalogError("identity_changed")
        return row

    def check(self, key, target, capability):
        with self._db() as db:
            row = self._checked(db, key, target, capability)
            return {name: row[name] for name in ("source", "epoch", "scope", "kind")}

    @staticmethod
    def _revision(db, key, domain, doc, number, digest, operation):
        row = db.execute("""SELECT * FROM revision
                            WHERE binding=? AND domain=? AND doc=? AND number=?""",
                         (key, domain, doc, number)).fetchone()
        if row:
            if (row["digest"], row["operation"]) != (digest, operation):
                raise CatalogError("revision_conflict")
            return row["id"]
        rev = db.execute("""INSERT INTO revision(binding,domain,doc,number,digest,operation)
                            VALUES(?,?,?,?,?,?)""",
                         (key, domain, doc, number, digest, operation)).lastrowid
        db.execute("""INSERT OR IGNORE INTO outbox(output,change)
                      SELECT e.output,? FROM use_edge e JOIN revision v ON v.id=e.input
                      WHERE v.binding=? AND v.domain=? AND v.doc=? AND v.number<?""",
                   (rev, key, domain, doc, number))
        return rev

    def affected(self, key, *, doc=None, revision=None, extraction=None, transform=None):
        """Owner-only candidate list. This is not a reader view or a delivery grant."""
        if not (doc or extraction or transform) or (revision is not None and not doc):
            raise CatalogError("missing_filter")
        where, args = ["o.binding=?"], [key]
        for column, value in (("r.doc", doc), ("r.number", revision), ("e.extraction", extraction),
                              ("o.transform", transform)):
            if value is not None:
                where.append(column + "=?")
                args.append(value)
        with self._db() as db:
            require(self._row(db, key)["state"] == "active", "unavailable")
            rows = db.execute("""SELECT DISTINCT o.run,o.name,o.number FROM output o
                                 JOIN use_edge e ON o.id=e.output JOIN revision r ON e.input=r.id
                                 WHERE """ + " AND ".join(where) + " ORDER BY o.run", args)
            return [dict(r) for r in rows]
