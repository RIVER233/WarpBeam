"""graph/1 scoped reads and local owner dependency tracking."""
from contextlib import contextmanager

from . import access, graph
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .store import SourceStore


def enable(home, grant_id):
    """Explicit owner opt-in. An ordinary agent token alone never grants graph reads."""
    with access.owner(home) as db:
        if not db.execute("SELECT 1 FROM grants WHERE id=? AND revoked=0 AND role='reader'", (grant_id,)).fetchone():
            raise SourceError("missing")
        graph._install(db)
        db.execute("CREATE TABLE IF NOT EXISTS graph_access(grant_id TEXT PRIMARY KEY)")
        db.execute("INSERT OR IGNORE INTO graph_access VALUES(?)", (grant_id,))


class _Visible:
    def __init__(self, db, domain):
        self.snapshot = graph._Snapshot(db)
        self.domain = domain
        self.labels = {}

    def links(self, *, ref=None, left=None, stop=None):
        db = self.snapshot.db
        inputs = graph._has_inputs(db)
        src = ("COALESCE(g.src,(SELECT doc FROM graph_inputs WHERE link=g.id AND ref=g.source))"
               if inputs else "g.src")
        query = f"""SELECT g.id,a.doc_id,g.dst FROM graph_links g
            JOIN heads a ON a.source_id=g.domain AND a.doc_id={src}
            JOIN heads b ON b.source_id=g.domain AND b.doc_id=g.dst
            WHERE g.domain=? AND a.payload IS NOT NULL AND b.payload IS NOT NULL"""
        if inputs:
            query += """ AND NOT EXISTS (SELECT 1 FROM graph_inputs i WHERE i.link=g.id
                AND NOT EXISTS (SELECT 1 FROM heads h WHERE h.source_id=g.domain
                                AND h.doc_id=i.doc AND h.payload IS NOT NULL))"""
        args = [self.domain]
        if ref is not None:
            match, values = graph._related(db, ref)
            query += " AND " + match
            args.extend(values)
        if left is not None:
            query += " AND g.node=?"
            args.append(left)
        for key, src, dst in db.execute(query + " ORDER BY g.id", args):
            if stop and stop():
                return
            entry = graph._inspect(self.snapshot, key)
            if entry["status"] != "anchored" or entry["decision"] == "rejected":
                continue
            ends = (Reference.parse(entry["source"]), Reference.parse(entry["target"]))
            if any(r.domain != self.domain or r.doc_id != doc for r, doc in zip(ends, (src, dst))):
                raise SourceError("index_mismatch")
            finding = entry.get("finding", {})
            if "asset" in finding:
                for side in ("left", "right"):
                    if side + "_concept" in finding:
                        self.labels[entry[side]] = finding[side + "_concept"]
            yield entry


def enabled(db, grant):
    return bool(grant["role"] == "reader"
                and db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_access'").fetchone()
                and db.execute("SELECT 1 FROM graph_access WHERE grant_id=?", (grant["id"],)).fetchone())


@contextmanager
def _view(home, token):
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        if not enabled(db, grant):
            raise SourceError("denied")
        if grant["documents"] is not None:
            access.restrict_reads(db, grant["documents"])
        yield _Visible(db, grant["domain"])


def counts(links):
    docs = {Reference.parse(link["source"]).doc_id for link in links}
    groups = {link["study"] for link in links if link["study"]}
    # Stable assertion identity, independent of the number of source records.
    relations = {(e["left"], e["kind"], e["right"], e["condition"], e["stance"],
                  (e["left_key"] or {}).get("sha256"), (e["right_key"] or {}).get("sha256"))
                 for e in links}
    return {"documents": len(docs), "relations": len(relations),
            "studies": len(groups) if all(x["study"] for x in links) else None}


def lookup(home, token, *, ref=None):
    """Accepted links only. Reverse lookup treats out-of-scope refs as absent."""
    if ref is not None:
        ref = graph._input_key(ref)
    with _view(home, token) as view:
        items = [e for e in view.links(ref=ref) if e["decision"] == "accepted"]
        return dict(schema="graph/1", links=items, **counts(items))


def register(home, note, keys, *, expected=None):
    """Pin an immutable owner note identifier to a set of accepted link revisions."""
    identity(note)
    if (not isinstance(keys, (tuple, list)) or not 1 <= len(keys) <= 128
            or any(not isinstance(k, str) for k in keys)):
        raise SourceError("invalid_note")
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        graph._install(db)
        db.execute("""CREATE TABLE IF NOT EXISTS graph_notes(
            note TEXT, link TEXT, version INTEGER, PRIMARY KEY(note,link))""")
        db.execute("CREATE INDEX IF NOT EXISTS graph_dependency ON graph_notes(link)")
        snapshot = graph._Snapshot(db)
        items = [graph._inspect(snapshot, key) for key in sorted(set(keys))]
        if any(e["status"] != "anchored" or e["decision"] != "accepted" for e in items):
            raise SourceError("unresolved")
        if len({Reference.parse(e["source"]).domain for e in items}) != 1:
            raise SourceError("denied")
        versions = {e["id"]: len(e["reviews"]) for e in items}
        if expected is not None and expected != [versions[k] for k in keys]:
            raise SourceError("conflict")
        previous = dict(db.execute("SELECT link,version FROM graph_notes WHERE note=?", (note,)))
        if previous and previous != versions:
            raise SourceError("conflict")
        db.executemany("INSERT OR IGNORE INTO graph_notes VALUES(?,?,?)",
                       ((note, k, v) for k, v in versions.items()))


def impact(home, ref):
    """Owner only. Include unaffected dependencies of each affected note, never text."""
    ref = graph._input_key(ref)
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        result = dict(schema="graph/1", links={}, notes={})
        if not graph._installed(db):
            return result
        snapshot = graph._Snapshot(db)
        entries = {}

        def status(key, pinned=None):
            if key not in entries:
                entries[key] = graph._inspect(snapshot, key)
            item = entries[key]
            if item["status"] != "anchored":
                return item["status"]
            if pinned is not None and len(item["reviews"]) != pinned:
                return "review_changed"
            return "current" if item["decision"] == "accepted" else item["decision"]

        match, args = graph._related(db, ref)
        for key, in db.execute("SELECT id FROM graph_links g WHERE " + match, args):
            result["links"][key] = status(key)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_notes'").fetchone():
            for note, key, version in db.execute("""SELECT note,link,version FROM graph_notes
                    WHERE note IN (SELECT n.note FROM graph_notes n JOIN graph_links g ON g.id=n.link
                                   WHERE """ + match + ") ORDER BY note,link", args):
                record = result["notes"].setdefault(note, {"status": "current", "dependencies": {}})
                state = status(key, version)
                record["dependencies"][key] = state
                if state != "current":
                    record["status"] = "needs_review"
        return result
