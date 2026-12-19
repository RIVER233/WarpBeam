"""G01 offline retrieval controls. Direct execution emits a report, never updates gold."""
import hashlib
import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from warpbeam.benchmark import build
from warpbeam.contracts import Event, SourceError
from warpbeam.store import SourceStore

ROOT = Path(__file__).resolve().parent / "fixtures" / "graph"
LIMIT = 3


def load(name):
    return json.loads((ROOT / (name + ".json")).read_text(encoding="utf8"))


def corpora():
    # A passage is a reading unit. Never index annotations, prompts or metadata.
    return {
        "synthetic": load("synthetic")["documents"],
        "literature": {
            doc: " […] ".join(part["quote"] for part in record["excerpts"])
            for doc, record in load("papers")["papers"].items()
        },
    }


def anchors(store, docs):
    """Bind each unique document to a real reference and check the whole passage."""
    refs = {}
    for doc, body in docs.items():
        # A lexical probe uses the first token, which need not be unique.
        token = body.split()[0].strip(".,")
        hits = store.search(token, domain="lab", limit=50)["results"]
        hit, = [item for item in hits if item["doc_id"] == doc]
        resolved = store.resolve(hit["ref"], domain="lab")
        if hit["revision"] != 1 or resolved.get("text") != body:
            raise ValueError("unresolved input " + doc)
        refs[doc] = hit["ref"]
    return refs


