"""Frozen investigation benchmark. Read local checksum-pinned inputs, create fresh stores."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from reproduce import fingerprint
from warpbeam import WarpBeam, candidates
from warpbeam.contracts.evidence import Reference
from warpbeam.store import SourceStore

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads(Path(__file__).with_name("investigation_holdout.json").read_bytes())


def digest(data):
    return sha256(data).hexdigest()


def checked(path, pin):
    raw = path.read_bytes()
    if digest(raw) != pin:
        raise ValueError(path.name)
    return raw.decode("utf-8").replace("\r\n", "\n")


def article(title):
    return "wiki-" + digest(title.encode())[:16]


def prepare(home, data, suite, model):
    wb = WarpBeam(home)
    if suite == "qa":
        sample = json.loads(checked(data / "hotpot.json", MANIFEST["hotpot"]))
        for title, sentences in sample["docs"].items():
            wb.ingest_text("qa", article(title), 1, title + "\n" + "".join(sentences))
        wb.sync_candidates("qa")
        wb.sync_passage_vectors("qa", model)
    elif suite in ("chains", "reverse"):
        for i, (name, pin) in enumerate(sorted(MANIFEST["files"].items())):
            doc = Path(name).stem
            if suite == "reverse":
                doc = f"d{999-i}-{doc}"
            wb.ingest_text("rfcs", doc, 1, checked(data / name, pin))
        wb.sync_candidates("rfcs")
    else:
        from bench_rfc_paths import build
        build(home, data, model, suite)


def anchors(home):
    # No target ID, gold path, keyword or query used to pick a passage.
    refs = {}
    with SourceStore(home, readonly=True).connect() as db:
        for doc, event in db.execute("SELECT doc_id,event FROM heads WHERE source_id='rfcs'"):
            chunks = candidates._chunks(db, "rfcs", doc, 1)
            cid = next((c for _, c, text in chunks if len(text) >= 100), chunks[0][1])
            refs[doc.split("-")[-1]] = str(Reference("rfcs", doc, 1, json.loads(event)["sha256"], cid))
    return refs


def cases(home, data, suite, reader, model):
    if suite == "qa":
        sample = json.loads(checked(data / "hotpot.json", MANIFEST["hotpot"]))
        for task in sample["tasks"]:
            query = task["query"]
            direct = reader.search_passages([query], model, mode="linear", limit=5)["results"][0]["linear"]
            facts = [(article(t), sample["docs"][t][j].strip()) for t, j in task["labels"]]
            yield dict(id=task["id"], kind=task["kind"], ref=direct[0]["ref"], query=query,
                       targets=sorted({d for d, s in facts}), direct=direct, facts=facts)
    elif suite in ("chains", "reverse"):
        refs = anchors(home)
        for a, b, c in MANIFEST["chains"]:
            yield dict(id=a, ref=refs[a], targets=[b, c])
            yield dict(id=c, ref=refs[c], targets=[], incoming=b)
    else:
        trace = json.loads((ROOT / "docs/benchmarks/rfc-paths.json").read_bytes())
        for row in trace[suite]["rows"]:
            yield dict(id=row["id"], ref=row["ref"], targets=row["targets"], expected=row["docs"])


def measure(reader, model, task, limit, trial, times):
    qa = "query" in task
    if trial:
        methods = [("balanced", 2, dict(ranking="balanced"))]
        if qa:
            methods += [("query0", 0, dict(query=task["query"])),
                        ("query2", 2, dict(query=task["query"], ranking="balanced"))]
    else:
        methods = [(name, h, {}) for h, name in enumerate(("linear", "one", "two"))]
    row = dict(id=task["id"], targets=task["targets"], results={})
    if qa:
        row.update(kind=task["kind"], facts=len(task["facts"]), seed=task["direct"][0]["doc_id"])
    if "incoming" in task:
        row["incoming"] = task["incoming"]
    for name, hops, options in methods:
        start = perf_counter()
        out = reader.investigate(task["ref"], model, hops=hops, limit=limit-int(qa), **options)
        times.setdefault(name, []).append(1000 * (perf_counter()-start))
        hits = out["results"]
        if qa:
            hits = [task["direct"][0]] + hits
            if not trial:
                row["results"]["direct"] = evidence(reader, task, task["direct"])
            result = evidence(reader, task, hits)
        else:
            docs = [r["doc_id"].split("-")[-1] for r in hits]
            if not trial and "expected" in task and docs != task["expected"][name]:
                raise ValueError("development rankings drifted")
            paths = [[s["to_doc"].split("-")[-1] for s in r["path"]] for r in hits]
            result = dict(docs=docs, paths=paths)
        if len(result["docs"]) > limit or len(set(result["docs"])) != len(result["docs"]):
            raise ValueError("budget or duplicate")
        row["results"][name] = result
    return row


def evidence(reader, task, hits):
    def norm(s):
        return " ".join(s.split())

    texts = {h["doc_id"]: norm(reader.resolve(h.get("match_ref", h["ref"]))["text"]) for h in hits}
    found = [i for i, (doc, s) in enumerate(task["facts"]) if norm(s) in texts.get(doc, "")]
    return dict(docs=[h["doc_id"] for h in hits], evidence=found,
                linked=sum(bool(h.get("path")) for h in hits))


def score(rows):
    pos = [r for r in rows if r["targets"]]
    controls = [r for r in rows if "incoming" in r]
    summary = dict(tasks=len(pos), targets=sum(len(r["targets"]) for r in pos),
                   facts=sum(r.get("facts", 0) for r in pos), controls=len(controls), methods={})
    for name in rows[0]["results"]:
        hits = complete = first = second = path = facts = linked = 0
        for row in pos:
            result = row["results"][name]
            gold = row["targets"]
            found = set(gold).intersection(result["docs"])
            hits += len(found)
            complete += len(found) == len(gold)
            facts += len(result.get("evidence", []))
            linked += result.get("linked", 0)
            if controls:
                first += gold[0] in found
                second += gold[1] in found
                path += gold in result["paths"]
        item = dict(hits=hits, complete=complete)
        if controls:
            item.update(first=first, second=second, exact_path=path,
                        reverse_paths=sum([r["incoming"]] in r["results"][name]["paths"] for r in controls))
        if summary["facts"]:
            item.update(evidence=facts, linked=linked)
        summary["methods"][name] = item
    return summary


def run(home, data, suite, model, trial=False, limit=5):
    wb = WarpBeam(home)
    grant = wb.grant("bench", "qa" if suite == "qa" else "rfcs")
    times, rows = {}, []
    with wb.reader(grant["token"]) as reader:
        for task in cases(home, data, suite, reader, model):
            rows.append(measure(reader, model, task, limit, trial, times))
    return dict(source=fingerprint(), rows=rows, summary=score(rows),
                median_ms={k: round(median(v), 3) for k, v in times.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["short", "clean", "raw", "qa", "chains", "reverse"])
    parser.add_argument("data", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--trial", action="store_true")
    parser.add_argument("--limit", type=int, choices=(2, 5), default=5)
    args = parser.parse_args()
    model = None
    if args.suite not in ("chains", "reverse"):
        if args.limit != 5:
            parser.error("limit 2 only applies to RFC chains")
        from warpbeam.local_bge import BGE
        model = BGE(args.model)
    with TemporaryDirectory() as folder:
        home = Path(folder)
        prepare(home, args.data, args.suite, model)
        print(json.dumps(run(home, args.data, args.suite, model, args.trial, args.limit)))


if __name__ == "__main__":
    main()
