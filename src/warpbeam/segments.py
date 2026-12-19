"""Read-only, bounded definition/result proposals within a single visible document."""
from hashlib import sha256
import json
import re

from . import graph, mappings, retrieval, semantics
from .contracts import Event, SourceError, identity
from .ingestion import terms

LIMIT = 16


def _passages(view, doc, phrase):
    db = view.snapshot.db
    row = db.execute("""SELECT event,payload,revision FROM heads
        WHERE source_id=? AND doc_id=? AND payload IS NOT NULL""", (view.domain, doc)).fetchone()
    if not row or not retrieval.initialized(db):
        return []
    raw, payload, revision = row
    event = Event.parse(json.loads(raw))
    if ((event.source_id, event.doc_id, event.revision) != (view.domain, doc, revision)
            or event.operation != "upsert" or sha256(payload).hexdigest() != event.sha256):
        raise SourceError("unresolved")
    # No global BM25 scores. Only a visible document can consume this budget.
    words = list(terms(phrase))
    if not words:
        raise SourceError("invalid_bridge")
    query = " AND ".join(f'"{w}"' for w in words[:16])
    rows = db.execute("""SELECT ?,chunk_id,page,body,ordinal,NULL FROM passages
        WHERE passages MATCH ? AND domain=? AND doc_id=? AND revision=? LIMIT ?""",
                      (raw, query, view.domain, doc, revision, LIMIT + 1))
    return retrieval.checked_hits(rows)


def suggest(view, digest, rule, doc, role):
    identity(doc)
    if role not in ("premise", "observation", "measurement"):
        raise SourceError("invalid_role")
    profile, a = mappings.inputs(rule, role)
    bridge = rule.get("bridge")
    cue = role
    if role == "measurement":
        bridge = rule.get("measurement_bridge")
        profile = (profile or {}).get("measurement")
        cue = "cue"
        if profile:
            a = profile["alignment"]
    if not profile or not bridge:
        raise SourceError("bridge_required")
    hits = _passages(view, doc, bridge)
    base = dict(schema="segments/1", digest=digest, role=role, bridge=bridge)
    if len(hits) > LIMIT:
        return dict(base, status="exhausted", proposal=None)
    definitions, results = [], []
    mentions = 0
    for hit in hits:
        body, ref = hit["snippet"], hit["ref"]
        view.snapshot.passages[ref] = body
        # Preserve every occurrence. Equal strings at distinct offsets are ambiguous.
        for match in re.finditer(r"(?:[^。！？!?\r\n.]|\.(?=\d))+[。！？!?.]?", body):
            sentence = match.group().strip()
            if bridge not in sentence:
                continue
            mentions += 1
            start = match.start() + len(match.group()) - len(match.group().lstrip())
            if a["definition"] in sentence:
                pos = graph._locate(body, graph.Span(a["definition"]))
                if "gap" in pos:
                    return dict(base, status="ambiguous", proposal=None)
                definition = graph._read(body, pos)
                units = semantics._literal(a["definition"], profile.get("unit_phrase") or a["unit"])
                if len(units) != 1:
                    return dict(base, status="insufficient", gaps=["unit"], proposal=None)
                unit = units[0]
                offset = pos["start"] + unit.start() + unit.group().index(a["unit"])
                position = graph._locate(body, graph.Span(a["unit"], offset))
                definitions.append((ref, definition, graph._read(body, position)))
            if profile[cue] in sentence and a["condition"] in sentence:
                position = graph._locate(body, graph.Span(sentence, start))
                results.append((ref, graph._read(body, position)))
    if mentions > 2 or len(definitions) > 1 or len(results) > 1:
        return dict(base, status="ambiguous", proposal=None)
    if not definitions or not results:
        return dict(base, status="missing", proposal=None,
                    gaps=[k for k, v in (("definition", definitions), ("result", results)) if not v])
    target, definition, unit = definitions[0]
    source, result = results[0]
    pages = {hit["ref"]: hit["page_start"] for hit in hits}
    item = dict(source=source, definition_source=target, definition=definition, unit=unit,
                evidence=[result], condition=a["condition"])
    proof = semantics.screen(view.snapshot, item, profile, cue, bridge)
    if proof["gaps"]:
        return dict(base, status="insufficient", gaps=proof["gaps"], proposal=None)
    if role != "premise" and graph._NEGATIVE.search(result["text"]):
        return dict(base, status="insufficient", gaps=["stance"], proposal=None)
    premise = role == "premise"
    value = profile["value"] if role == "measurement" else rule[role]
    return dict(base, status="proposed", proposal=dict(item, **proof, pages=[pages[target], pages[source]], variable=a["variable"], value=value,
                kind="mentions" if premise else "association", stance="neutral" if premise else "observed"))


def link(proposal, *, study, proposer):
    """Convert a proposal to a draft. graph.propose re-resolves both references."""
    def span(part):
        return graph.Span(part["text"], part["start"])
    return graph.Link(proposal["variable"], proposal["value"], proposal["kind"],
                      proposal["source"], proposal["definition_source"],
                      (span(proposal["evidence"][0]),), proposer, condition=proposal["condition"],
                      stance=proposal["stance"], study=study, left_key=span(proposal["definition"]),
                      right_key=span(proposal["unit"]), segmented=True)
