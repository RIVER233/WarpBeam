"""Offline audit of published ACL samples, ordered traces and citation budgets."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "scripts/acl_paths.json").read_bytes())
PINS = json.loads((ROOT / "scripts/acl_baseline.json").read_bytes())


class CitationTrace(unittest.TestCase):
    def test_isolated_labels_and_folds(self):
        for i, (name, count) in enumerate([("dev", 32), ("test", 96)]):
            tasks = MANIFEST[name]["tasks"]
            self.assertEqual(len(tasks), count)
            labels = [d for t in tasks for d in [t["seed"], *t["gold"]]]
            self.assertEqual(len(set(labels)), 3*count)
            for task in tasks:
                self.assertIn(task["control"], labels)
                self.assertNotIn(task["control"], [task["seed"], *task["gold"]])
            for d in labels:
                self.assertEqual(int(sha256(d.encode()).hexdigest(), 16) % 2, i)

    def test_baseline_and_pairing(self):
        runs = json.loads((ROOT / "docs/benchmarks/acl-paths.json").read_bytes())
        self.assertEqual(runs.keys(), PINS.keys())
        for name, run in runs.items():
            tasks = MANIFEST[name.split("-")[0]]["tasks"]
            expected = [(task, role) for task in tasks for role in ("seed", "control")]
            old = []
            for (task, role), row in zip(expected, run["rows"], strict=True):
                self.assertEqual((row["id"], row["role"], row["seed"], row["gold"]),
                                 (task["seed"], role, task[role], task["gold"]))
                m = row["methods"]
                self.assertEqual(m["text"]["docs"], m["zero"]["docs"])
                self.assertEqual(m["text"]["paths"], m["linked"]["paths"])
                old.append(dict(row, methods={k: m[k] for k in ("metadata", "zero", "explore", "balanced")}))
                for key, result in m.items():
                    docs = result["docs"]
                    self.assertTrue(len(set(docs)) == len(docs) <= 5)
                    self.assertNotIn(row["seed"], docs)
                    self.assertLessEqual(len(result["paths"]), 2)
                    for path in result["paths"]:
                        self.assertEqual(len(set([row["seed"], *path])), 3)
                    if key != "metadata":
                        self.assertEqual(len(result["paths"]), len(result["valid"]))
                        self.assertEqual(len(result["paths"]), len(result["costs"]))
                        self.assertEqual(result["reads"], max([len(docs)] + result["costs"]))
                        self.assertLessEqual(result["reads"], 13)
            self.assertEqual(sha256(json.dumps(old, sort_keys=True).encode()).hexdigest(), PINS[name])
            for role, summary in run["summary"].items():
                rows = [r for r in run["rows"] if r["role"] == role]
                for method, totals in summary.items():
                    self.check_counts(rows, method, totals)

    def check_counts(self, rows, method, totals):
        hits = complete = correct = first = joint = top3 = small = medium = 0
        for row in rows:
            output, gold = row["methods"][method], row["gold"]
            found = set(gold).intersection(output["docs"])
            hits += len(found)
            complete += len(found) == 2
            top3 += len(set(gold).intersection(output["docs"][:3]))
            if gold in output["paths"]:
                idx = output["paths"].index(gold)
                if method != "metadata":
                    if not output["valid"][idx]:
                        continue
                    small += output["costs"][idx] <= 7
                    medium += output["costs"][idx] <= 9
                correct += 1
                first += idx == 0
                joint += len(found) == 2
        self.assertEqual((hits, complete, correct, first, joint, top3), tuple(
            totals[k] for k in ("hits", "complete", "path", "first", "joint", "top3")))
        if method != "metadata":
            self.assertEqual((small, medium), (totals["path7"], totals["path9"]))
