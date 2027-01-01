"""Post-evaluation diagnostics only. No new rankings or re-tuned policy."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from bench_reading import PINS, WarpBeam, anchors, build, path_refs, rebuild
from warpbeam import passage_index


def audit(home, model, tasks):
    wb = WarpBeam(home)
    refs = anchors(home)
    token = wb.grant("audit", "papers")["token"]
    result = []
    mode = "linear" if model else "bm25"
    with wb.reader(token) as reader:
        for task in tasks:
            for role in ("seed", "control"):
                ref = refs[task[role]]
                pool = passage_index.search(home, token, [task["query"]], model, anchor=ref, mode=mode,
                                            limit=100, session=reader._service)["results"][0][mode]
                ranks = {h["doc_id"]: i for i, h in enumerate(pool, 1)}
                trace = reader.trace_candidates(ref, task["query"], model, ranking="linked", read_budget=9)
                docs = {h["doc_id"]: h["ref"] for h in trace["documents"]}
                plan = set(trace["review"]["refs"])
                gold = task["gold"]
                missing = [d for d in gold if d in docs and docs[d] not in plan]
                rows = []
                for i, p in enumerate(trace["paths"]):
                    nodes = [s["to_doc"] for s in p["steps"]]
                    rows.append(dict(nodes=nodes, ranks=[ranks.get(d) for d in nodes]))
                known = None
                for p in trace["paths"]:
                    if [s["to_doc"] for s in p["steps"]] == gold and set(gold) <= docs.keys():
                        known = len(set(path_refs(p)) | {docs[d] for d in gold})
                result.append(dict(id=task["seed"], role=role, gold_ranks=[ranks.get(d) for d in gold],
                                   routes=rows, known_answer_refs=known, missed_reads=missing,
                                   unused=9-len(plan), signal=trace["seed_signal"]))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--model", type=Path)
    args = parser.parse_args()
    model = None
    if args.model:
        from warpbeam.local_bge import BGE
        model = BGE(args.model)
    manifest = json.loads(PINS.read_bytes())
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        build(home, rebuild(args.data, manifest), manifest["batches"], model)
        print(json.dumps(audit(home, model, manifest["tasks"])))
