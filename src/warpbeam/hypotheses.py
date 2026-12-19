"""Local owner hypothesis journal. All writes recheck evidence in one transaction."""
import json
import time

from . import discovery, disputes, graph, graph_view, mappings, papers, semantics, segments
from .contracts import identity, SourceError
from .contracts.evidence import Reference
from .store import SourceStore, managed

PLAN = ("question", "prediction", "falsifier", "alternative", "protocol", "author")
FIELDS = {"register": (*PLAN, "pin"), "review": ("reviewer", "decision", "note"),
          "test": ("reviewer", "result", "note", "candidate")}


def _install(db, domain):
    graph._install(db)
    db.execute("""CREATE TABLE IF NOT EXISTS hypothesis_events(
        scope TEXT, seq INTEGER, version INTEGER, action TEXT, at INTEGER, data TEXT,
        PRIMARY KEY(scope,seq))""")
    db.execute("""CREATE INDEX IF NOT EXISTS hypothesis_page
        ON hypothesis_events(scope,version,seq)""")
    db.execute("""CREATE INDEX IF NOT EXISTS hypothesis_prior
        ON hypothesis_events(scope,seq) WHERE action='test'""")
    # A durable order, even for publications in the very same second as registration.
    db.execute("""CREATE TABLE IF NOT EXISTS hypothesis_arrivals(
        seq INTEGER PRIMARY KEY AUTOINCREMENT, receipt TEXT UNIQUE)""")
    db.execute("CREATE TABLE IF NOT EXISTS hypothesis_domains(domain TEXT PRIMARY KEY)")
    db.execute("""CREATE TABLE IF NOT EXISTS hypothesis_seen(
        domain TEXT, digest TEXT, first_receipt TEXT, PRIMARY KEY(domain,digest))""")
    if db.execute("INSERT OR IGNORE INTO hypothesis_domains VALUES(?)", (domain,)).rowcount:
        # Pre-registration bytes never become new by reimporting them.
        db.execute("""INSERT OR IGNORE INTO hypothesis_seen SELECT
            ?,json_extract(result,'$.sha256'),NULL FROM import_receipts
            WHERE json_extract(result,'$.domain')=?""", (domain, domain))
    db.execute("""CREATE TRIGGER IF NOT EXISTS hypothesis_arrival AFTER INSERT ON import_receipts
        WHEN EXISTS(SELECT 1 FROM hypothesis_domains WHERE domain=json_extract(NEW.result,'$.domain'))
        BEGIN
            INSERT INTO hypothesis_arrivals(receipt) VALUES(NEW.id);
            INSERT OR IGNORE INTO hypothesis_seen VALUES(
                json_extract(NEW.result,'$.domain'),json_extract(NEW.result,'$.sha256'),NEW.id);
        END""")


def _rule(view, name):
    row = view.snapshot.db.execute("""SELECT digest,body FROM discovery_rules
        WHERE domain=? AND name=? ORDER BY revision DESC LIMIT 1""", (view.domain, name)).fetchone()
    if not row or graph._hash(row[1]) != row[0]:
        raise SourceError("missing")
    return row[0], json.loads(row[1])


def _new_evidence(view, cutoff, digest, rule, candidate=None):
    measurement = (rule.get("meaning") or {}).get("measurement")
    if not measurement:
        return
    slot = discovery._slot(measurement["alignment"], "association", measurement["value"], "observed")
    db = view.snapshot.db
    # Only an original first publication can qualify as a new independent source.
    rows = db.execute("""SELECT a.seq,i.id,i.result,i.binding,c.link,c.review,g.src,c.slot
        FROM discovery_claims c
        CROSS JOIN graph_links g ON g.id=c.link AND g.domain=c.domain
        JOIN heads h ON h.source_id=g.domain AND h.doc_id=g.src
        JOIN hypothesis_seen s ON s.domain=h.source_id AND s.digest=json_extract(h.event,'$.sha256')
        JOIN import_receipts i ON i.id=s.first_receipt
        JOIN hypothesis_arrivals a ON a.receipt=i.id
        JOIN graph_reviews r ON r.link=g.id AND r.version=c.review
        WHERE c.domain=? AND c.slot=? AND c.revision=h.revision AND g.dst=g.src
        AND a.seq>? AND h.payload IS NOT NULL AND json_extract(i.result,'$.domain')=h.source_id
        AND json_extract(i.result,'$.revision')=h.revision
        AND json_extract(i.result,'$.operation')='create'
        AND r.decision='accepted'
        AND NOT EXISTS (SELECT 1 FROM graph_reviews x WHERE x.link=c.link AND x.version>c.review)
        ORDER BY a.seq,c.link""", (view.domain, slot, cutoff))
    for arrival, receipt, result, binding, link, review, doc, slot in rows:
        key = graph._hash(discovery._raw([digest, receipt, link, review]))
        if candidate is not None and key != candidate:
            continue
        item = graph._inspect(view.snapshot, link)
        if item["status"] != "anchored":
            continue
        ref = Reference.parse(item["source"])
        record = json.loads(result)
        family = json.loads(binding)["metadata"].get("study")
        if (ref.domain != view.domain or ref.doc_id != doc or ref.sha256 != record["sha256"]
                or ref.revision != record["revision"] or record["id"] != receipt
                or (family and family != item["study"])):
            continue
        evidence = discovery._read(view, slot, (link, review, doc), item=item)
        if disputes.concern(view.snapshot, digest, evidence, False)["state"] == "open":
            continue
        proof = semantics.screen(view.snapshot, evidence, measurement, "cue", rule.get("measurement_bridge"))
        if not proof["gaps"]:
            papers.citation(view, doc, evidence)
            yield dict(evidence, candidate=key, receipt=receipt, arrival=arrival, **proof)


