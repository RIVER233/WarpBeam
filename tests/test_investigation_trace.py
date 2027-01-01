"""Independently verify split isolation, exact default traces and paired denominators."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_bytes())


class InvestigationTrace(unittest.TestCase):
    def test_holdout(self):
        manifest = read("scripts/investigation_holdout.json")
        files = [d + ".txt" for chain in manifest["chains"] for d in chain]
        self.assertEqual(len(set(files)), 96)
        self.assertCountEqual(manifest["files"], files)
        self.assertFalse(set(files).intersection(read("scripts/rfc_tasks.json")["files"]))

    def test_paired_results(self):
        runs = read("docs/benchmarks/investigation-results.json")
        pins = read("scripts/investigation_baseline.json")
        self.assertEqual(runs.keys(), pins.keys())
        for name, run in runs.items():
            with self.subTest(name=name):
                rows = run["rows"]
                self.assertEqual(len(rows), len({r["id"] for r in rows}))
                self.assertEqual(len(rows), 128 if name == "qa5" else 64 if name[:-1] in ("chains", "reverse") else 24)
                baseline = []
                for row in rows:
                    old = {k: v for k, v in row["results"].items() if k in ("direct", "linear", "one", "two")}
                    baseline.append(dict(row, results=old))
                self.assertEqual(sha256(json.dumps(baseline, sort_keys=True).encode()).hexdigest(), pins[name])
                self.check_score(run["summary"], rows, int(name[-1]))
                if name == "raw5":
                    self.check_score(run["summary"]["common"], [r for r in rows if r["id"] != "email_dmarc"], 5)

    def check_score(self, summary, rows, limit):
        positives = [r for r in rows if r["targets"]]
        self.assertEqual(summary["tasks"], len(positives))
        self.assertEqual(summary["targets"], sum(len(r["targets"]) for r in positives))
        self.assertEqual(summary["facts"], sum(r.get("facts", 0) for r in rows))
        for method, values in summary["methods"].items():
            found = []
            for row in rows:
                result = row["results"][method]
                docs = result["docs"]
                self.assertLessEqual(len(docs), limit)
                self.assertEqual(len(docs), len(set(docs)))
                if row["targets"]:
                    found.append(set(row["targets"]).intersection(docs))
                if "seed" in row:
                    self.assertEqual(docs[0], row["seed"])
                    self.assertTrue(set(result["evidence"]) <= set(range(row["facts"])))
                else:
                    for doc, path in zip(docs, result["paths"], strict=True):
                        self.assertLessEqual(len(path), 2)
                        if path:
                            self.assertEqual(path[-1], doc)
            self.assertEqual(values["hits"], sum(map(len, found)))
            self.assertEqual(values["complete"], sum(s == set(r["targets"]) for s, r in zip(found, positives)))
            if "evidence" in values:
                self.assertEqual(values["evidence"], sum(len(r["results"][method]["evidence"]) for r in rows))
            if "first" in values:
                for i, key in enumerate(("first", "second")):
                    self.assertEqual(values[key], sum(r["targets"][i] in s for s, r in zip(found, positives)))
                self.assertEqual(values["exact_path"], sum(
                    r["targets"] in r["results"][method]["paths"] for r in positives))
                self.assertEqual(values["reverse_paths"], sum(
                    [r["incoming"]] in r["results"][method]["paths"] for r in rows if "incoming" in r))
