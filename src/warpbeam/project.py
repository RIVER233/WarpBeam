"""Owner-only project bootstrap. No browser-supplied filesystem paths."""
import hmac
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from . import discovery as d, graph, graph_view, intake, intake_queue, papers, publication, segments
from .contracts import SourceError, identity
from .mappings import Mapping
from .hypotheses import Journal, _new_evidence, _rule
from .store import SourceStore

DOMAIN, RULE, BOOK = "project", "comparison", "notes"
FIELDS = {"subject", "quantity", "definition", "unit", "condition", "operation", "premise",
          "observation", "measurement", "explanation", "reviewer", "left", "right", "a", "b"}
MAPPING = {"other_definition", "other_operation", "reason"}
MEASURE = {"study", "text", "reviewer"}


def open_project(home):
    path = home / "sources.sqlite"
    if home.is_symlink() or path.is_symlink() or (home.exists() and not home.is_dir()):
        raise SourceError("invalid_project")
    if not path.exists():
        if home.exists() and any(home.iterdir()):
            raise SourceError("occupied_project")
        return None
    with SourceStore(home, readonly=True).connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lab_project'").fetchone():
            raise SourceError("occupied_project")
        if db.execute("SELECT format FROM lab_project").fetchone() not in (("project/1",), ("project/2",)):
            raise SourceError("invalid_project")
    return Journal(home, DOMAIN, RULE, BOOK)


def _rule_for(form):
    subject, quantity, definition = form["subject"], form["quantity"], form["definition"]
    a, b = definition.find(subject), definition.find(quantity)
    if min(a, b) < 0:
        raise SourceError("invalid_bridge")
    bridge = definition[min(a, b):max(a+len(subject), b+len(quantity))]
    unit = form["unit"]
    if unit not in definition:
        raise SourceError("invalid_unit")
    alignment = d.Alignment("quantity", definition, unit, form["condition"])
    target = d.Measurement(alignment, "reading", subject, quantity, form["operation"], form["measurement"], unit)
    meaning = d.Meaning(subject, quantity, form["operation"], form["premise"], form["observation"], target)
    mapping = None
    if "other_definition" in form:
        mapping = Mapping(form["other_definition"], form["other_operation"], form["reason"])
    return d.Rule(RULE, 1, form["reviewer"], alignment, "assumed", "observed",
                  form["explanation"], meaning=meaning, mapping=mapping, bridge=bridge, measurement_bridge=bridge)


def _stage(home, tmp, study, text, paper):
    meta = dict(record_key=study, study=study)
    if paper is not None:
        if (type(paper) is not dict or set(paper) != {"upload", "title", "doi"}
                or any(type(paper[k]) is not str or len(paper[k]) > 512 for k in ("title", "doi"))):
            raise SourceError("invalid_file")
        data = papers.decode(paper["upload"])
        path = tmp / ("paper." + paper["upload"]["format"])
        meta.update(title=paper["title"].strip(), doi=paper["doi"].strip())
    else:
        path = tmp / "excerpt.txt"
        data = text.encode("utf-8")
    path.write_bytes(data)
    meta["file"] = path.name
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        item = intake.candidate(db, DOMAIN, "paper" if paper else "note", path, meta, data)
    if item.report["status"] != "ready":
        raise SourceError("intake." + ",".join(item.report["reasons"]))
    if item.report["operation"] != "create":
        raise SourceError("study_used")
    with intake_queue.queue(tmp) as db:
        staged = intake_queue._insert(db, "project", item)
    key = staged["id"]
    intake_queue.decide(tmp, key, "approve", staged["plan"])
    with intake_queue.queue(tmp) as db:
        return dict(intake_queue._item(db, key))


def _evidence(db, study, role, reviewer, row):
    paper = papers.attach(db, study, row)
    view = graph_view._Visible(db, DOMAIN)
    digest, rule = _rule(view, RULE)
    result = segments.suggest(view, digest, rule, study, role)
    if not result["proposal"]:
        raise SourceError(role + "." + result["status"] + "." + ",".join(result.get("gaps", [])))
    proposal = result["proposal"]
    link = segments.link(proposal, study=study, proposer=reviewer)
    key = graph._propose(db, link)
    graph._review(db, key, reviewer, "accepted", 0)
    d._index_claim(db, key, 1)
    return dict(study=study, role=role, proposal=proposal, paper=paper)


