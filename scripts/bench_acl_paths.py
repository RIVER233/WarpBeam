"""Run the paired ACL investigation protocol. Local data and disposable stores only."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from reproduce import fingerprint
from warpbeam import WarpBeam, passage_index
from warpbeam.contracts.evidence import Reference
from warpbeam.store import SourceStore

MANIFEST = json.loads(Path(__file__).with_name("acl_paths.json").read_bytes())


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def sample(root, fold):
    raw = (root / (fold + ".json")).read_bytes()
    if sha256(raw).hexdigest() != MANIFEST[fold]["sha256"]:
        raise ValueError("unexpected split")
    return json.loads(raw)


def build(home, data, model):
    wb = WarpBeam(home)
    for key, doc in data["docs"].items():
        wb.ingest_text("papers", key, 1, doc["text"])
    wb.sync_candidates("papers")
    if model is not None:
        wb.sync_passage_vectors("papers", model)


def anchors(home):
    with SourceStore(home, readonly=True).connect() as db:
        return {doc: str(Reference("papers", doc, 1, json.loads(event)["sha256"], chunk))
                for doc, event, chunk in db.execute(
                    "SELECT h.doc_id,h.event,p.chunk_id FROM heads h JOIN passages p "
                    "ON h.source_id=p.domain AND h.doc_id=p.doc_id AND h.revision=p.revision "
                    "WHERE h.source_id='papers' AND p.ordinal=0")}


def graph_control(data, seed, ranking):
    """Strong metadata control. Use every outgoing edge, never the gold pair or citation sentences."""
    g = data["docs"]
    pairs = [(b, c) for b in g[seed]["cites"] for c in g[b]["cites"] if c != seed]
    scores = {d: 1 / i for i, d in enumerate(ranking, 1)}
    pairs.sort(key=lambda p: -sum(scores.get(d, 0) for d in p))
    reachable = set(g[seed]["cites"]).union(*(g[b]["cites"] for b in g[seed]["cites"]))
    order = sorted(ranking, key=lambda d: d not in reachable)
    return dict(docs=order[:5], paths=[list(p) for p in pairs[:2]])


def pack(reader, seed, answer, data, trial):
    if trial:
        hits = answer["documents"]
        paths = [p["steps"] for p in answer["paths"]]
    else:
        hits = answer["results"]
        paths = [h["path"] for h in hits if h["hops"] == 2][:2]
    docs = [h["doc_id"] for h in hits]
    if len(docs) > 5 or seed in docs or len(set(docs)) != len(docs) or len(paths) > 2:
        raise ValueError("budget or duplicate")
    refs = {h.get("match_ref", h["ref"]) for h in hits}
    targets, valid, costs = [], [], []
    for path in paths:
        if len(path) != 2:
            raise ValueError("unexpected depth")
        src, ok = seed, True
        for step in path:
            dest = step["to_doc"]
            if step["from_doc"] != src:
                raise ValueError("discontinuous path")
            doi = data["docs"][dest]["text"].split()[0]
            ok &= dest in data["docs"][src]["cites"]
            for side in ("from_ref", "to_ref"):
                ref = step[side]
                refs.add(ref)
                if Reference.parse(ref).doc_id != (src if side == "from_ref" else dest):
                    raise ValueError("wrong document")
                ok &= doi in reader.resolve(ref)["text"].split()
            src = dest
        targets.append([step["to_doc"] for step in path])
        valid.append(ok)
        costs.append(len(refs))
    if len(refs) > 13:
        raise ValueError("reading budget")
    return dict(docs=docs, paths=targets, valid=valid, reads=len(refs), costs=costs,
                size=len(json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode()))


def run(home, data, model, trial):
    wb = WarpBeam(home)
    token = wb.grant("bench", "papers")["token"]
    refs = anchors(home)
    if refs.keys() != data["docs"].keys():
        raise ValueError("document inventory mismatch")
    rows, timings = [], {}
    with wb.reader(token) as reader:
        for task in data["tasks"]:
            for role in ("seed", "control"):
                seed, q = task[role], task["query"]
                ref = refs[seed]
                out = {}
                if not trial:
                    mode = "linear" if model else "bm25"
                    pool = passage_index.search(home, token, [q], model, mode=mode, limit=100,
                                                anchor=ref, session=reader._service)
                    ranking = [h["doc_id"] for h in pool["results"][0][mode]]
                    out["metadata"] = graph_control(data, seed, ranking)
                modes = ("text", "linked") if trial else ("zero", "explore", "balanced")
                for key in modes:
                    start = perf_counter()
                    if trial:
                        answer = reader.trace_candidates(ref, q, model, limit=5, path_limit=2, ranking=key)
                    else:
                        answer = reader.investigate(ref, model, query=q, limit=5, hops=0 if key == "zero" else 2,
                                                    ranking="explore" if key == "zero" else key)
                    elapsed = (perf_counter()-start)*1000
                    timings.setdefault(key, []).append(elapsed)
                    out[key] = pack(reader, seed, answer, data, trial)
                rows.append(dict(id=task["seed"], role=role, seed=seed, gold=task["gold"], methods=out))
    return dict(source=fingerprint(), rows=rows, median_ms={k: round(median(v), 2) for k, v in timings.items()})


def score(rows, role, method):
    total = dict(hits=0, complete=0, top3=0, path=0, first=0, joint=0, paths=0)
    reads, sizes = [], []
    for r in rows:
        if r["role"] != role:
            continue
        v, gold = r["methods"][method], r["gold"]
        docs = v["docs"]
        found = set(docs).intersection(gold)
        total["hits"] += len(found)
        total["complete"] += len(found) == 2
        total["top3"] += len(set(docs[:3]).intersection(gold))
        total["paths"] += len(v["paths"])
        correct = [p == gold and ok for p, ok in zip(v["paths"], v.get("valid", [True]*2))]
        total["path"] += any(correct)
        total["first"] += any(correct[:1])
        total["joint"] += any(correct) and len(found) == 2
        if "reads" in v:
            reads.append(v["reads"])
            sizes.append(v["size"])
            total["valid"] = total.get("valid", 0) + sum(v["valid"])
            for budget in (7, 9):
                key = "path" + str(budget)
                total[key] = total.get(key, 0) + any(
                    ok and cost <= budget for ok, cost in zip(correct, v["costs"], strict=True))
    if reads:
        total.update(mean_reads=round(sum(reads)/len(reads), 2), median_bytes=median(sizes))
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("fold", choices=["dev", "test"])
    parser.add_argument("--model", type=Path)
    parser.add_argument("--trial", action="store_true")
    args = parser.parse_args()
    model = None
    if args.model:
        from warpbeam.local_bge import BGE
        model = BGE(args.model)
    data = sample(args.data, args.fold)
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        build(home, data, model)
        print(json.dumps(run(home, data, model, args.trial)))


if __name__ == "__main__":
    main()
