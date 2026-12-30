"""Per-item owner publication. The authoritative receipt commits with the head."""
from pathlib import Path
import json
import secrets
import time

from . import intake, intake_queue as queue
from .contracts import Event, SourceError, identity
from .store import SourceStore, apply_locked, file_domain, managed


def manage(home, domain, *, paused=False, new_only=False):
    identity(domain)
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if file_domain(db, domain):
            raise SourceError("domain_in_use")
        if new_only:
            if managed(db, domain):
                return dict(domain=domain, status="managed")
            if db.execute("SELECT 1 FROM heads WHERE source_id=?", (domain,)).fetchone():
                raise SourceError("unmanaged_domain")
        if paused and not managed(db, domain):
            raise SourceError("missing")
        db.execute("CREATE TABLE IF NOT EXISTS import_domains(domain TEXT PRIMARY KEY, epoch TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS import_permit(event TEXT PRIMARY KEY)")
        db.execute("""CREATE TABLE IF NOT EXISTS import_bindings(
            domain TEXT, doc TEXT, record TEXT, PRIMARY KEY(domain,doc))""")
        db.execute("""CREATE TABLE IF NOT EXISTS import_receipts(
            id TEXT PRIMARY KEY, plan TEXT, result TEXT, binding TEXT)""")
        # Keep older writers from silently replacing a protected head.
        for operation in ("INSERT", "UPDATE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS import_guard_{operation}
                BEFORE {operation} ON heads
                WHEN EXISTS(SELECT 1 FROM import_domains WHERE domain=NEW.source_id)
                AND NOT EXISTS(SELECT 1 FROM import_permit WHERE event=NEW.event)
                BEGIN SELECT RAISE(ABORT,'managed_domain'); END""")
        epoch = None if paused else secrets.token_hex(16)
        db.execute("INSERT OR REPLACE INTO import_domains VALUES(?,?)", (domain, epoch))
    return dict(domain=domain, status="paused" if paused else "managed")


def withdraw(home, domain, key):
    identity(domain)
    identity(key)
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        old = intake.head(db, domain, key)
        if not old or old["operation"] != "upsert":
            raise SourceError("missing")
        report = dict(domain=domain, doc_id=key, operation="withdraw", status="ready",
                      sha256=old["sha256"], media_type=old["media_type"], policy=intake.POLICY,
                      **intake.baseline(db, domain, key))
    with queue.queue(home) as db:
        return queue._insert(db, secrets.token_hex(16), intake.Candidate(Path("."), {}, b"", report))


def _receipt(db, key, plan=None):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='import_receipts'").fetchone():
        row = db.execute("SELECT plan,result FROM import_receipts WHERE id=?", (key,)).fetchone()
        if row:
            if plan is not None and plan != row[0]:
                raise SourceError("conflict")
            return json.loads(row[1])
    return None


def receipt(home, key):
    with SourceStore(home, readonly=True).connect() as db:
        result = _receipt(db, key)
        if not result:
            raise SourceError("missing")
        return result


def _prepare(home, row, report, *, runs=None):
    if report["status"] != "ready" or report["policy"] != intake.POLICY:
        raise SourceError("not_ready")
    if report["operation"] == "withdraw":
        return None, None
    data = row["body"]
    if not row["path"]:
        raise SourceError("reattach_required")
    path = Path(row["path"])
    meta = json.loads(row["metadata"])
    if report.get("inbox"):
        from . import vault
        # A pending plan may predate the binding or have been reattached.
        resolved = path.resolve()
        if not intake.matches_file(resolved, meta["file"]):
            raise SourceError("conflict")
        root = resolved.parents[len(Path(meta["file"]).parts)-1]
        if not vault.inbox_bound(home, report["domain"], root):
            raise SourceError("explicit_directory_required")
    if data is None or data != intake.read_file(path) or intake.sha(data) != report["sha256"]:
        raise SourceError("attachment_changed")
    inspected = {"runs": runs}
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        fresh = intake.candidate(db, report["domain"], report["kind"], path, meta, data,
                                 inspection=inspected, inbox=report.get("inbox", False))
        passages = inspected.get("passages")
    # Batch-wide similarity hints are advisory, never an authorization decision.
    if any(fresh.report.get(k) != v for k, v in report.items() if k != "warnings"):
        raise SourceError("conflict")
    record = dict(metadata=meta, kind=report["kind"], projection=report["projection"],
                  policy=report["policy"])
    if "quality" in fresh.report:
        record["quality"] = fresh.report["quality"]
    return passages, intake.canonical(record)


def _commit(home, row, *, attach=None, runs=None):
    key, plan = row["id"], row["plan"]
    report = json.loads(row["report"])
    if queue.fingerprint(key, report) != plan:
        raise SourceError("conflict")
    domain, doc = report["domain"], report["doc_id"]
    with SourceStore(home, readonly=True).connect() as db:
        prior = _receipt(db, key, plan)
        if prior:
            return prior
        if not report["epoch"]:
            raise SourceError("inactive_plan")
    passages, binding = _prepare(home, row, report, runs=runs)
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        current = intake.baseline(db, domain, doc)
        duplicate = report["operation"] == "duplicate"
        if duplicate:
            current.pop("impact")
        if any(report[k] != v for k, v in current.items()):
            raise SourceError("conflict")
        if binding and not duplicate:
            # An inbox move changes neither the document revision nor its bytes.
            intake.check_location(db, domain, doc, json.loads(row["metadata"])["file"],
                                  inbox_sha=report["sha256"] if report.get("inbox") else None)
        revision = report["base"] + (0 if duplicate else 1)
        if not duplicate:
            op = "withdraw" if report["operation"] == "withdraw" else "upsert"
            event = Event("source/1", domain, doc, op, revision,
                          report["media_type"], report["sha256"])
            db.execute("INSERT INTO import_permit VALUES(?)", (event.canonical(),))
            apply_locked(db, event, lambda: row["body"], prepared=passages)
            db.execute("DELETE FROM import_permit WHERE event=?", (event.canonical(),))
            if binding:
                db.execute("INSERT OR REPLACE INTO import_bindings VALUES(?,?,?)",
                           (domain, doc, binding))
        result = dict(schema="receipt/1", id=key, plan=plan, domain=domain, doc_id=doc,
                      revision=revision, operation=report["operation"], sha256=report["sha256"],
                      impact=report["impact"], committed=int(time.time()))
        db.execute("INSERT INTO import_receipts VALUES(?,?,?,?)",
                   (key, plan, intake.canonical(result), binding))
        if attach is not None:
            attach(db, result)
        return result


def publish(home, key):
    # Serialize revocation/review in the staging DB through final publication.
    # A crash between commits is recovered from the durable receipt by intent ID.
    with queue.queue(home) as db:
        row = queue._item(db, key)
        if row["state"] == "published":
            return receipt(home, key)
        if row["state"] != "approved":
            raise SourceError("not_approved")
        result = _commit(home, row)
        queue._event(db, key, "published")
        db.execute("UPDATE candidates SET body=NULL,path=NULL,metadata=NULL WHERE id=?", (key,))
        return result


def batch(home, keys):
    items = []
    for key in keys:
        try:
            items.append(publish(home, key))
        except SourceError as error:
            items.append(dict(id=key, error=str(error)))
        except OSError:
            items.append(dict(id=key, error="unreadable_file"))
    return dict(schema="publication/1", items=items, failed=sum("error" in r for r in items))
