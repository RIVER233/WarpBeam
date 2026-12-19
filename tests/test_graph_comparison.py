"""G05 offline comparison. Graph construction sees only excerpts and a topic vocabulary."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from time import perf_counter

from warpbeam.benchmark import build
from warpbeam.graph import Link, Span
from warpbeam.graph_explore import explore

from test_graph import accept
from test_graph_fixture import LIMIT, anchors, corpora, load, question_rank, run
from test_graph_view import reader

# Curated on this development set. Exact terms only, no inferred synonymy.
TOPICS = ("spectral methods", "PSD", "kurtosis", "acoustic emission", "bending",
          "concrete", "fatigue", "calm ratio", "crack", "measurements", "loading")


def index(home, docs):
    store = build(home, {"documents": docs, "withdraw": []})
    refs = anchors(store, docs)
    links = 0
    for doc, body in docs.items():
        for topic in TOPICS:
            hit = re.search(r"\b" + re.escape(topic) + r"\b", body, re.I)
            if hit is None:
                continue
            term = Span(hit.group(), hit.start())
            node = "term." + topic.replace(" ", "-")
            for left, right, keys in ((doc, node, {"right_key": term}),
                                      (node, doc, {"left_key": term})):
                accept(home, Link(left, right, "mentions", refs[doc], refs[doc],
                                  (term,), "fixture", **keys))
                links += 1
    return store, refs, links


def compare():
    rows = {}
    elapsed = []
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        store, refs, links = index(home, corpora()["literature"])
        token = reader(home)
        for case in load("queries"):
            if case["corpus"] != "literature":
                continue
            started = perf_counter()
            seed = [r["doc_id"] for r in store.search(case["query"], domain="lab", limit=1)["results"]]
            bridges = {}
            if seed:
                result = explore(home, token, seed[0], limit=50)
                if result["exhausted"] or result["truncated"]:
                    raise ValueError("incomplete comparison")
                for path in result["paths"]:
                    first, bridge, last = path["nodes"]
                    a, b = path["steps"]
                    if (first != seed[0] or a["source"] != refs[first] or b["source"] != refs[last]
                            or a["evidence"][0]["text"].casefold() != b["evidence"][0]["text"].casefold()):
                        raise ValueError("invalid path")
                    bridges.setdefault(last, []).append(bridge)
            shared = sorted(bridges, key=lambda d: (-len(bridges[d]), d))
            order = question_rank(store, case["question"])
            reranked = [d for d in order if d in bridges]
            reranked.extend(d for d in shared if d not in reranked)
            elapsed.append((perf_counter() - started) * 1000)
            rows[case["id"]] = {"shared": (seed + shared)[:LIMIT],
                                "filtered": (seed + reranked)[:LIMIT], "bridges": bridges}

    controls = run()
    gold = load("gold")["cases"]
    hits = {"shared": 0, "filtered": 0}
    for key, row in rows.items():
        targets = set(gold[key]["targets"])
        for method in hits:
            hits[method] += len(targets.intersection(row[method]))
        row["question"] = controls["results"][key]["question"]
        row["gained"] = sorted(targets.intersection(row["filtered"]).difference(row["question"]))
        row["lost"] = sorted(targets.intersection(row["question"]).difference(row["filtered"]))
    return {"schema": "g05/1", "budget": LIMIT, "links": links, "hits": hits,
            "controls": controls["literature_target_hits"], "results": rows}, elapsed


class Comparison(unittest.TestCase):
    def test_replay(self):
        report, _ = compare()
        self.assertEqual(report, load("comparison"))
        self.assertEqual(report["results"]["N01"]["filtered"], [])


if __name__ == "__main__":
    report, elapsed = compare()
    print(json.dumps({"comparison": report, "milliseconds": elapsed}, indent=2))
