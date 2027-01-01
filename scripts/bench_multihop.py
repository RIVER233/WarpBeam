"""Paired exploratory BM25 replay on a local bench_reading database, copied read-only."""
import argparse
from collections import Counter
import json
from pathlib import Path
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
    for lead in answer["leads"]:
        root = Reference.parse(lead["root"]).doc_id
        reached.add(root)
        for s in lead["steps"]:
            reached.add(s["to_doc"])
            if s.get("direction") == "outgoing":
                pairs.append([s["from_doc"], s["to_doc"]])
    return dict(original_seed=int(seed in reached), matches=len(docs.intersection(gold)),
                reached=len(reached.intersection(gold)),
                both=int(set(gold) <= reached), ordered_citation=int(gold in pairs))


def replay(source, home):
    manifest = json.loads(PINS.read_bytes())
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as src:
        with sqlite3.connect(home / "sources.sqlite") as db:
            src.backup(db)
    refs = anchors(home)
    if {key: Reference.parse(ref).sha256 for key, ref in refs.items()} != manifest["hashes"]:
        raise ValueError("different corpus")
    wb = WarpBeam(home)
    totals = {}
    with wb.reader(wb.grant("mixed", "papers")["token"]) as reader:
        for task in manifest["tasks"]:
            for role in ("seed", "control"):
                for restart in (False, True):
                    start = perf_counter()
                    answer = reader.retrieve(task["query"], ref=refs[task[role]], restart=restart)
                    row = measure(answer, task["gold"], task["seed"])
                    totals.setdefault(f"{role}/{restart}", Counter()).update(
                        **row, n=1, seconds=perf_counter()-start)
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    with TemporaryDirectory() as folder:
        print(json.dumps(replay(parser.parse_args().database, Path(folder)), indent=2))
