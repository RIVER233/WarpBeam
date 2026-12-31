"""Local owner import preflight. No persistent writes, no external lookups."""
from collections import Counter
import csv
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import unicodedata

from .contracts import SourceError, identity
from .ingestion import extract
from .store import MAX_BYTES, SourceStore

FIELDS = {"record_key", "file", "title", "doi", "authors", "year", "edition", "rights", "study"}
DOI = re.compile(r"10\.\d{4,9}/[-._;()/a-z0-9:+]+", re.I)
POLICY = "local/2"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def read_file(path, maximum=MAX_BYTES):
    # Inputs are explicitly selected local files in trusted, stable directories.
    if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
        raise SourceError("invalid_file")
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise SourceError("object_too_large")
    return data


def disk_name(path):
    # Keep the original path for read_file's checks, but use the spelling
    # that inbox enumeration will see for a Windows case alias.
    if os.name == "nt":
        try:
            name = path.resolve(strict=True).name
            if Path(name) == Path(path.name):
                return name
        except (OSError, RuntimeError):
            pass
    return path.name


def records(files, catalog, key):
    if not 1 <= len(files) <= 100 or (key and (catalog or len(files) != 1)):
        raise SourceError("invalid_batch")
    selected = {}
    for path in files:
        name = path.name if catalog else disk_name(path)
        if not path.name or name in selected or "\\" in path.name:
            raise SourceError("ambiguous_file")
        selected[name] = path.absolute()
    if catalog:
        try:
            text = read_file(catalog, 1024 * 1024).decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
            fields = reader.fieldnames or []
            if (not {"record_key", "file"} <= set(fields) <= FIELDS
                    or len(set(fields)) != len(fields) or "\x00" in text):
                raise SourceError("invalid_catalog")
            rows = list(reader)
        except (csv.Error, UnicodeError):
            raise SourceError("invalid_catalog") from None
        if (len(rows) != len(files) or any(None in row or None in row.values() for row in rows)
                or {row["file"] for row in rows} != set(selected)):
            raise SourceError("invalid_mapping")
    else:
        rows = [dict(file=name, record_key=key or "file-" + sha(name.encode())[:24])
                for name in selected]
    if len({row["record_key"] for row in rows}) != len(rows):
        raise SourceError("duplicate_key")
    result = []
    for row in rows:
        path = selected[row["file"]]
        result.append((path, dict(row, file=disk_name(path)) if catalog else row))
    return result


@dataclass
class Candidate:
    path: Path
    metadata: dict
    payload: bytes
    report: dict


def pdf_title(data):
    # Optional dependency, only reached after the PDF passed text extraction.
    try:
        from pypdf import PdfReader
        title = (PdfReader(io.BytesIO(data)).metadata or {}).get("/Title")
        return normalize(title) if isinstance(title, str) else ""
    except Exception:
        return ""


def _pdf_header_title(data, title, header):
    """Match whole first-page lines before paragraph extraction flattens them."""
    from .ingestion import pages
    if not title or title not in normalize(header):
        return False
    try:
        _, raw = next(iter(pages("application/pdf", data)))
    except (SourceError, StopIteration):
        return False
    lines = [normalize(s) for s in raw[:1200].splitlines() if s.strip()]
    if lines and re.fullmatch(r"arxiv:\d{4}\.\d{4,5}(?:v\d+)? \[[a-z.-]+\] \d{1,2} [a-z]{3} \d{4}", lines[0]):
        lines = lines[1:]
    return any(title == " ".join(lines[:n]) for n in range(1, min(len(lines), 4) + 1))


def projection_digest(passages):
    return sha("".join(p.chunk_id for p in passages).encode())