def _compact(item):
    return {field: item[field] for field in ("link", "review", "source", "study", "definition_source")
            if field in item}


def _validate(action, data):
    if (action not in FIELDS or type(data) is not dict or set(data) != set(FIELDS[action])
            or not all(discovery._valid_text(v, 2000) for v in data.values())
            or (action == "review" and data["decision"] not in ("accepted", "revise"))
            or (action == "test" and data["result"] not in ("support", "refute", "inconclusive"))):
        raise SourceError("invalid_entry")


class Journal:
    """An owner-only, single-domain book. No bearer-token or agent routing."""

    def __init__(self, home, domain, rule, book):
        self.home, self.domain = home, identity(domain)
        self.rule, self.book = identity(rule), identity(book)
        self.scope = discovery._raw([domain, rule, book])
        with SourceStore(home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not managed(db, domain) or not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='discovery_rules'").fetchone():
                raise SourceError("not_ready")
            _rule(graph_view._Visible(db, domain), rule)
            _install(db, domain)

    def suggest(self, doc, role):
        with SourceStore(self.home, readonly=True).connect() as db:
            db.execute("BEGIN")
            view = graph_view._Visible(db, self.domain)
            digest, rule = _rule(view, self.rule)
            return segments.suggest(view, digest, rule, doc, role)

    def read(self):
        with SourceStore(self.home, readonly=True).connect() as db:
            db.execute("BEGIN")
            return self._snapshot(db)

    def window(self, end=0):
        """One consistent page of up to eight versions, newest by default."""
        if type(end) is not int or not 0 <= end < 2**63:
            raise SourceError("invalid_version")
        with SourceStore(self.home, readonly=True).connect() as db:
            db.execute("BEGIN")
            return self._snapshot(db, end)

    def _tail(self, db):
        return db.execute("""SELECT seq,version FROM hypothesis_events
            WHERE scope=? ORDER BY seq DESC LIMIT 1""", (self.scope,)).fetchone() or (0, 0)

    def _eligible(self, db, plan, pool):
        # Even withdrawn tests and tests outside the displayed page stay spent.
        used = set()
        def keys(item):
            ref = Reference.parse(item["source"])
            return (("study", item["study"]), ("doc", ref.doc_id), ("sha", ref.sha256))

        for role in ("premise", "observation"):
            used.update(keys(plan[role]))
        for raw, in db.execute("""SELECT data FROM hypothesis_events
                WHERE scope=? AND action='test'""", (self.scope,)):
            used.update(keys(json.loads(raw)["evidence"]))
        for item in pool:
            if item["arrival"] > plan["cutoff"] and used.isdisjoint(keys(item)):
                yield item

    def _snapshot(self, db, end=None):
        view = graph_view._Visible(db, self.domain)
        digest, rule = _rule(view, self.rule)
        fresh = discovery._evaluate(view, digest, rule, 4, None)
        checks = {}
        if fresh["pair"]:
            checks[fresh["pair"]["pin"]] = fresh
        versions = []
        seq, latest = self._tail(db)
        upper = min(end or latest, latest)
        lower = max(1, upper - 7) if end is not None else 1
        for number, version, action, at, raw in db.execute("""SELECT seq,version,action,at,data
                FROM hypothesis_events WHERE scope=? AND version BETWEEN ? AND ?
                ORDER BY version,seq""", (self.scope, lower, upper)):
            data = json.loads(raw)
            event = dict(seq=number, action=action, at=at, data=data)
            if action == "register":
                plan = data
                if digest == plan["digest"] and plan["pin"] not in checks:
                    checks[plan["pin"]] = discovery._evaluate(view, digest, rule, 4, plan["pin"])
                check = checks.get(plan["pin"]) if digest == plan["digest"] else None
                current = dict(version=version, plan=plan, events=[], review="pending",
                               dependency=check["status"] if check else "rule_changed",
                               pair=check["pair"] if check else None, tests=[], candidates=[])
                versions.append(current)
            elif action == "review":
                current["review"] = data["decision"]
            elif action == "test":
                current["tests"].append(event)
            current["events"].append(event)

        evidence = {}
        for item in versions:
            current = item["version"] == latest and item["dependency"] == "matched"
            if not current and not item["tests"]:
                continue
            plan = item["plan"]
            key = plan["digest"]
            if key not in evidence:
                evidence[key] = {e["candidate"]: e for e in
                                 _new_evidence(view, plan["cutoff"], key, plan["rule"])}
            pool = evidence[key]
            for test in item["tests"]:
                entry = pool.get(test["data"]["candidate"])
                test["live"] = entry if entry and entry["arrival"] > plan["cutoff"] else None
            if current:
                item["candidates"] = list(self._eligible(db, plan, pool.values()))
        for item in versions:
            item["outcome"] = disputes.outcomes(item["tests"])
        result = dict(schema="hypothesis/2", book=self.book, domain=self.domain, seq=seq,
                      fresh=fresh, versions=versions)
        if end is not None:
            result["latest"] = latest
        return result

    def map_definitions(self, ticket, reviewer, decision, note):
        self._decide(mappings.record, ticket, reviewer, decision, note)

    def assess(self, ticket, reviewer, decision, note):
        self._decide(semantics.record, ticket, reviewer, decision, note)

    def challenge(self, ticket, reviewer, decision, note):
        self._decide(disputes.record, ticket, reviewer, decision, note)

    def _decide(self, record, ticket, reviewer, decision, note):
        """Recompute scoped review tickets under the writer lock."""
        with SourceStore(self.home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            view = graph_view._Visible(db, self.domain)
            digest, rule = _rule(view, self.rule)
            result = discovery._evaluate(view, digest, rule, 4, None)
            record(db, result, ticket, reviewer, decision, note)

    def append(self, expected, action, data):
        if type(expected) is not int or type(action) is not str:
            raise SourceError("invalid_entry")
        _validate(action, data)
        with SourceStore(self.home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            seq, version = self._tail(db)
            if seq != expected:
                raise SourceError("conflict")
            view = graph_view._Visible(db, self.domain)
            digest, rule = _rule(view, self.rule)
            if action == "register":
                fresh = discovery._evaluate(view, digest, rule, 4, None)
                pair = fresh["pair"]
                if fresh["status"] != "matched" or pair["pin"] != data["pin"]:
                    raise SourceError("stale")
                version += 1
                cutoff = db.execute("SELECT coalesce(max(seq),0) FROM hypothesis_arrivals").fetchone()[0]
                record = dict(data, digest=fresh["digest"], rule=fresh["rule"],
                              condition=fresh["rule"]["alignment"]["condition"], cutoff=cutoff,
                              premise=_compact(pair["premise"]), observation=_compact(pair["observation"]))
            else:
                if not version:
                    raise SourceError("not_ready")
                plan = json.loads(db.execute("""SELECT data FROM hypothesis_events
                    WHERE scope=? AND version=? ORDER BY seq LIMIT 1""",
                                             (self.scope, version)).fetchone()[0])
                if (digest != plan["digest"] or
                        discovery._evaluate(view, digest, rule, 4, plan["pin"])["status"] != "matched"):
                    raise SourceError("stale")
                record = dict(data)
                if action == "test":
                    pool = _new_evidence(view, plan["cutoff"], digest, rule, data["candidate"])
                    candidate = next(self._eligible(db, plan, pool), None)
                    if not candidate:
                        raise SourceError("ineligible")
                    record.update(evidence=_compact(candidate), receipt=candidate["receipt"])
            db.execute("INSERT INTO hypothesis_events VALUES(?,?,?,?,?,?)",
                       (self.scope, expected + 1, version, action, int(time.time()), discovery._raw(record)))
            return expected + 1
