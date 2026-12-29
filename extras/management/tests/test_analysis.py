"""Controlled two-source comparisons. No installed engine or production DB required."""
from contextlib import closing, redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from warpbeam import vault
from warpbeam_management import Catalog, CatalogError, Target, analysis
from warpbeam_management.analysis import Budget, Input, analyze


class Analysis(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.catalog = Catalog.create(self.root / "cat")
        self.left = self.source("one", [("private-key", 7), ("b", 0), ("c", 4)])
        self.right = self.source("two", [("private-key", 7), ("b", 5), ("d", 6)])
        self.inputs = [self.left, self.right]

    def source(self, name, rows, *, scope="lab", caps=("analyze",)):
        path = self.root / name
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE metrics(item_key TEXT, amount INTEGER)")
            db.executemany("INSERT INTO metrics VALUES(?,?)", rows)
        return self.claim(name, path, "sqlite_metrics", scope, caps)

    def claim(self, name, path, fmt, scope="lab", caps=("analyze",)):
        key = self.catalog.register(name, host="here", role="backup", scope=scope, capabilities=caps,
                                    kind="file" if fmt == "pg_columns" else "sqlite")["id"]
        self.catalog.claim(key, Target(path, "copy"))
        return Input(key, str(path), "copy", fmt, "v1", "all", vault.digest(path))

    def compare(self, inputs=None, rule="measure1", unit="items", **opts):
        return analyze(self.catalog, "trial", self.inputs if inputs is None else inputs,
                       rule=rule, unit=unit, **opts)

    def no_record(self):
        with self.catalog._db() as db:
            self.assertIsNone(analysis._record(db, "trial"))

    def test_reproduce_no_payload_and_no_duplicate(self):
        original = [Path(s.path).read_bytes() for s in self.inputs]
        report = self.compare()
        self.assertEqual(report["result"], dict(left_rows=3, right_rows=3, matched=2, changed=1,
                                                left_only=1, right_only=1, left_total=11, right_total=18))
        self.assertEqual(report["batch"], "unknown")
        self.assertEqual(self.compare()["status"], "duplicate")
        self.assertEqual(self.compare(review=True)["status"], "reproduced")
        self.assertEqual(original, [Path(s.path).read_bytes() for s in self.inputs])
        for marker in (b"private-key", str(self.root).encode()):
            self.assertNotIn(marker, self.catalog.path.read_bytes())
            self.assertNotIn(marker.decode(), str(report))

    def test_review_conditions_and_one_source(self):
        self.compare()
        changed = self.compare(rule="measure2", review=True)
        self.assertEqual(changed["changed_conditions"], ["rule"])
        self.assertTrue(changed["output_matches"])
        self.assertEqual(changed["status"], "needs_review")
        with closing(sqlite3.connect(self.right.path)) as db, db:
            db.execute("UPDATE metrics SET amount=8 WHERE item_key='d'")
        with self.assertRaisesRegex(CatalogError, "input_changed") as caught:
            self.compare(review=True)
        self.assertEqual(caught.exception.input_index, 1)
        self.inputs[1] = replace(self.right, sha256=vault.digest(Path(self.right.path)), version="v2")
        revised = self.compare(review=True)
        self.assertEqual(revised["changed_inputs"], [1])
        self.assertFalse(revised["output_matches"])
        with self.assertRaisesRegex(CatalogError, "run_conflict"):
            self.compare()

    def test_batch_labels_never_prove_business_consistency(self):
        pair = [replace(s, batch="same") for s in self.inputs]
        original = self.compare(pair)
        self.assertEqual(original["batch"], "same_label")
        self.assertEqual(original["business_consistency"], "unproven")
        pair[1] = replace(pair[1], batch="other")
        result = self.compare(pair, review=True)
        self.assertEqual((result["status"], result["batch"]), ("needs_review", "different"))
        self.assertTrue(result["output_matches"])

    def test_independent_grants_and_order(self):
        for denied in [self.source("secret", [], scope="private"), self.source("only", [], caps=["observe"])]:
            with self.assertRaisesRegex(CatalogError, "unavailable"):
                self.compare([self.left, denied])
        self.no_record()
        self.compare()
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            self.compare(self.inputs[::-1], review=True)
        self.catalog.freeze(self.right.binding)
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            self.compare(review=True)

    def test_revoke_during_compute(self):
        original = analysis._compute

        def freeze(*args):
            result = original(*args)
            self.catalog.freeze(self.left.binding)
            return result

        with patch.object(analysis, "_compute", freeze), self.assertRaises(CatalogError):
            self.compare()
        self.no_record()

    def test_reject_duplicates_and_sidecars(self):
        dup = self.source("dup", [("a", 1), ("a", 1)])
        with self.assertRaisesRegex(CatalogError, "duplicate_key"):
            self.compare([self.left, dup])
        Path(self.left.path + "-wal").touch()
        with self.assertRaisesRegex(CatalogError, "sidecars"):
            self.compare()
        self.no_record()

    def test_truncated_database_is_not_an_empty_schema(self):
        path = self.root / "truncated"
        path.touch()
        bad = self.claim("bad", path, "sqlite_columns")
        with self.assertRaisesRegex(CatalogError, "invalid_source"):
            self.compare([replace(self.left, format="sqlite_columns"), bad], unit="columns")
        self.no_record()

    def test_resource_limits_stop_without_commit(self):
        for limits, code in [(Budget(max_bytes=1), "byte_budget"), (Budget(max_rows=5), "row_budget")]:
            with self.assertRaisesRegex(CatalogError, code):
                self.compare(budget=limits)
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("worker", 1)):
            with self.assertRaisesRegex(CatalogError, "time_budget"):
                self.compare()
        with self.assertRaisesRegex(CatalogError, "invalid_budget"):
            Budget(memory_mib=0)
        self.no_record()
        self.assertEqual(self.compare(budget=Budget(max_rows=6))["status"], "recorded")

    def test_pg_metadata_file_without_driver(self):
        pg = self.root / "columns.json"
        pg.write_text(json.dumps([dict(name="metrics", columns=2), dict(name="other", columns=1)]))
        cols = self.claim("pg", pg, "pg_columns")
        sql = replace(self.left, format="sqlite_columns")
        result = self.compare([sql, cols], unit="columns")
        self.assertEqual((result["result"]["matched"], result["result"]["changed"]), (1, 0))
        pg.write_text('[{"name":"metrics","columns":1,"extra":"invalid"}]')
        with self.assertRaisesRegex(CatalogError, "invalid_export"):
            self.compare([sql, replace(cols, sha256=vault.digest(pg))], unit="columns", review=True)

    def test_unavailable_engine_never_falls_back(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 3)):
            with self.assertRaisesRegex(CatalogError, "engine_unavailable"):
                self.compare(engine="duckdb")
        self.no_record()

    def test_cli_plan_rejects_sql(self):
        plan = self.root / "plan"
        data = dict(inputs=[vars(s) for s in self.inputs], rule="v1", unit="rows")
        argv = ["warpbeam-analysis", "run", "--plan", str(plan), "--catalog", str(self.catalog.path),
                "--run", "trial"]
        for spec, expected in [(dict(data, sql="SELECT 1"), 2), (data, 0)]:
            plan.write_text(json.dumps(spec))
            with patch("sys.argv", argv), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(analysis.main(), expected)
                self.assertNotIn("private-key", output.getvalue())

    def test_real_sqlite_memory_abort_and_retry(self):
        many = self.source("many", [(str(i), i) for i in range(9500)])
        pair = [many, self.right]
        with self.assertRaisesRegex(CatalogError, "memory_budget"):
            self.compare(pair, budget=Budget(memory_mib=1))
        self.no_record()
        self.assertEqual(self.compare(pair)["result"]["left_rows"], 9500)

    def test_change_during_query_stops_publication(self):
        original = analysis._compute

        def mutate(*args):
            result = original(*args)
            with closing(sqlite3.connect(self.left.path)) as db, db:
                db.execute("UPDATE metrics SET amount=100")
            return result

        with patch.object(analysis, "_compute", mutate), self.assertRaisesRegex(CatalogError, "input_changed") as caught:
            self.compare()
        self.assertEqual(caught.exception.input_index, 0)
        self.no_record()

    def test_equal_copies_not_independent_and_no_live_capability(self):
        other = self.source("twin", [("private-key", 7), ("b", 0), ("c", 4)])
        self.assertTrue(self.compare([self.left, other])["identical_bytes"])
        with self.assertRaisesRegex(CatalogError, "invalid_registration"):
            self.catalog.register("live", host="here", role="live", kind="sqlite", scope="lab",
                                  capabilities=["analyze"])
