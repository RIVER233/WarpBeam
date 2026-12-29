"""P5 uses real local reports, memory, SourceMap and comparison receipts."""
from contextlib import closing, redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, UnauthorizedError, vault
from warpbeam.interop import SourceMap
from warpbeam.sdk import StaleEvidenceError
from warpbeam_management import Catalog, CatalogError, Target
from warpbeam_management.analysis import Input, analyze
from warpbeam_management.catalog import fingerprint
from warpbeam_management.impact import record_use, review_output
from warpbeam_management.lineage import (
    acknowledge, alternative, capture, dependents, derive, impact, inspect_run, main, pending,
)


def output(kind, name, version="v1", digest=None):
    return dict(kind=kind, name=name, version=version, digest=digest or fingerprint([kind, name, version]))


def ref(result, i=0):
    return result["outputs"][i]["ref"]


class Lineage(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cat = Catalog.create(self.root / "catalog")
        self.a = self.source("a", 1)
        self.b = self.source("b", 2)
        self.pin = (self.a.binding, "sqlite_metrics", "v1", "jan")

    def source(self, name, n, scope="lab"):
        path = self.root / name
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE metrics(item_key TEXT,amount INTEGER)")
            db.execute("INSERT INTO metrics VALUES('private-input',?)", (n,))
        key = self.cat.register(name, scope=scope, kind="sqlite", host="h",
                                role="backup", capabilities=["analyze"])["id"]
        self.cat.claim(key, Target(path, "demo"))
        return Input(key, str(path), "demo", "sqlite_metrics", "v1", "jan", vault.digest(path))

    def pair(self, run="base", inputs=None):
        result = analyze(self.cat, run, inputs or [self.a, self.b], rule="rule1", unit="items")
        data = capture(self.cat, run, run)
        self.assertEqual(data["outputs"][0]["digest"], result["output"])
        return data

    def fan(self):
        base = self.pair()
        both = derive(self.cat, "build", "build1", [ref(base)],
                      [output("index", "search"), output("memory", "study")])
        derive(self.cat, "summary", "join", [ref(both), ref(both, 1)], [output("report", "brief")])
        return both

    def test_import_output_identity_and_atomic_conflicts(self):
        base = self.pair()
        self.assertEqual([r["binding"] for r in base["inputs"]], [self.a.binding, self.b.binding])
        self.assertEqual(capture(self.cat, "base", "base")["status"], "duplicate")
        args = (self.cat, "made", "t1", [ref(base)], [output("memory", "study")])
        derive(*args)
        self.assertEqual(derive(*args)["status"], "duplicate")
        with self.assertRaisesRegex(CatalogError, "run_conflict"):
            derive(*args[:2], "t2", *args[3:])
        with self.assertRaisesRegex(CatalogError, "output_conflict"):
            derive(self.cat, "other", "t", [ref(base)], [output("index", "i"), output("memory", "study")])
        self.assertEqual([x["run"] for x in dependents(self.cat, ref(base))["hits"]], ["made"])
        with self.assertRaises(CatalogError):
            derive(self.cat, "unknown", "t", ["missing"], [output("memory", "m")])
        with self.assertRaises(CatalogError):
            capture(self.cat, "fake", "neverRan")
        self.assertNotIn(b"private-input", self.cat.path.read_bytes())

    def test_one_digest_per_source_version_and_partition(self):
        self.pair()
        with closing(sqlite3.connect(self.a.path)) as db, db:
            db.execute("UPDATE metrics SET amount=99")
        revised = replace(self.a, sha256=vault.digest(Path(self.a.path)))
        review = analyze(self.cat, "base", [revised, self.b], rule="rule1", unit="items", review=True)
        self.assertEqual(review["changed_inputs"], [0])
        with self.assertRaisesRegex(CatalogError, "version_conflict"):
            self.pair("other", [self.b, revised])
        self.pair("other", [replace(revised, version="v2"), self.b])
        self.pair("feb", [replace(revised, partition="feb"), self.b])

    def test_legacy_conflict_is_local_and_coarse_labels_share_a_pin(self):
        self.pair("whole", [replace(self.a, partition="all"), self.b])
        with self.cat._db(write=True) as db:
            db.execute("DROP TABLE analysis_pin")
            record = json.loads(db.execute("SELECT evidence FROM analysis_run").fetchone()[0])
            record["inputs"][0].update(sha256="f"*64, partition="unknown")
            db.execute("INSERT INTO analysis_run VALUES('old','then',?)", (json.dumps(record),))
        self.pair("jan")
        with self.assertRaisesRegex(CatalogError, "version_conflict"):
            capture(self.cat, "other", "old")
        with self.assertRaisesRegex(CatalogError, "version_conflict"):
            self.pair("repeat", [replace(self.a, partition="unknown"), self.b])

    def test_partition_version_and_coarse_coverage(self):
        both = self.fan()
        self.pair("feb", [replace(s, partition="feb") for s in (self.a, self.b)])
        self.pair("whole", [replace(self.a, partition="all"), self.b])
        self.pair("new", [replace(self.a, version="v2"), self.b])
        hits = impact(self.cat, *self.pin)["hits"]
        self.assertEqual({r["run"]: (r["depth"], r["match"]) for r in hits}, {
            "base": (0, "exact"), "build": (1, "exact"), "summary": (2, "exact"), "whole": (0, "possible")})
        self.assertEqual(len(hits), 4)
        self.assertEqual([r["run"] for r in dependents(self.cat, ref(both, 1))["hits"]], ["summary"])
        wide = impact(self.cat, *self.pin[:3])
        self.assertTrue(all(h["match"] == "possible" for h in wide["hits"]))
        self.assertEqual(set(h["run"] for h in wide["hits"]), {"base", "build", "summary", "whole", "feb"})
        self.assertEqual(impact(self.cat, self.a.binding, "absent", "v1")["coverage"], "registered_only")
        impact(self.cat, *self.pin, event="corrected")
        self.assertFalse(inspect_run(self.cat, "feb")["stale"])
        self.assertFalse(inspect_run(self.cat, "new")["stale"])
        self.assertTrue(inspect_run(self.cat, "whole")["stale"])

    def test_correction_across_inaccessible_branch(self):
        visible = self.fan()
        sibling = self.source("private", 8)
        other = self.pair("hidden", [self.a, sibling])
        hidden = derive(self.cat, "hidden-build", "t", [ref(other)], [output("memory", "hidden")])
        self.cat.freeze(sibling.binding)
        with self.assertRaisesRegex(CatalogError, "incomplete"):
            impact(self.cat, *self.pin, event="fix", limit=1)
        self.assertFalse(inspect_run(self.cat, "base")["stale"])
        result = impact(self.cat, *self.pin, event="fix")
        self.assertEqual(result["status"], "recorded")
        self.assertEqual({r["run"] for r in result["hits"]}, {"base", "build", "summary"})
        self.assertNotIn(ref(hidden), json.dumps(result))
        self.assertTrue(inspect_run(self.cat, "summary")["stale"])
        self.assertEqual([n["ref"] for n in pending(self.cat, "memory")], [ref(visible, 1)])
        self.assertEqual(impact(self.cat, *self.pin, event="fix")["status"], "duplicate")
        with self.cat._db() as db:
            self.assertEqual(db.execute("SELECT sum(stale) FROM lineage_run").fetchone()[0], 5)
        with self.assertRaises(CatalogError):
            inspect_run(self.cat, "hidden-build")

    def test_no_partial_publication_or_late_result(self):
        both = self.fan()
        self.assertEqual(impact(self.cat, *self.pin, limit=1)["coverage"], "incomplete")
        with self.assertRaisesRegex(CatalogError, "incomplete"):
            impact(self.cat, *self.pin, event="e", limit=1)
        self.assertFalse(inspect_run(self.cat, "base")["stale"])
        self.assertEqual(pending(self.cat, "index"), [])
        impact(self.cat, *self.pin, event="e")
        with self.assertRaisesRegex(CatalogError, "stale_input"):
            derive(self.cat, "late", "t", [ref(both)], [output("index", "late")])
        analyze(self.cat, "late", [self.a, self.b], rule="rule1", unit="items")
        with self.assertRaisesRegex(CatalogError, "stale_input"):
            capture(self.cat, "late", "late")
        self.assertEqual(capture(self.cat, "base", "base")["status"], "duplicate")
        self.assertTrue(inspect_run(self.cat, "base")["stale"])

    def test_consumer_outbox_failure_rolls_back_entire_event(self):
        self.fan()
        with self.cat._db(write=True) as db:
            db.execute("""CREATE TRIGGER fail_notice BEFORE INSERT ON lineage_notice
                       WHEN (SELECT count(*) FROM lineage_notice) = 1
                       BEGIN SELECT RAISE(ABORT, 'injected'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected"):
            impact(self.cat, *self.pin, event="correction")
        with self.cat._db(write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM lineage_change").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT sum(stale) FROM lineage_run").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM lineage_notice").fetchone()[0], 0)
            db.execute("DROP TRIGGER fail_notice")
        self.assertEqual(impact(self.cat, *self.pin, event="correction")["status"], "recorded")
        for kind in ("memory", "index"):
            self.assertEqual(len(pending(self.cat, kind)), 1)

    def test_reverse_lookup_does_not_cross_sibling_outputs(self):
        both = self.fan()
        derive(self.cat, "single", "t", [ref(both)], [output("report", "single")])
        for n, expected in [(0, {"summary", "single"}), (1, {"summary"})]:
            hits = dependents(self.cat, ref(both, n))["hits"]
            self.assertEqual({r["run"] for r in hits}, expected)
        with self.assertRaises(CatalogError):
            dependents(self.cat, "invalid")

    def test_outbox_retry_ack_and_version_fence(self):
        both = self.fan()
        impact(self.cat, *self.pin, event="e")
        self.assertEqual(impact(self.cat, *self.pin, event="e")["status"], "duplicate")
        with self.assertRaisesRegex(CatalogError, "event_conflict"):
            impact(self.cat, *self.pin[:3], "feb", event="e")
        index, = pending(self.cat, "index")
        memo, = pending(self.cat, "memory")
        self.assertEqual(set(index), {"ref", "action", "notice"})
        self.assertEqual((index["action"], memo["action"]), ("invalidate", "needs_review"))
        self.assertEqual((index["ref"], memo["ref"]), (ref(both), ref(both, 1)))
        self.assertNotEqual(index["notice"], memo["notice"])
        self.assertEqual(pending(Catalog(self.cat.path), "index"), [index])
        with self.assertRaises(CatalogError):
            acknowledge(self.cat, "memory", index["notice"])
        for _ in range(2):
            acknowledge(self.cat, "index", index["notice"])
        self.assertEqual(pending(self.cat, "index"), [])
        self.assertEqual(pending(self.cat, "memory"), [memo])
        newer = self.pair("v2", [replace(self.a, version="v2"), self.b])
        updated = derive(self.cat, "rebuilt", "build2", [ref(newer)], [output("memory", "study", "v2")])
        self.assertNotEqual(memo["ref"], ref(updated))
        acknowledge(self.cat, "memory", memo["notice"])
        self.assertTrue(inspect_run(self.cat, "build")["stale"])
        self.assertFalse(inspect_run(self.cat, "rebuilt")["stale"])

    def test_frozen_or_cross_scope_parent_never_grants_access(self):
        both = self.fan()
        other = self.pair("outside", [self.source("x", 1, "other"), self.source("y", 2, "other")])
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            derive(self.cat, "mixed", "t", [ref(both), ref(other)], [output("index", "mix")])
        impact(self.cat, *self.pin, event="e")
        first = pending(self.cat, "memory")[0]
        self.cat.freeze(self.b.binding)
        self.assertEqual(pending(self.cat, "memory"), [])
        with self.assertRaises(CatalogError):
            acknowledge(self.cat, "memory", first["notice"])
        with self.assertRaises(CatalogError):
            inspect_run(self.cat, "summary")
        with self.assertRaises(CatalogError):
            impact(self.cat, *self.pin)

    def test_copy_and_unknown_support_never_clear_review(self):
        self.pair()
        self.pair("twin", [self.a, self.source("copy", 1)])
        impact(self.cat, *self.pin, event="e")
        self.assertEqual(alternative(self.cat, "base", 0, 1), "needs_review")
        self.assertEqual(alternative(self.cat, "twin", 0, 1, independent=True), "needs_review")
        self.assertEqual(alternative(self.cat, "base", 0, 1, independent=True), "candidate")
        self.assertTrue(inspect_run(self.cat, "base")["stale"])
        impact(self.cat, self.b.binding, "sqlite_metrics", "v1", "jan", event="second")
        self.assertEqual(alternative(self.cat, "base", 0, 1, independent=True), "needs_review")

    def test_cli_preview_and_incomplete_exit(self):
        self.fan()
        plan = self.root / "plan"
        argv = ["warpbeam-lineage", "impact", "--catalog", str(self.cat.path), "--plan", str(plan)]
        for limit, status in [(1, 5), (100, 0), (-1, 2)]:
            plan.write_text(json.dumps(dict(binding=self.a.binding, dataset="sqlite_metrics",
                                            version="v1", partition="jan", limit=limit)))
            with patch("sys.argv", argv), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(), status)
                self.assertNotIn("private-input", out.getvalue())
        self.assertFalse(inspect_run(self.cat, "base")["stale"])

    def test_missed_message_real_memory_and_index_require_fresh_grant(self):
        target = Target(self.root / "home", "local")
        wb = WarpBeam(target.path)
        wb.ingest_text("lab", "doc", 1, "Measured 23 ms")
        grant = wb.grant("host", "lab", documents=["doc"], memory="study", memory_write=True)
        key = self.cat.register("main", host="h", role="development", kind="warpbeam", scope="lab",
                                capabilities=["review"])["id"]
        self.cat.claim(key, target)
        with wb.reader(grant["token"]) as reader:
            search = reader.search("Measured")
            item = dict(ref=search["results"][0]["ref"])
            asset = reader.pack_asset(dict(id="trial", items=[item], claims=[
                dict(id="figure", by="author", text="private-claim", requires=[0])]))
            saved = reader.save_memory(asset)["link"]
            index = SourceMap("build1", search["snapshot_id"], [("hit", [item])])
            self.assertEqual(index.resolve(reader, "build1", ["hit"])["results"][0]["status"], "located")
            self.assertEqual(reader.read_memory(id="trial")["asset"], asset)
        args = (self.cat, key, target, grant["token"], "report1", asset)
        rules = dict(transform="extract", extractions={"doc": "ms"})
        record_use(*args, **rules)
        report = capture(self.cat, "report", "report1", binding=key)
        self.assertEqual(report["inputs"][0]["dataset"], "doc")
        derive(self.cat, "project", "t1", [ref(report)], [
            output("index", "lookup", "build1", fingerprint([search["snapshot_id"], item])),
            output("memory", saved["id"], str(saved["revision"]), saved["sha256"])])
        wb.ingest_text("lab", "doc", 2, "Replacement 45 ms")
        self.assertEqual(pending(self.cat, "index"), [])
        self.assertEqual(review_output(*args, **rules)["review_claims"], ["figure"])
        with wb.reader(grant["token"]) as reader:
            with self.assertRaises(StaleEvidenceError):
                index.resolve(reader, "build1", ["hit"])
            self.assertNotIn("asset", reader.read_memory(id="trial"))
        change = impact(self.cat, key, "doc", "1", event="v2")
        self.assertEqual([r["match"] for r in change["hits"]], ["exact", "exact"])
        wb.revoke(grant["id"])
        self.assertEqual(review_output(*args, **rules), {"status": "unavailable"})
        for kind in ("index", "memory"):
            self.assertEqual(len(pending(self.cat, kind)), 1)
            with self.assertRaises(UnauthorizedError), wb.reader(grant["token"]) as reader:
                if kind == "index":
                    index.resolve(reader, "build1", ["hit"])
                else:
                    reader.read_memory(id="trial")
        for marker in ("private-claim", "Replacement", grant["token"], str(target.path)):
            self.assertNotIn(marker.encode(), self.cat.path.read_bytes())
