"""Owner file intake. Input paths are controlled by the local owner."""
import base64
import json
from pathlib import Path
import secrets

from . import intake, publication
from .contracts import SourceError
from .store import SourceStore, MAX_BYTES, managed


def check_domain(home, domain):
    with SourceStore(home, readonly=True).connect() as db:
        if managed(db, domain):
            if not intake.baseline(db, domain, "probe")["epoch"]:
                raise SourceError("paused")
            return
        if db.execute("SELECT 1 FROM heads WHERE source_id=?", (domain,)).fetchone():
            raise SourceError("unmanaged_domain")


SUPPORTED_SUFFIXES = (".txt", ".md", ".markdown", ".pdf")


class Inbox:
    def __init__(self, home, domain, folder, scratch):
        self.home, self.domain = home, domain
        self.folder, self.scratch = folder, scratch
        self.pending = {}
        self.confirmed_runs = None

    def files(self):
        if not self.folder or not self.folder.is_dir():
            raise SourceError("missing_folder")
        root = self.folder.resolve()
        for path in sorted(root.rglob("*")):
            if (path.suffix.lower() not in SUPPORTED_SUFFIXES or not path.is_file()
                    or path.is_symlink() or not path.resolve().is_relative_to(root)
                    or path.resolve().is_relative_to(self.home.resolve())):
                continue
            relative = path.relative_to(root)
            if any(part.startswith(".") for part in relative.parts):
                continue
            yield path, relative.as_posix()

    def upload(self, name, content):
        if (not isinstance(name, str) or not name or len(name) > 255
                or any(ch in name for ch in ("/", "\\", "\0")) or not isinstance(content, str)):
            raise SourceError("invalid_file")
        suffix = Path(name).suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            raise SourceError("unsupported_media")
        data = base64.b64decode(content, validate=True)
        if len(data) > MAX_BYTES:
            raise SourceError("object_too_large")
        path = self.scratch / (secrets.token_hex(16) + suffix)
        path.write_bytes(data)
        return self.preview([(path, name)])

    def preview(self, files):
        check_domain(self.home, self.domain)
        results = []
        with SourceStore(self.home, readonly=True).connect() as db:
            db.execute("BEGIN")
            known = {}
            for doc, raw in db.execute("SELECT doc_id,event FROM heads WHERE source_id=? AND payload IS NOT NULL",
                                       (self.domain,)):
                known.setdefault(json.loads(raw)["sha256"], []).append(doc)
            for path, name in files:
                try:
                    raw = intake.read_file(path)
                    doc = "file-" + intake.sha(name.encode())[:24]
                    meta = {"record_key": doc, "file": name}
                    inspected = {}
                    candidate = intake.candidate(db, self.domain, "note", path, meta, raw, inspection=inspected)
                    report = candidate.report
                    matches = [d for d in known.get(report["sha256"], []) if d != doc]
                    if (report["media_type"] == "application/pdf" and report["operation"] == "create"
                            and len(matches) == 1 and intake.head(db,self.domain,matches[0])):
                        report.update(operation="duplicate", doc_id=matches[0])
                    known.setdefault(report["sha256"], []).append(doc)
                    ticket = secrets.token_hex(16)
                    if report["status"] == "ready" and report["operation"] != "duplicate":
                        self.pending[ticket] = (path, meta, report)
                    sample = ""
                    if report["status"] == "ready" and inspected["passages"]:
                        sample = inspected["passages"][0].text[:320]
                    results.append(dict(ticket=ticket, name=name, sample=sample, similar=matches,
                                        operation=report["operation"], status=report["status"],
                                        media_type=report.get("media_type"), passages=report.get("passages", 0),
                                        quality=report.get("quality"), base=report["base"], impact=report["impact"],
                                        reasons=report["reasons"], warnings=report.get("warnings", [])))
                except (OSError, SourceError) as exc:
                    results.append(dict(name=name, status="blocked",
                                        reasons=[str(exc) if isinstance(exc, SourceError) else "unreadable_file"]))
        return results

    def confirm(self, tickets):
        if not isinstance(tickets, list) or not 1 <= len(tickets) <= 100:
            raise SourceError("invalid_batch")
        results = []
        # Preserve the same locked baseline and attachment checks as CLI publication.
        # A confirmed local preview replaces the persistent CLI queue item.
        for ticket in tickets:
            self.confirmed_runs = None
            try:
                if ticket not in self.pending:
                    raise SourceError("expired_preview")
                path, meta, report = self.pending.pop(ticket)
                raw = intake.read_file(path)
                if intake.sha(raw) != report["sha256"]:
                    raise SourceError("attachment_changed")
                if not report["epoch"]:
                    publication.manage(self.home, self.domain, new_only=True)
                    with SourceStore(self.home, readonly=True).connect() as db:
                        epoch = intake.baseline(db, self.domain, report["doc_id"])["epoch"]
                    report = dict(report, epoch=epoch)
                row = dict(id=ticket, plan=publication.queue.fingerprint(ticket, report),
                           path=str(path), body=raw, metadata=intake.canonical(meta),
                           report=intake.canonical(report))
                # Only the confirmation pass can supply geometry for a repair.
                quality = report.get("quality", {})
                runs = {} if quality.get("ocr") and not any(
                    "parse_limit" in page["flags"] for page in quality["pages"]) else None
                result = publication._commit(self.home, row, runs=runs)
                if runs:
                    self.confirmed_runs = (result["doc_id"], result["revision"], result["sha256"], runs)
                results.append(dict(ticket=ticket, revision=result["revision"], doc_id=result["doc_id"]))
            except (OSError, SourceError) as exc:
                results.append(dict(ticket=ticket, error=str(exc) if isinstance(exc, SourceError) else "unreadable_file"))
        return results
