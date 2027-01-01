"""Audit public scores without downloading articles, models or opening a store."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return json.loads((ROOT / name).read_bytes())


class ReadingTrace(unittest.TestCase):
    def test_frozen_sources_and_tasks(self):
        manifest = read("scripts/reading_tasks.json")
        members = sum(manifest["batches"], [])
        self.assertEqual(len(set(members)), 177)
        self.assertCountEqual(members, manifest["hashes"])
        tasks = manifest["tasks"]
        self.assertEqual(len(tasks), 41)
        self.assertEqual(len({r["seed"] for r in tasks}), len(tasks))
        self.assertEqual(len({tuple(r["gold"]) for r in tasks}), len(tasks))
        for t in tasks:
            group = {t["seed"], t["control"], *t["gold"]}
            self.assertEqual(len(group), 4)
            self.assertTrue(group <= set(members))

    def test_pairing_and_costs(self):
        data = read("docs/benchmarks/reading-results.json")
        pins = read("scripts/reading_baseline.json")
        tasks = read("scripts/reading_tasks.json")["tasks"]
        self.assertEqual(pins.keys(), data.keys())
        self.assertEqual(len({r["new"] for r in data.values()}), 1)
        for name, run in data.items():
            old = []
            expected = [(task, role) for task in tasks for role in ("seed", "control")]
            for (task, role), row in zip(expected, run["rows"], strict=True):
                self.assertEqual((row["id"], row["role"], row["seed"], row["gold"]),
                                 (task["seed"], role, task[role], task["gold"]))
                m = row["methods"]
                old.append(dict(row, methods={k: v for k, v in m.items() if "signal" not in v}))
                for key, v in m.items():
                    limit = 5 if key == "text" else 13 if key == "docs13" else int(key[-1])
                    self.assertLessEqual(v["refs"], limit)
                    self.assertLessEqual(len(v["read"]), v["refs"])
                    self.assertTrue(set(v["read"]) <= set(v["docs"]))
                    self.assertTrue(all(p in v["paths"] for p in v["verified"]))
                    if key.startswith("adaptive") and v["signal"] != "aligned":
                        self.assertEqual(v["docs"], m["text"]["docs"])
                        self.assertEqual(v["paths"], [])
                    elif key != "text":
                        self.assertEqual(v["docs"], m["docs13"]["docs"])
                        self.assertEqual(v["paths"], m["docs13"]["paths"])
            self.assertEqual(sha256(json.dumps(old, sort_keys=True).encode()).hexdigest(), pins[name])
            for role, methods in run["scores"].items():
                rows = [r for r in run["rows"] if r["role"] == role]
                for key, score in methods.items():
                    cases = [(r["gold"], r["methods"][key]) for r in rows]
                    self.assertEqual(score["hits"], sum(len(set(g) & set(v["read"])) for g, v in cases))
                    self.assertEqual(score["path"], sum(g in v["verified"] for g, v in cases))
                    self.assertEqual(score["joint"], sum(g in v["verified"] and set(g) <= set(v["read"])
                                                          for g, v in cases))
                    self.assertEqual(score["reviews"], sum(bool(v["verified"]) for g, v in cases))
                    for field in ("refs", "chars"):
                        self.assertEqual(score[field], sum(v[field] for g, v in cases))
