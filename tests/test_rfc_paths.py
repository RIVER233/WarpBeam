"""Recount the published RFC path trace without downloading models or documents."""
import json
from hashlib import sha256
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
TRACE = json.loads((ROOT / "docs/benchmarks/rfc-paths.json").read_bytes())
TASKS = json.loads((ROOT / "scripts/rfc_tasks.json").read_bytes())


class RFCPaths(unittest.TestCase):
    def test_denominators_and_metrics(self):
        self.assertEqual(TRACE["tasks_sha256"], sha256(json.dumps(TASKS, sort_keys=True).encode()).hexdigest())
        tasks = {r["id"]: r for r in TASKS["tasks"]}
        for name in ("short", "clean", "raw"):
            variant = TRACE[name]
            rows = variant["rows"]
            self.assertCountEqual([r["id"] for r in rows] + variant["unmapped"], list(tasks))
            for r in rows:
                task = tasks[r["id"]]
                self.assertEqual(task["targets"], r["targets"])
                for docs in r["docs"].values():
                    self.assertNotIn(task["start"], docs)
                    self.assertEqual(len(docs), 5)
                    self.assertEqual(len(set(docs)), 5)
            self.check_counts(variant["summary"], rows)
        common = [r for r in TRACE["raw"]["rows"] if r["id"] != "email_dmarc"]
        self.check_counts(TRACE["raw_common"], common)

    def check_counts(self, summary, rows):
        positive = [r for r in rows if r["targets"]]
        self.assertEqual(summary["tasks"], len(positive))
        gold = {(r["id"], d) for r in positive for d in r["targets"]}
        self.assertEqual(summary["targets"], len(gold))

        def found(method):
            return gold & {(r["id"], d) for r in positive for d in r["docs"][method]}

        one = found("one")
        for method, score in summary["methods"].items():
            now = found(method)
            self.assertEqual(score["hits"], len(now))
            self.assertEqual(score["complete"], len(positive) - len({q for q, _ in gold - now}))
            self.assertCountEqual(map(tuple, score["lost_vs_one"]), one - now)
            self.assertCountEqual(map(tuple, score["gained_vs_one"]), now - one)

    def test_replay_candidate_prefixes(self):
        for name in ("short", "clean", "raw"):
            for row in TRACE[name]["rows"]:
                first, second = row["first"], [step["doc"] for step in row["second"]]
                docs = row["docs"]
                self.assertFalse(set(first).intersection(second))
                for step in row["second"]:
                    self.assertIn(step["via"], first[:5])
                for key, i, j in (("one", 3, 0), ("two", 2 if second else 3, 2),
                                  ("reserve_3_1", 3, 1), ("reserve_3_2", 3, 2),
                                  ("reserve_2_1", 2 if second else 3, 1)):
                    order = first[:i] + second[:j] + docs["linear"] + first + second
                    self.assertEqual(list(dict.fromkeys(order))[:5], docs[key])

    def test_identity_and_phrase_controls(self):
        raw = TRACE["raw"]
        self.assertTrue(raw["dedup_order_and_status_verified"])
        self.assertEqual(len(raw["self_docs"]), 36)
        self.assertEqual(len(TRACE["clean"]["self_docs"]), 25)
        rows = {r["id"]: r for r in raw["rows"]}
        docs = rows["webrtc_ice_obsolete"]["docs"]
        self.assertIn("rfc5280", docs["two"])
        self.assertNotIn("rfc5280", docs["no_as_a"])
        self.assertNotIn("rfc8489", docs["no_as_a"])
        self.assertEqual(rows["rpki_router_2hop"]["second"][8]["doc"], "rfc4271")
