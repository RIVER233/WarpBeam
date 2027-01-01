"""Exploratory BM25 replay from a read-only bench_reading or raw RFC database."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import quantiles
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter

from bench_acl_paths import anchors
from bench_reading import PINS
from warpbeam import WarpBeam
from warpbeam.contracts.evidence import Reference


def measure(answer, gold, seed):
    docs = {h["doc_id"] for h in answer["matches"]}
    pairs = []
    reached = set()
    same_route = chain = False
    for lead in answer["leads"]:
        root = Reference.parse(lead["root"]).doc_id
        sequence = [root] + [s["to_doc"] for s in lead["steps"]]
        same_route |= set(gold) <= set(sequence)
        chain |= (sequence == [seed, *gold] and lead["origin"] == "seed"
                  and all(s.get("direction") == "outgoing" for s in lead["steps"]))
        reached.add(root)
        for s in lead["steps"]:
            reached.add(s["to_doc"])
            if s.get("direction") == "outgoing":
                pairs.append([s["from_doc"], s["to_doc"]])
    first = answer["leads"][:1]
    top = {s["to_doc"] for r in first for s in r["steps"]}
    top.update(Reference.parse(r["root"]).doc_id for r in first)
    return dict(original_seed=int(seed in reached), matches=len(docs.intersection(gold)),
                same_route=int(same_route), chain=int(chain), first_both=int(set(gold) <= top),
                reached=len(reached.intersection(gold)),
                both=int(set(gold) <= reached), ordered_citation=int(gold in pairs))


def copy_store(source, home):
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as src:
        with sqlite3.connect(home / "sources.sqlite") as db:
            src.backup(db)


def rfc_check(home):
    """Transfer check on existing RFC queries with trusted seeds, no tuning."""
    audit = PINS.parents[1] / "docs" / "benchmarks" / "rfc-paths.json"
    refs = {row["id"]: row["ref"] for row in json.loads(audit.read_bytes())["raw"]["rows"]}
    data = json.loads(PINS.with_name("rfc_tasks.json").read_bytes())
    expected = {Path(name).stem: pin["sha256"] for name, pin in data["files"].items()}
    with sqlite3.connect(home / "sources.sqlite") as db:
        hashes = {k: json.loads(ev)["sha256"] for k, ev in db.execute(
            "SELECT doc_id,event FROM heads WHERE source_id='rfcs' AND payload IS NOT NULL")}
    if hashes != expected:
        raise ValueError("different RFC corpus")
    wb = WarpBeam(home)
    counts = {}
    with wb.reader(wb.grant("mixed", "rfcs")["token"]) as reader:
        for task in data["tasks"]:
            if not task["targets"]:
                continue
            ref = refs[task["id"]]
            if Reference.parse(ref).doc_id != task["start"]:
                raise ValueError("wrong RFC anchor")
            for restart in (False, True, "adaptive"):
                answer = reader.retrieve(task["query"], ref=ref, restart=restart)
                row = measure(answer, task["targets"], task["start"])
                counts.setdefault(str(restart), Counter()).update(
                    tasks=1, targets=len(task["targets"]), reached=row["reached"], complete=row["both"])
    return counts


def replay(home):
    manifest = json.loads(PINS.read_bytes())
    refs = anchors(home)
    if {key: Reference.parse(ref).sha256 for key, ref in refs.items()} != manifest["hashes"]:
        raise ValueError("different corpus")
    wb = WarpBeam(home)
    totals, times, paired, centers = {}, {}, {}, Counter()
    with wb.reader(wb.grant("mixed", "papers")["token"]) as reader:
        for task in manifest["tasks"]:
            endpoints = {}
            for role in ("seed", "control"):
                rows = {}
                initial = None
                for restart in (False, True, "adaptive"):
                    start = perf_counter()
                    answer = reader.retrieve(task["query"], ref=refs[task[role]], restart=restart)
                    key = f"{role}/{restart}"
                    times.setdefault(key, []).append((perf_counter()-start)*1000)
                    if initial is not None and initial != answer["matches"]:
                        raise ValueError("independent query ranking changed")
                    initial = answer["matches"]
                    if restart == "adaptive" and answer["centers"]:
                        last = answer["centers"][-1]
                        for kind in ("ref", "frontier_ref"):
                            if last[kind]:
                                endpoint = Reference.parse(last[kind]).doc_id
                                endpoints[role, kind] = endpoint
                                centers[f"{role}/{kind}_on_target"] += endpoint in task["gold"]
                    row = rows[restart] = measure(answer, task["gold"], task["seed"])
                    totals.setdefault(key, Counter()).update(**row, n=1, expanded=answer["expanded"])
                for base in (False, True):
                    diff = paired.setdefault(f"{role}/vs_{base}", Counter())
                    for field in ("both", "same_route", "ordered_citation", "chain", "first_both"):
                        delta = rows["adaptive"][field] - rows[base][field]
                        diff[field + "_won"] += delta > 0
                        diff[field + "_lost"] += delta < 0
            for kind in ("ref", "frontier_ref"):
                doc = endpoints.get(("seed", kind))
                if doc and doc == endpoints.get(("control", kind)):
                    centers[kind + "_same"] += 1
                    centers[kind + "_same_on_target"] += doc in task["gold"]
    for key, values in times.items():
        totals[key].update(avg_ms=round(sum(values)/len(values)),
                           p95_ms=round(quantiles(values, n=20, method="inclusive")[18]))
    return dict(totals=totals, paired=paired, centers=centers)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--rfc", action="store_true", help="use the raw bench_rfc_paths store instead")
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        home = Path(folder)
        copy_store(args.database, home)
        print(json.dumps(rfc_check(home) if args.rfc else replay(home), indent=2))