def _create(home, tmp, form, save, uploads):
    if open_project(home) is not None:
        raise SourceError("occupied_project")
    left, right = identity(form["left"]), identity(form["right"])
    if left.casefold() == right.casefold() or (not uploads and form["a"].strip() == form["b"].strip()):
        raise SourceError("same_study")
    work = tmp / "preview"
    publication.manage(work, DOMAIN)
    d.publish(work, DOMAIN, _rule_for(form))
    cards = []
    for study, role, key in [(left, "premise", "a"), (right, "observation", "b")]:
        row = _stage(work, tmp, study, form[key], uploads.get(key))
        publication._commit(work, row)
        with SourceStore(work).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cards.append(_evidence(db, study, role, form["reviewer"], row))
    journal = Journal(work, DOMAIN, RULE, BOOK)
    pending = journal.window()["fresh"]["cards"]
    if len(pending) != 2 or any(c["decision"] != "pending" for c in pending):
        raise SourceError("invalid_project")
    if save:
        with SourceStore(work).connect() as db:
            db.execute("CREATE TABLE lab_project(format TEXT PRIMARY KEY)")
            db.execute("CREATE INDEX lab_studies ON heads(source_id, doc_id COLLATE NOCASE)")
            db.execute("INSERT INTO lab_project VALUES('project/2')")
        path = work / "sources.sqlite"
        path.chmod(0o600)
        home.mkdir(mode=0o700, exist_ok=True)
        if home.is_symlink() or any(home.iterdir()):
            raise SourceError("occupied_project")
        # Both closed files are on the same filesystem. Never replace an existing database.
        try:
            os.link(path, home / "sources.sqlite")
        except FileExistsError:
            raise SourceError("occupied_project") from None
    return cards


class _Preview(Exception):
    """Abort the same transaction that would publish a measurement."""


def _measure(journal, tmp, form, expected, save, uploads):
    study = identity(form["study"])
    cards = []
    row = _stage(journal.home, tmp, study, form["text"], uploads.get("text"))

    def attach(db, receipt):
        # The new head is already present. Reject alternate casing of an existing ID.
        if db.execute("""SELECT 1 FROM heads WHERE source_id=? AND doc_id=? COLLATE NOCASE
                         AND doc_id<>? LIMIT 1""", (DOMAIN, study, study)).fetchone():
            raise SourceError("study_used")
        seq, version = journal._tail(db)
        if type(expected) is not int or seq != expected or not version:
            raise SourceError("conflict")
        plan = json.loads(db.execute("""SELECT data FROM hypothesis_events
            WHERE scope=? AND version=? ORDER BY seq LIMIT 1""", (journal.scope, version)).fetchone()[0])
        view = graph_view._Visible(db, DOMAIN)
        digest, rule = _rule(view, RULE)
        if digest != plan["digest"] or d._evaluate(view, digest, rule, 4, plan["pin"])["status"] != "matched":
            raise SourceError("stale")
        cards.append(_evidence(db, study, "measurement", form["reviewer"], row))
        if receipt["operation"] != "create":
            raise SourceError("study_used")
        pool = _new_evidence(view, plan["cutoff"], digest, rule)
        if not any(c["receipt"] == receipt["id"] for c in journal._eligible(db, plan, pool)):
            raise SourceError("ineligible")
        if not save:
            raise _Preview()

    try:
        publication._commit(journal.home, row, attach=attach)
    except _Preview:
        return cards
    if not cards:
        raise SourceError("conflict")
    return cards


def process(home, journal, secret, payload):
    form = payload["form"]
    uploads = payload.get("papers", {})
    if (type(uploads) is not dict or not set(uploads) <= ({"text"} if journal else {"a", "b"})
            or any(type(u) is not dict for u in uploads.values())):
        raise SourceError("invalid_file")
    mode = "measure" if journal is not None else "create"
    if (type(form) is not dict or set(form) not in ((MEASURE,) if journal else (FIELDS, FIELDS | MAPPING))
            or not all(type(v) is str and (v == "" if k in uploads else v.strip()) and len(v) <= 48000
                       for k, v in form.items())):
        raise SourceError("invalid_project")
    identity(form["reviewer"])
    expected = payload.get("expected")
    raw = d._raw([mode, expected, form, uploads]).encode()
    ticket = hmac.digest(secret.encode(), raw, "sha256").hex()
    save = payload["action"] == "confirm"
    if save:
        if payload.get("approved") is not True or payload.get("ticket") != ticket:
            raise SourceError("stale")
    elif payload["action"] != "preview":
        raise SourceError("invalid_project")
    home.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=home.parent) as directory:
        tmp = Path(directory)
        cards = (_measure(journal, tmp, form, expected, save, uploads) if journal
                 else _create(home, tmp, form, save, uploads))
    return dict(saved=save, ticket=ticket, cards=cards)
