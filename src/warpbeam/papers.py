"""Owner-selected article bytes only. No client-controlled paths or external lookups."""
import base64
import json
import re

from . import intake
from .contracts import SourceError

LIMIT = 4 * 1024 * 1024
MEDIA = {"txt": "text/plain", "pdf": "application/pdf"}


def decode(upload):
    if (type(upload) is not dict or set(upload) != {"format", "body"}
            or type(upload["format"]) is not str or upload["format"] not in MEDIA
            or type(upload["body"]) is not str):
        raise SourceError("invalid_file")
    try:
        data = base64.b64decode(upload["body"], validate=True)
    except ValueError:
        raise SourceError("invalid_file") from None
    if not 0 < len(data) <= LIMIT:
        raise SourceError("invalid_file")
    if data.startswith(b"%PDF-") != (upload["format"] == "pdf"):
        raise SourceError("format_mismatch")
    return data


def header_dois(header):
    return {s.rstrip(".,;").lower() for s in intake.DOI.findall(header)}


def inspect(upload):
    data = decode(upload)
    chunks = intake.extract(MEDIA[upload["format"]], data)
    header = "".join(text for _, page, _, text in chunks.blocks if page in (1, None))[:1200]
    first = next((line.strip() for line in header.splitlines() if line.strip()), "")
    title = re.sub(r"^(title|题名)\s*[:：]\s*", "", first, flags=re.I)
    found = header_dois(header)
    return dict(title=title[:512], doi=next(iter(found)) if len(found) == 1 else "",
                passages=len(chunks), sha256=intake.sha(data),
                preview="".join(row[3] for row in chunks.blocks)[:32000])


def doi_key(value):
    return re.sub(r"^(?:https?://(?:dx\.)?doi.org/|doi:\s*)", "", intake.normalize(value))


def attach(db, study, row):
    meta = json.loads(row["metadata"])
    if "title" not in meta:
        return None
    db.execute("""CREATE TABLE IF NOT EXISTS lab_papers(
        study TEXT PRIMARY KEY, title TEXT UNIQUE, doi TEXT UNIQUE)""")
    doi = doi_key(meta.get("doi", "")) or json.loads(row["report"]).get("header_doi", "")
    if not db.execute("INSERT OR IGNORE INTO lab_papers VALUES(?,?,?)",
                      (study, intake.normalize(meta["title"]), doi or None)).rowcount:
        raise SourceError("same_study")
    return dict(title=meta["title"], doi=doi, sha256=intake.sha(row["body"]))


def citation(view, doc, item):
    snapshot = view.snapshot
    if not hasattr(snapshot, "has_bindings"):
        snapshot.has_bindings = bool(snapshot.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_bindings'").fetchone())
    if not snapshot.has_bindings:
        return
    row = snapshot.db.execute("SELECT record FROM import_bindings WHERE domain=? AND doc=?",
                              (view.domain, doc)).fetchone()
    binding = json.loads(row[0]) if row else None
    if binding and binding["kind"] == "paper":
        meta = binding["metadata"]
        refs = (item.get("definition_source", item["source"]), item["source"])
        item["paper"] = dict(title=meta["title"], doi=meta.get("doi", ""),
                             pages=[snapshot.pages.get(ref) for ref in refs])