def assess(media, data, meta, kind, report, passages=None):
    if passages is None:
        passages = extract(media, data)
    report["projection"] = projection_digest(passages)
    report["passages"] = len(passages)
    header = "\n".join(p.text for p in passages if p.page in (None, 1))[:1200]
    header = re.split(r"(?im)^\s*(?:abstract|摘要|references|参考文献)\b", header)[0]
    lines = [normalize(s) for s in header.splitlines() if s.strip()]
    titles = [s for s in lines if re.match(r"^(title|题名)\s*:", s)]
    first = re.sub(r"^(title|题名)\s*:\s*", "", lines[0]) if lines else ""
    title = normalize(meta.get("title", ""))
    doi = re.sub(r"^(?:https?://(?:dx\.)?doi.org/|doi:\s*)", "", normalize(meta.get("doi", "")))
    header = re.sub(r"(10\.\d{4,9}/)\s+", r"\1", header)
    found = {s.rstrip(".,;").lower() for s in DOI.findall(header)}
    if kind == "paper" and len(found) == 1:
        report["header_doi"] = next(iter(found))
    source = "first_line"
    if media == "application/pdf":
        embedded = pdf_title(data)
        # Publisher banners and citation blocks often precede the actual title.
        # Require a second anchor in the body before trusting the metadata.
        tokens = embedded.split()
        if tokens and re.search(r"(?<!\w)" + r"\s+".join(map(re.escape, tokens))
                                + r"(?!\w)", normalize(header)):
            first = embedded
            source = "pdf_title_in_header"
        elif embedded:
            source = "unconfirmed_pdf_title"
        elif title != first and _pdf_header_title(data, title, header):
            first = title
            source = "pdf_header_lines"
    report["title_source"] = source
    report["checks"] = {"title": "absent" if not title else "match" if title == first else "unmatched",
                        "doi": "absent" if not doi else "match" if doi in found else "unmatched",
                        "header_dois": len(found)}
    hard, uncertain = [], []
    if source == "unconfirmed_pdf_title":
        if kind == "note":
            report.setdefault("warnings", []).append("unconfirmed_pdf_title")
        else:
            uncertain.append("unconfirmed_pdf_title")
    if title and first and title != first:
        hard.append("title_conflict")
    if doi and (not DOI.fullmatch(doi) or (found and doi not in found)):
        hard.append("doi_conflict")
    if doi and not found:
        uncertain.append("doi_not_in_header")
    if len(found) > 1 or len(titles) > 1 or (titles and titles[0] != lines[0]):
        uncertain.append("ambiguous_header")
    if kind == "paper" and not (title and first):
        uncertain.append("title_required")
    if media == "application/pdf" and not lines:
        if kind == "note":
            report.setdefault("warnings", []).append("missing_first_page")
        else:
            uncertain.append("missing_first_page")
    if hard:
        return "blocked", hard + uncertain, "replace_file_or_correct_record"
    if uncertain:
        return "review", uncertain, "check_header_and_supply_metadata"
    return "ready", [], "inspect_then_approve"


def head(db, domain, key):
    row = db.execute("SELECT event FROM heads WHERE source_id=? AND doc_id=?", (domain, key)).fetchone()
    return json.loads(row[0]) if row else None


def baseline(db, domain, key):
    old = head(db, domain, key)
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    epoch = None
    if "import_domains" in tables:
        row = db.execute("SELECT epoch FROM import_domains WHERE domain=?", (domain,)).fetchone()
        epoch = row[0] if row else None
    impact = {"links": 0, "notes": 0}
    if old and old["operation"] == "upsert" and "graph_links" in tables:
        prefix = f"wb1:{domain}:{key}:{old['revision']}:"
        match = "instr(source,?)=1 OR instr(target,?)=1"
        args = (domain, prefix, prefix)
        if "graph_inputs" in tables:
            match += " OR id IN (SELECT link FROM graph_inputs WHERE instr(ref,?)=1 OR instr(ref,?)=1)"
            args += (prefix, f"anchor/1:{domain}:{key}:{old['revision']}:")
        query = "SELECT id FROM graph_links WHERE domain=? AND (" + match + ")"
        impact["links"] = db.execute("SELECT count(*) FROM (" + query + ")", args).fetchone()[0]
        if "graph_notes" in tables:
            impact["notes"] = db.execute(
                "SELECT count(DISTINCT note) FROM graph_notes WHERE link IN (" + query + ")",
                args).fetchone()[0]
    return dict(base=old["revision"] if old else 0, epoch=epoch, impact=impact,
                base_sha256=sha(canonical(old).encode()))


def binding(db, domain, key):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='import_bindings'").fetchone():
        row = db.execute("SELECT record FROM import_bindings WHERE domain=? AND doc=?",
                         (domain, key)).fetchone()
        if row:
            return json.loads(row[0])
    return None


def location(db, domain, doc):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='source_locations'").fetchone():
        return None
    row = db.execute("SELECT path FROM source_locations WHERE domain=? AND doc=?",
                     (domain, doc)).fetchone()
    return row[0] if row else ""


def _check_origin(current, previous, name):
    # An identical first move may already have committed.
    if (previous or current) and current != (previous or name):
        raise SourceError("conflict")


