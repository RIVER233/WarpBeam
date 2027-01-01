"""Reproduce reading quality and cost on a frozen article set. No network access."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from bench_acl_paths import anchors, digest, fingerprint
from prepare_reading import rebuild
from warpbeam import WarpBeam
from warpbeam.contracts.evidence import Reference

PINS = Path(__file__).with_name("reading_tasks.json")


def build(home, docs, batches, model):
    wb = WarpBeam(home)
    for batch in batches:
        for key in batch:
            wb.ingest_text("papers", key, 1, docs[key]["text"])
        if model:
            wb.sync_passage_vectors("papers", model)
    wb.sync_candidates("papers")


def path_refs(path):
    return list(dict.fromkeys(s[k] for s in path["steps"] for k in ("from_ref", "to_ref")))


def baseline(answer, mode, limit):
    docs, paths = answer["documents"], answer["paths"]
    chosen = []
    if mode == "route" and paths:
        chosen = path_refs(paths[0])
        nodes = [s["to_doc"] for s in paths[0]["steps"]]
        docs = sorted(docs, key=lambda d: d["doc_id"] not in nodes)
    for d in docs:
        if d["ref"] not in chosen and len(chosen) < limit:
            chosen.append(d["ref"])
    for p in paths:
        additions = [ref for ref in path_refs(p) if ref not in chosen]
        if len(chosen) + len(additions) <= limit:
            chosen.extend(additions)
    return chosen


def measure(reader, seed, answer, plan, limit, records):
    docs, paths = answer["documents"], answer["paths"]
    if len(docs) > 5 or len(paths) > 2 or len(plan) > limit or len(set(plan)) != len(plan):
        raise ValueError("budget violated")
    body = {}

    def check(ref, doc):
        parsed = Reference.parse(ref)
        if parsed.domain != "papers" or parsed.doc_id != doc:
            raise ValueError("misbound reference")
        if ref not in body:
            value = reader.resolve(ref)
            if value["status"] != "ok":
                raise ValueError("unresolved")
            body[ref] = value["text"]
        return body[ref]

    for hit in docs:
        check(hit["ref"], hit["doc_id"])
    routes = []
    for path in paths:
        current, nodes = seed, []
        for step in path["steps"]:
            target = step["to_doc"]
            if step["from_doc"] != current or step["direction"] != "outgoing":
                raise ValueError("invalid step")
            src, dst = check(step["from_ref"], current), check(step["to_ref"], target)
            doi = records[target]["doi"]
            if doi not in records[current]["cites"] or any(doi not in s.lower() for s in (src, dst)):
                raise ValueError("citation not witnessed")
            nodes.append(target)
            current = target
        if len(nodes) != 2:
            raise ValueError("invalid path depth")
        routes.append(nodes)
    if not set(plan) <= body.keys():
        raise ValueError("foreign reference")
    return dict(docs=[d["doc_id"] for d in docs], paths=routes,
                read=[d["doc_id"] for d in docs if d["ref"] in plan],
                verified=[p for p, path in zip(routes, paths, strict=True) if set(path_refs(path)) <= set(plan)],
                refs=len(plan), chars=sum(len(body[r]) for r in plan),
                plan=digest(plan)[:16])


def run(home, records, tasks, model, trial=False):
    wb = WarpBeam(home)
    token = wb.grant("bench", "papers")["token"]
    refs = anchors(home)
    if refs.keys() != records.keys():
        raise ValueError("different corpus")
    rows = []
    with wb.reader(token) as reader:
        for task in tasks:
            for role in ("seed", "control"):
                seed = task[role]
                args = (refs[seed], task["query"], model)
                methods = {}
                if trial:
                    for mode in ("linked", "adaptive"):
                        for budget in (7, 9):
                            answer = reader.trace_candidates(*args, ranking=mode, read_budget=budget)
                            plan = answer["review"]["refs"]
                            v = measure(reader, seed, answer, plan, budget, records)
                            v["signal"] = answer["seed_signal"]
                            methods[mode + str(budget)] = v
                else:
                    text = reader.trace_candidates(*args, ranking="text", path_limit=0)
                    methods["text"] = measure(reader, seed, text, baseline(text, "docs", 5), 5, records)
                    linked = reader.trace_candidates(*args, ranking="linked")
                    for order, budget in [("docs", 13), ("docs", 7), ("docs", 9), ("route", 7), ("route", 9)]:
                        refs_to_read = baseline(linked, order, budget)
                        methods[order + str(budget)] = measure(reader, seed, linked, refs_to_read, budget, records)
                rows.append(dict(id=task["seed"], role=role, seed=seed, gold=task["gold"], methods=methods))
    return dict(source=fingerprint(), rows=rows)


def score(rows, role, method):
    total = dict(raw_hits=0, raw_path=0, hits=0, path=0, joint=0, reviews=0, refs=0, chars=0)
    n = 0
    for row in rows:
        if row["role"] != role:
            continue
        n += 1
        v = row["methods"][method]
        gold = row["gold"]
        total["raw_hits"] += len(set(gold).intersection(v["docs"]))
        total["raw_path"] += gold in v["paths"]
        hits = len(set(gold).intersection(v["read"]))
        total["hits"] += hits
        total["path"] += gold in v["verified"]
        total["joint"] += hits == 2 and gold in v["verified"]
        total["reviews"] += bool(v["verified"])
        for k in ("refs", "chars"):
            total[k] += v[k]
    return dict(n=n, **total)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--trial", action="store_true")
    args = parser.parse_args()
    model = None
    if args.model:
        from warpbeam.local_bge import BGE
        model = BGE(args.model)
    manifest = json.loads(PINS.read_bytes())
    records = rebuild(args.data, manifest)
    with TemporaryDirectory() as folder:
        home = Path(folder)
        build(home, records, manifest["batches"], model)
        print(json.dumps(run(home, records, manifest["tasks"], model, args.trial)))


if __name__ == "__main__":
    main()
