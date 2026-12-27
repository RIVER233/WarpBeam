"""Register actual uses and revisit sealed reports through current reader grants."""
import hashlib
import sqlite3

from warpbeam import WarpBeam, WarpBeamError, assets
from warpbeam.contracts import SourceError, identity
from warpbeam.contracts.evidence import Reference

from .catalog import CatalogError, fingerprint, now
from .lineage import sync_revisions


def _inputs(asset, scope, extractions):
    # The complete record has already been verified by assets.link().
    refs = []
    for item in asset["items"]:
        if "ref" not in item:
            raise CatalogError("unsupported_object")
        ref = Reference.parse(item["ref"])
        if ref.domain != scope:
            raise CatalogError("unavailable")
        refs.append(ref)
    if not isinstance(extractions, dict) or set(extractions) != {ref.doc_id for ref in refs}:
        raise CatalogError("incomplete_rules")
    return [(ref, identity(extractions[ref.doc_id])) for ref in refs]


def record_use(catalog, key, target, token, run, asset, *, transform, extractions):
    """Owner ingestion of a host's sealed report. Do not persist the supplied asset."""
    identity(run)
    identity(transform)
    binding = catalog.check(key, target, "review")
    link = assets.link(asset)
    inputs = _inputs(asset, binding["scope"], extractions)
    with WarpBeam(target.path).reader(token) as reader:
        audit = reader.audit_asset(asset)
        reader.describe()  # Recheck a fresh grant after the potentially expensive audit.
    if audit["status"] != "current":
        raise CatalogError("stale_input")
    with catalog._db(write=True) as db:
        catalog._checked(db, key, target, "review")
        params = (key, run, link["id"], link["revision"], link["sha256"], transform)
        rows = db.execute("""SELECT * FROM output WHERE binding=? AND (run=? OR (name=? AND number=?))""",
                          params[:4]).fetchall()
        if rows:
            stored = rows[0]
            rules = [r[0] for r in db.execute(
                "SELECT extraction FROM use_edge WHERE output=? ORDER BY ordinal", (stored["id"],))]
            if (len(rows) != 1 or tuple(stored[k] for k in
                    ("binding", "run", "name", "number", "digest", "transform")) != params
                    or rules != [rule for _, rule in inputs]):
                raise CatalogError("run_conflict")
            return dict(status="duplicate", run=run)
        previous = db.execute("SELECT digest FROM output WHERE binding=? AND name=? AND number=?",
                              (key, link["id"], link["revision"] - 1)).fetchone()
        if previous and previous[0] != asset["previous"]:
            raise CatalogError("parent_mismatch")
        output = db.execute("""INSERT INTO output(binding,run,name,number,digest,transform,created)
                               VALUES(?,?,?,?,?,?,?)""", (*params, now())).lastrowid
        for i, (ref, rule) in enumerate(inputs):
            latest = db.execute("""SELECT max(number) FROM revision
                                   WHERE binding=? AND domain=? AND doc=?""",
                                (key, ref.domain, ref.doc_id)).fetchone()[0]
            if latest is not None and latest > ref.revision:
                raise CatalogError("stale_input")
            rev = catalog._revision(db, key, ref.domain, ref.doc_id, ref.revision, ref.sha256, "upsert")
            item = asset["items"][i]
            db.execute("INSERT INTO use_edge VALUES(?,?,?,?,?,?)",
                       (output, i, rev, fingerprint(item), item.get("sha256"), rule))
        sync_revisions(db, key, binding["scope"])
    return dict(status="recorded", run=run)


def _basis(asset, audit):
    if asset["schema"] == "knowledge/2":
        return audit["basis"]
    # knowledge/1 lacks basis. Its validated claim graph has no derived item edges.
    claims = {claim["id"]: claim for claim in asset["claims"]}
    basis = {}

    def visit(name):
        if name not in basis:
            row = claims[name]
            deps = set(row["requires"])
            for parent in row.get("depends_on", []):
                deps.update(visit(parent))
            basis[name] = deps
        return basis[name]

    return {name: visit(name) for name in claims}


def review_output(catalog, key, target, token, run, asset, *, transform, extractions):
    """Reader boundary. Require the exact host-held record and current grant on every call."""
    try:
        identity(run)
        link = assets.link(asset)
        with catalog._db() as db:
            binding = catalog._checked(db, key, target, "review")
            output = db.execute("SELECT * FROM output WHERE binding=? AND run=?", (key, run)).fetchone()
            if not output or output["digest"] != link["sha256"]:
                raise CatalogError("unavailable")
            edges = db.execute("SELECT * FROM use_edge WHERE output=? ORDER BY ordinal",
                               (output["id"],)).fetchall()
        inputs = _inputs(asset, binding["scope"], extractions)
        if len(edges) != len(inputs) or any(
                e["ordinal"] != i or e["locator"] != fingerprint(asset["items"][i])
                for i, e in enumerate(edges)):
            raise CatalogError("unavailable")
        changed = {i for i, (_, rule) in enumerate(inputs) if rule != edges[i]["extraction"]}
        transform_changed = identity(transform) != output["transform"]
        with WarpBeam(target.path).reader(token) as reader:
            audit = reader.audit_asset(asset)
            catalog.check(key, target, "review")
            reader.describe()
        basis = _basis(asset, audit)
        rules = {name for name, indexes in basis.items() if transform_changed or changed.intersection(indexes)}
        affected = rules | {r["id"] for r in audit["review"]}
        return dict(schema="management-review/1", checked_at=now(), coverage="registered_record_only",
                    status="needs_review" if affected or audit["status"] != "current" else "current",
                    evidence_status=audit["status"], review_claims=sorted(affected),
                    rule_claims=sorted(rules), current_input_indexes=audit["current"],
                    unchecked_selectors=audit.get("unchecked_selectors", []),
                    unchecked_derivations=audit.get("unchecked_derivations", []))
    except (CatalogError, WarpBeamError, SourceError, sqlite3.Error, OSError):
        return {"status": "unavailable"}


def relocate(reader, citation, anchor, quote, *, max_pages=32):
    """Find a same-revision candidate in a new segmentation, without updating any pin."""
    old, current = Reference.parse(citation["ref"]), Reference.parse(anchor)
    if ((old.domain, old.doc_id, old.revision, old.sha256) !=
            (current.domain, current.doc_id, current.revision, current.sha256)
            or not isinstance(quote, str) or not 0 < len(quote) <= 4096
            or hashlib.sha256(quote.encode()).hexdigest() != citation.get("sha256")):
        return {"status": "needs_review"}
    offset, snapshot, matches = 0, None, []
    for _ in range(max_pages):
        page = reader.read(anchor, offset=offset, limit=20)
        snapshot = snapshot or page["snapshot_id"]
        if snapshot != page["snapshot_id"]:
            return {"status": "needs_review"}
        batch = reader.resolve_evidence([dict(ref=p["ref"], quote=quote) for p in page["passages"]],
                                        snapshot_id=snapshot)
        for result in batch["results"]:
            if result["status"] == "ok":
                matches.append(result["citation"])
            elif result["status"] == "quote_ambiguous":
                return {"status": "ambiguous"}
            elif result["status"] != "quote_missing":
                return {"status": "needs_review"}
        if len(matches) > 1:
            return {"status": "ambiguous"}
        offset = page["next_offset"]
        if offset is None:
            if matches:
                return dict(status="candidate", citation=matches[0])
            return {"status": "needs_review"}
    return {"status": "incomplete"}