def check_moves(db, domain, moves, active, paths):
    """Revalidate the entire batch against one live scan under BEGIN IMMEDIATE."""
    # For one file the point lookups and SQL existence checks avoid sending
    # every live document through Python.
    if len(moves) == 1:
        doc, name = next(iter(moves.items()))
        if head(db, domain, doc) != active[doc]:
            raise SourceError("conflict")
        return check_location(db, domain, doc, name, previous=paths.get(doc),
                              inbox_sha=active[doc]["sha256"])

    targets = {name: doc for doc, name in moves.items()}
    digests = {active[doc]["sha256"]: doc for doc in moves}
    if len(targets) != len(moves) or len(digests) != len(moves):
        raise SourceError("conflict")
    # Map requests, not existing owners. Even one extra live owner conflicts.
    remaining = set(moves)
    for doc, raw, path, name, digest in db.execute("""
            SELECT h.doc_id, h.event, l.path,
                   coalesce(l.path, json_extract(b.record,'$.metadata.file')),
                   json_extract(h.event,'$.sha256')
            FROM heads h
            LEFT JOIN source_locations l ON l.domain=h.source_id AND l.doc=h.doc_id
            LEFT JOIN import_bindings b ON b.domain=h.source_id AND b.doc=h.doc_id
            WHERE h.source_id=? AND h.payload IS NOT NULL""", (domain,)):
        if (name in targets and targets[name] != doc) or (digest in digests and digests[digest] != doc):
            raise SourceError("conflict")
        if doc in moves:
            if json.loads(raw) != active[doc]:
                raise SourceError("conflict")
            _check_origin(path, paths.get(doc), moves[doc])
            remaining.remove(doc)
    if remaining:
        raise SourceError("conflict")


def check_location(db, domain, doc, name, *, previous=None, inbox_sha=None):
    """Check both ends of an inbox move under the source writer lock."""
    current = location(db, domain, doc)
    _check_origin(current, previous, name)
    if current is not None and db.execute("""SELECT 1 FROM source_locations l JOIN heads h
                     ON h.source_id=l.domain AND h.doc_id=l.doc
                     WHERE l.domain=? AND l.path=? AND l.doc<>? AND h.payload IS NOT NULL""",
                  (domain, name, doc)).fetchone():
        raise SourceError("conflict")
    # Scans fall back to the original binding when there is no move. A CLI
    # import can claim a pending inbox path without changing this doc's head.
    if inbox_sha or doc == "file-" + sha(name.encode())[:24]:
        unmoved = "" if current is None else """AND NOT EXISTS (
            SELECT 1 FROM source_locations l WHERE l.domain=b.domain AND l.doc=b.doc)"""
        if db.execute(f"""SELECT 1 FROM import_bindings b JOIN heads h
                          ON h.source_id=b.domain AND h.doc_id=b.doc
                          WHERE b.domain=? AND b.doc<>? AND h.payload IS NOT NULL
                          AND json_extract(b.record,'$.metadata.file')=? {unmoved}""",
                      (domain, doc, name)).fetchone():
            raise SourceError("conflict")
    # A rescan would now see a move or an ambiguity, even when a CLI import
    # recorded only the basename. Keep explicit owner imports independent.
    if inbox_sha and db.execute("""SELECT 1 FROM heads WHERE source_id=? AND doc_id<>?
                      AND payload IS NOT NULL AND json_extract(event,'$.sha256')=?""",
                      (domain, doc, inbox_sha)).fetchone():
        raise SourceError("conflict")


def matches_file(path, name):
    """Compare complete components using the host's path case rules."""
    relative = Path(name)
    return Path(*path.absolute().parts[-len(relative.parts):]) == relative


def candidate(db, domain, kind, path, meta, data, *, passages=None, inspection=None, inbox=False):
    key = identity(meta["record_key"])
    old = head(db, domain, key)
    previous = binding(db, domain, key)
    # The owner CLI supplies a basename. Pin the confirmed relative path only
    # when the selected file actually includes all its directory components.
    if old and Path(meta.get("file", "")) == Path(path.name):
        moved = location(db, domain, key) or (previous or {}).get("metadata", {}).get("file")
        if moved and matches_file(path, moved):
            meta = dict(meta, file=moved)
    media = {
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".markdown": "text/markdown",
        ".pdf": "application/pdf",
    }.get(path.suffix.lower())
    report = dict(domain=domain, doc_id=key, kind=kind, policy=POLICY, sha256=sha(data),
                  media_type=media, **baseline(db, domain, key),
                  operation="create" if not old else "restore" if old["operation"] == "withdraw" else "update",
                  metadata_sha256=sha(canonical(meta).encode()), warnings=[])
    if inbox:
        report["inbox"] = True
    try:
        if not media:
            raise SourceError("unsupported_media")
        if data.startswith(b"%PDF-") != (media == "application/pdf"):
            raise SourceError("format_mismatch")
        if media == "application/pdf" and passages is None:
            from .document_quality import inspect_pdf
            passages, quality = inspect_pdf(data, runs=(inspection or {}).get("runs"),
                                            strict=inspection is None)
            report["quality"] = quality
            report["warnings"].extend(sorted({flag for page in quality["pages"] for flag in page["flags"]}))
        if inspection is not None:
            if passages is None:
                passages = extract(media, data)
            inspection["passages"] = passages
        status, reasons, advice = assess(media, data, meta, kind, report, passages)
    except SourceError as exc:
        status, reasons, advice = "blocked", [str(exc)], "provide_readable_text_or_correct_format"
    if old and old["operation"] == "upsert" and report["sha256"] == old["sha256"]:
        report["warnings"].append("same_bytes")
    if previous and previous["kind"] != kind:
        status, reasons, advice = "blocked", ["kind_changed"], "split_record"
    if previous and kind == "paper":
        for field in ("title", "doi"):
            was = normalize(previous["metadata"].get(field, ""))
            now = normalize(meta.get(field, ""))
            if was and was != now:
                status, reasons, advice = "blocked", ["identity_changed"], "split_record"
    if (status == "ready" and previous and old and old["operation"] == "upsert"
            and old["sha256"] == report["sha256"]
            and previous["projection"] == report["projection"]
            and previous["policy"] == POLICY
            and old["media_type"] == media
            and dict(previous["metadata"], file=meta.get("file")) == meta):
        report.update(operation="duplicate", impact={"links": 0, "notes": 0})
        advice = "reuse_current_revision"
    if not report["epoch"]:
        report["warnings"].append("publication_inactive")
    report.update(status=status, reasons=reasons, next=advice)
    return Candidate(path, meta, data, report)