def question_rank(store, question):
    """Fuse lexical rankings of distinct question terms without corpus-specific aliases."""
    stop = set("a an and are at by for from in is it of on or the this to was were where which with".split())
    terms = dict.fromkeys(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", question.casefold()))
    scores = {}
    for term in terms:
        if term in stop:
            continue
        hits = store.search(term, domain="lab", limit=50)["results"]
        for rank, hit in enumerate(hits, 1):
            doc = hit["doc_id"]
            scores[doc] = scores.get(doc, 0.0) + 1 / (60 + rank)
    return sorted(scores, key=lambda d: (-scores[d], d))


def retrieve(store, query, follow, question):
    """Fixed user-assisted reformulation, with no target IDs or gold in scope."""
    first = store.search(query, domain="lab", limit=LIMIT)["results"]
    single = [r["doc_id"] for r in first]
    guided = single[:1]
    if first and follow:
        if follow.casefold() not in first[0]["snippet"].casefold():
            raise ValueError("follow-up absent from first result")
        for row in store.search(follow, domain="lab", limit=LIMIT)["results"]:
            if row["doc_id"] not in guided:
                guided.append(row["doc_id"])
            if len(guided) == LIMIT:
                break
    result = {"single": single, "guided": guided}
    if question is not None:
        # Same reading budget. Keep the seed and use the question to rank the rest.
        order = question_rank(store, question)
        result["question"] = list(dict.fromkeys(single[:1] + order))[:LIMIT]
    return result


def run():
    prompts = load("queries")
    results, refs = {}, {}
    for name, docs in corpora().items():
        with tempfile.TemporaryDirectory() as tmp:
            store = build(Path(tmp), {"documents": docs, "withdraw": []})
            refs[name] = anchors(store, docs)
            for case in prompts:
                if case["corpus"] == name:
                    question = case["question"] if name == "literature" else None
                    results[case["id"]] = retrieve(store, case["query"], case["follow"], question)

    # Scoring begins only after both rankings are final.
    gold = load("gold")
    modes = ("single", "guided", "question")
    total = {"targets": 0, **dict.fromkeys(modes, 0)}
    false_hits = dict.fromkeys(modes, 0)
    for case in prompts:
        key = case["id"]
        row = results[key]
        truth = gold["cases"][key]
        targets = truth["targets"]
        if row["single"][:1] != ([truth["seed"]] if truth["seed"] else []):
            raise ValueError("unexpected first result for " + key)
        if not set(targets).issubset(refs[case["corpus"]]):
            raise ValueError("unknown target for " + key)
        row["missed"] = {mode: [d for d in targets if d not in row[mode]]
                         for mode in row}
        if case["corpus"] == "literature":
            total["targets"] += len(targets)
            for mode in modes:
                if not targets and row[mode]:
                    false_hits[mode] += 1
                total[mode] += len(targets) - len(row["missed"][mode])
    digests = {}
    for name in ("queries", "gold", "papers", "synthetic"):
        canonical = json.dumps(load(name), sort_keys=True, ensure_ascii=False)
        digests[name] = hashlib.sha256(canonical.encode()).hexdigest()
    return {"schema": "g01/1", "input_sha256": digests, "budget": LIMIT,
            "literature_target_hits": total, "negative_questions_with_hits": false_hits,
            "results": results, "refs": refs}


class GraphFixture(unittest.TestCase):
    def test_offline_replay(self):
        with patch("socket.socket.connect", side_effect=AssertionError):
            report = run()
            self.assertEqual(report, load("baseline"))
            self.assertEqual(report, run())
        self.assertEqual(report["results"]["N01"]["single"], [])
        self.assertEqual(report["results"]["N01"]["guided"], [])

    def test_inputs_and_attribution(self):
        papers = load("papers")["papers"]
        self.assertEqual(len(papers), 11)
        self.assertEqual(len({p["doi"] for p in papers.values()}), len(papers))
        for item in papers.values():
            self.assertRegex(item["doi"], r"^10\.3390/[a-z]+[0-9]+$")
            self.assertTrue(item["authors"] and item["citation"])
            self.assertTrue(item["url"].startswith("https://www.mdpi.com/"))
            self.assertEqual(item["license"], "https://creativecommons.org/licenses/by/4.0/")
            self.assertTrue(item["excerpts"])
            for span in item["excerpts"]:
                self.assertIn(span["section"], ("Abstract", "Keywords"))
                self.assertTrue(span["quote"].strip())
        prompts = load("queries")
        gold = load("gold")
        self.assertEqual(len(prompts), len(gold["cases"]))
        self.assertEqual({p["id"] for p in prompts}, set(gold["cases"]))
        self.assertEqual(set(gold["graph_expectations"]), {f"F{i:02}" for i in range(1, 9)})
        for prompt in prompts:
            truth = gold["cases"][prompt["id"]]
            self.assertNotIn(truth["seed"], truth["targets"])
            self.assertEqual(len(set(truth["targets"])), len(truth["targets"]))
            self.assertLess(len(truth["targets"]), LIMIT)
            self.assertNotIn("targets", prompt)
            if prompt["id"] != "N01":
                self.assertTrue(truth["seed"] and truth["targets"] and prompt["follow"])

    def test_path_spans_and_disambiguation(self):
        docs = corpora()["synthetic"]
        gold = load("gold")
        with tempfile.TemporaryDirectory() as tmp:
            store = build(Path(tmp), {"documents": docs, "withdraw": []})
            refs = anchors(store, docs)
            self.assertEqual({p["id"] for p in gold["paths"]}, {"A-B", "A-C"})
            for path in gold["paths"]:
                self.assertEqual(path["nodes"], ["spectral", "K", "life"])
                self.assertEqual([s["doc"] for s in path["steps"]], path["id"].split("-"))
                for step in path["steps"]:
                    doc = step["doc"]
                    self.assertEqual(store.status("lab", doc)["revision"], step["revision"])
                    text = store.resolve(refs[doc])["text"]
                    self.assertIn(gold["same_definition"], text)
                    self.assertEqual(text[step["start"]:step["end"]], step["quote"])
                    self.assertIn("K", step["quote"])
                last = path["steps"][-1]["quote"]
                self.assertEqual("未观察到" in last, path["interpretation"] == "no_observed_association")
            self.assertIn(gold["different_definition"], docs["D"])
            self.assertNotIn(gold["same_definition"], docs["D"])
            self.assertNotIn("谱方法", docs["B"] + docs["C"] + docs["D"])

    def test_endpoint_changes_and_restore(self):
        docs = corpora()["synthetic"]
        for doc, replacement in load("synthetic")["revisions"].items():
            with self.subTest(doc=doc), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                objects = base / "objects"
                objects.mkdir()
                store = build(base / "home", {"documents": docs, "withdraw": []})
                refs = anchors(store, docs)
                original = Event.parse(store.status("lab", doc))
                for body in (docs[doc], replacement):
                    data = body.encode()
                    (objects / hashlib.sha256(data).hexdigest()).write_bytes(data)
                self.assertEqual(store.ingest(original, objects), "duplicate")
                changed = replace(original, revision=2, sha256=hashlib.sha256(replacement.encode()).hexdigest())
                store.ingest(changed, objects)
                stale = {"schema": "resolve/1", "status": "stale", "http_status": 409}
                self.assertEqual(store.resolve(refs[doc]), stale)
                new_ref, = [h["ref"] for h in store.search("J")["results"]]
                self.assertEqual(store.resolve(new_ref)["text"], replacement)
                store.apply(replace(changed, revision=3, operation="withdraw"), objects)
                store = SourceStore(base / "home")
                self.assertEqual(store.search("J")["results"], [])
                self.assertEqual(store.resolve(new_ref), stale)
                store.ingest(replace(original, revision=4), objects)
                with self.assertRaisesRegex(SourceError, "stale"):
                    store.ingest(original, objects)
                self.assertEqual(store.resolve(refs[doc]), stale)
                self.assertEqual(store.resolve(new_ref), stale)
                restored, = [h for h in store.search("K")["results"] if h["doc_id"] == doc]
                self.assertEqual(restored["revision"], 4)
                self.assertEqual(store.resolve(restored["ref"])["text"], docs[doc])
                for other in docs.keys() - {doc}:
                    self.assertEqual(store.resolve(refs[other])["text"], docs[other])


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, ensure_ascii=True))
