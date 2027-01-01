"""Offline RFC path audit. Only uses public, checksum-pinned data in fresh stores."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rfc_retrieval import clean_rfc, _first_anchor
from reproduce import fingerprint
from warpbeam import WarpBeam
from warpbeam import candidates, passage_index
from warpbeam.contracts.evidence import Reference
from warpbeam.local_bge import BGE
from warpbeam.store import SourceStore

TASKS = json.loads(Path(__file__).with_name("rfc_tasks.json").read_bytes())


def build(home, corpus, bge, variant):
    wb = WarpBeam(home)
    for name, pin in sorted(TASKS["files"].items()):
        p = corpus / name
        if sha256(p.read_bytes()).hexdigest() != pin["sha256"]:
            raise ValueError(name)
        text = p.read_text(encoding="utf-8") if variant == "raw" else clean_rfc(
            p, 16000 if variant == "short" else 10**9)
        wb.ingest_text("rfcs", p.stem, 1, text)
    wb.sync_candidates("rfcs")
    wb.sync_passage_vectors("rfcs", bge)


def mapped_ref(home, doc, original):
    """Same source only. Report non-exact mapping separately."""
    def norm(t):
        return " ".join(t.casefold().split())

    def words(t):
        return set(re.findall(r"[a-z0-9]{2,}", t.casefold()))

    with SourceStore(home, readonly=True).connect() as db:
        rev, raw = db.execute("SELECT revision,event FROM heads WHERE source_id='rfcs' AND doc_id=?",
                              (doc,)).fetchone()
        digest = json.loads(raw)["sha256"]
        rows = [(str(Reference("rfcs", doc, rev, digest, cid)), norm(body)) for _, cid, body
                in candidates._chunks(db, "rfcs", doc, rev)]
    q = norm(original)
    exact = [ref for ref, text in rows if text == q]
    if len(exact) == 1:
        return exact[0], "exact"
    if len(q) >= 80:
        inside = [ref for ref, text in rows if q in text or (len(text) >= 80 and text in q)]
        if len(inside) == 1:
            return inside[0], "substring"
    w = words(q)
    scores = sorted(((2 * len(w & s) / (len(w)+len(s)), ref)
                     for ref, t in rows if (s := words(t)) and w), reverse=True)
    if scores and scores[0][0] >= .75 and (len(scores) == 1 or scores[0][0]-scores[1][0] >= .05):
        return scores[0][1], "token_f1"
    return None, "unmapped"


def replay(reader, ref, bge):
    def run(hops):
        return reader.investigate(ref, bge, limit=5, structural=bool(hops), hops=hops)

    def ids(answer):
        return [r["doc_id"] for r in answer["results"]]

    linear, one = run(0), run(1)
    base = ids(linear)
    seen = []
    neighbors = passage_index._provenance_neighbors

    def observe(*args):
        result = neighbors(*args)
        seen.append(result)
        return result

    with patch.object(passage_index, "_provenance_neighbors", observe):
        two = run(2)
    first = list(seen[0])
    start = Reference.parse(ref).doc_id
    second = {}
    for middle, options in zip(first[:5], seen[1:], strict=True):
        for dest, step in options.items():
            if dest != start and dest not in first:
                second.setdefault(dest, (middle, step["signal"], step["bridge"]))

    def select(n1, n2):
        order = first[:n1] + list(second)[:n2] + base + first + list(second)
        return list(dict.fromkeys(order))[:5]

    if len(base) != 5 or select(3, 0) != ids(one) or select(2 if second else 3, 2) != ids(two):
        raise ValueError("SDK order and reconstructed quota differ")

    # Stress test only: reverse the tie order after grouping, not the score or fanout.
    rank = candidates._rank

    def reverse_ties(*args, **kw):
        out = rank(*args, **kw)
        out["candidates"] = sorted(reversed(out["candidates"]), key=lambda r: -r["score"])
        return out

    with patch.object(candidates, "_rank", reverse_ties):
        reverse_one, reverse_two = ids(run(1)), ids(run(2))

    def skip_phrase(*args):
        return {d: s for d, s in neighbors(*args).items()
                if not (s["signal"] == "definition" and s["bridge"].casefold() == "as a")}

    with patch.object(passage_index, "_provenance_neighbors", skip_phrase):
        without_phrase = ids(run(2))

    variants = dict(linear=base, one=ids(one), two=ids(two),
                    reserve_3_1=select(3, 1), reserve_3_2=select(3, 2),
                    reserve_2_1=select(2 if second else 3, 1),
                    reverse_one=reverse_one, reverse_two=reverse_two, no_as_a=without_phrase)
    return dict(docs=variants, one_status=one["status"], two_status=two["status"],
                first=first, second=[dict(doc=d, via=m, signal=s, bridge=b)
                                     for d, (m, s, b) in second.items()],
                # A linear hit can retain its document ID but acquire a different passage.
                changed_refs=[x["doc_id"] for x in one["results"] for y in two["results"]
                              if x["doc_id"] == y["doc_id"] and x["ref"] != y["ref"]])


def summarize(rows):
    positives = [row for row in rows if row["targets"]]
    out = {}
    for key in rows[0]["docs"]:
        hits = complete = 0
        gained, lost = [], []
        for row in positives:
            gold = set(row["targets"])
            old = gold.intersection(row["docs"]["one"])
            now = gold.intersection(row["docs"][key])
            hits += len(now)
            complete += now == gold
            gained.extend((row["id"], d) for d in sorted(now-old))
            lost.extend((row["id"], d) for d in sorted(old-now))
        out[key] = dict(hits=hits, complete=complete, gained_vs_one=gained, lost_vs_one=lost)
    return dict(tasks=len(positives), targets=sum(len(r["targets"]) for r in positives),
                mapping=dict(Counter(r["mapping"] for r in rows)), methods=out,
                review_controls=[r["id"] for r in rows if not r["targets"] and r["two_status"] == "needs_review"])


def self_control(home, bge, rows, allowed):
    """Hold text and vectors fixed. Change only RFC self signals before bucketing."""
    load = candidates._load_visible_signals

    def filtered(*args):
        live, signals = load(*args)
        kept, seen = [], set()
        for row in signals:
            doc, _, kind, key, _, _, detail = row
            if kind == "citation" and key.startswith("rfc:") and detail == "self":
                if doc not in allowed or (doc, key) in seen:
                    continue
                seen.add((doc, key))
            kept.append(row)
        return live, kept

    wb = WarpBeam(home)
    grant = wb.grant("control", "rfcs")
    results = {}
    with patch.object(candidates, "_load_visible_signals", filtered), wb.reader(grant["token"]) as reader:
        for row in rows:
            results[row["id"]] = {}
            for k, hops in (("one", 1), ("two", 2)):
                answer = reader.investigate(row["ref"], bge, limit=5, structural=True, hops=hops)
                results[row["id"]][k] = [r["doc_id"] for r in answer["results"]]
                results[row["id"]][k + "_status"] = answer["status"]
    return results


def identity_check(home, bge, variants):
    raw = variants["raw"]
    rows = raw["rows"]
    dedup = self_control(home, bge, rows, set(raw["self_docs"]))
    reduced = self_control(home, bge, rows, set(variants["clean"]["self_docs"]))
    for row in rows:
        for k in ("one", "two"):
            key = row["id"]
            if (row["docs"][k] != dedup[key][k] or
                    row[k + "_status"] != dedup[key][k + "_status"]):
                raise ValueError("deduplicating RFC self signals changed results")
            row["docs"]["clean_ids_" + k] = reduced[key][k]
        row["clean_ids_status"] = reduced[key]["two_status"]
    raw["dedup_order_and_status_verified"] = True
    raw["summary"] = summarize(rows)


def audit(home, bge, original):
    wb = WarpBeam(home)
    grant = wb.grant("bench", "rfcs")
    rows, missing = [], []
    self_docs = identities(home)
    with SourceStore(home, readonly=True).connect() as db:
        passages = db.execute("SELECT count(*) FROM passages").fetchone()[0]
        signals = dict(db.execute("SELECT detail,count(*) FROM candidate_signals "
                                  "WHERE kind='citation' AND sig_key LIKE 'rfc:%' GROUP BY detail"))
    with wb.reader(grant["token"]) as reader:
        for t in TASKS["tasks"]:
            key, doc = t["id"], t["start"]
            if key in original:
                ref, method = mapped_ref(home, doc, original[key])
            else:
                ref, original[key] = _first_anchor(home, reader, doc, t["query"])
                method = "short"
            if not ref:
                missing.append(key)
                continue
            result = replay(reader, ref, bge)
            rows.append(dict(id=key, mapping=method, ref=ref, targets=t["targets"], **result))
    return dict(passages=passages, rfc_signals=signals, self_docs=self_docs, unmapped=missing,
                summary=summarize(rows), rows=rows)


def identities(home):
    with SourceStore(home, readonly=True).connect() as db:
        return [d for d, in db.execute("SELECT DISTINCT doc_id FROM candidate_signals "
                                       "WHERE kind='citation' AND sig_key LIKE 'rfc:%' "
                                       "AND detail='self' ORDER BY doc_id")]


def report(variants):
    # Compare identical tasks to the external report, without changing any predictions.
    raw = variants["raw"]["rows"]
    common = [r for r in raw if r["id"] != "email_dmarc"]
    return dict(schema="rfc-paths/1", source_sha256=fingerprint(),
                tasks_sha256=sha256(json.dumps(TASKS, sort_keys=True).encode()).hexdigest(),
                raw_common=summarize(common), **variants)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    bge = BGE(args.model)
    original = {}
    variants = {}
    for name in ("short", "clean", "raw"):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            build(home, args.corpus, bge, name)
            variants[name] = audit(home, bge, original)
            if name == "raw":
                identity_check(home, bge, variants)
    print(json.dumps(report(variants), indent=2))


if __name__ == "__main__":
    main()