def prepare(home, domain, files, catalog=None, kind="paper", key=None):
    identity(domain)
    if kind not in ("paper", "note"):
        raise SourceError("invalid_kind")
    items = []
    size = 0
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        for path, meta in records(files, catalog, key):
            try:
                data = read_file(path)
            except (OSError, SourceError) as exc:
                item = candidate(db, domain, kind, path, meta, b"")
                reason = str(exc) if isinstance(exc, SourceError) else "unreadable_file"
                item.report.update(status="blocked", reasons=[reason], next="replace_file")
            else:
                size += len(data)
                if size > 128 * 1024 * 1024:
                    raise SourceError("batch_too_large")
                item = candidate(db, domain, kind, path, meta, data)
            items.append(item)
    for field, warning in (("title", "shared_title"), ("study", "shared_study")):
        values = [normalize(item.metadata.get(field, "")) for item in items]
        counts = Counter(values)
        for item, value in zip(items, values):
            if value and counts[value] > 1:
                item.report["warnings"].append(warning)
    return items


def preview(*args, **kwargs):
    rows = [item.report for item in prepare(*args, **kwargs)]
    return dict(schema="preflight/1", items=rows, counts=dict(Counter(r["status"] for r in rows)))


def add_commands(commands):
    root = commands.add_parser("import", help="owner-only local document intake")
    actions = root.add_subparsers(dest="action", required=True)
    for name in ("preview", "stage"):
        cmd = actions.add_parser(name)
        cmd.add_argument("files", type=Path, nargs="+")
        cmd.add_argument("--domain", required=True)
        cmd.add_argument("--catalog", type=Path)
        cmd.add_argument("--kind", choices=["paper", "note"], default="paper")
        cmd.add_argument("--key", help="stable ID for one file without a CSV")
    for name in ("manage", "pause", "withdraw"):
        cmd = actions.add_parser(name)
        cmd.add_argument("--domain", required=True)
        if name == "withdraw":
            cmd.add_argument("--key", required=True)
    actions.add_parser("publish").add_argument("ids", nargs="+")
    actions.add_parser("receipt").add_argument("id")
    actions.add_parser("list").add_argument("--batch")
    actions.add_parser("inspect").add_argument("id")
    for name in ("approve", "defer", "revise", "discard"):
        cmd = actions.add_parser(name)
        cmd.add_argument("id")
        cmd.add_argument("--plan", required=True)
        cmd.add_argument("--reason", required=name == "revise", default="")
        if name == "revise":
            cmd.add_argument("--file", type=Path)
            cmd.add_argument("--title")
            cmd.add_argument("--doi")
            cmd.add_argument("--split", metavar="NEW_ID")


def dispatch(home, args):
    from . import intake_queue as queue
    from . import publication
    action = args.action
    if action in ("manage", "pause"):
        return publication.manage(home, args.domain, paused=action == "pause")
    if action == "withdraw":
        return publication.withdraw(home, args.domain, args.key)
    if action == "receipt":
        return publication.receipt(home, args.id)
    if action == "publish":
        return publication.batch(home, args.ids)
    if action in ("preview", "stage"):
        fn = preview if action == "preview" else queue.stage
        return fn(home, args.domain, args.files, args.catalog, args.kind, args.key)
    if action == "list":
        return queue.listing(home, args.batch)
    if action == "inspect":
        return queue.inspect(home, args.id)
    if action == "revise":
        return queue.revise(home, args.id, args.plan, file=args.file, title=args.title,
                            doi=args.doi, split=args.split, reason=args.reason)
    return queue.decide(home, args.id, action, args.plan, args.reason)
