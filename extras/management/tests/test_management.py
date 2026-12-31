"""Synthetic P0/P1 regression tests. No installed homes or personal documents."""
from contextlib import closing
import hashlib
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from warpbeam import ScopedReader, WarpBeam, UnauthorizedError, assets, intake_queue, publication, source_history
from warpbeam.contracts import SourceError
from warpbeam.ingestion import Passage, chunk_digest
from warpbeam_management import Catalog, CatalogError, Target
from warpbeam_management.history import acknowledge, sync_page, pending
from warpbeam_management.impact import record_use, relocate, review_output
from warpbeam_management.observe import observe


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cat = Catalog.create(self.root / "catalog.db")
        self.target = Target(self.root / "home", "deployment-a")
        self.wb = WarpBeam(self.target.path)

    def register(self, source="main", kind="warpbeam", caps=("review",), role="development"):
        return self.cat.register(source, host="local", role=role, kind=kind, scope="lab",
                                 capabilities=caps)["id"]

    def claim(self, **kwargs):
        key = self.register(**kwargs)
        self.cat.claim(key, self.target)
        return key


class Binding(Fixture):
    def test_metadata_only_role_and_schema(self):
        key = self.register(role="unknown")
        self.assertEqual(self.cat.describe(key)["state"], "pending")
        with self.assertRaisesRegex(CatalogError, "claim_denied"):
            self.cat.claim(key, self.target)
        self.assertFalse(self.target.path.exists())
        with self.assertRaises(FileExistsError):
            Catalog.create(self.cat.path)
        with closing(sqlite3.connect(self.cat.path)) as db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaisesRegex(CatalogError, "unsupported_catalog"):
            self.cat.freeze(key)
        foreign = self.root / "external.db"
        foreign.write_bytes(b"")
        with self.assertRaisesRegex(CatalogError, "unsupported_catalog"):
            Catalog(foreign).freeze(key)
        self.assertEqual(foreign.stat().st_size, 0)

    def test_alias_clone_and_replacement(self):
        self.wb.ingest_text("lab", "a", 1, "Sample text.")
        key = self.claim()
        again = self.cat.claim(key, self.target, alias="local-alias")
        self.assertEqual(again["aliases"], ["local-alias"])
        other = self.register("copy")
        with self.assertRaisesRegex(CatalogError, "already_claimed"):
            self.cat.claim(other, self.target)
        clone = Target(self.root / "fork", "deployment-b")
        shutil.copytree(self.target.path, clone.path)
        self.cat.claim(other, clone)
        with self.assertRaisesRegex(CatalogError, "identity_changed"):
            self.cat.check(key, clone, "review")
        old = self.target.path / "sources.sqlite"
        old.rename(self.root / "original.db")
        shutil.copyfile(self.root / "original.db", old)
        self.assertEqual(self.cat.recheck(key, self.target)["state"], "frozen")
        with self.assertRaisesRegex(CatalogError, "claim_denied"):
            self.cat.claim(key, self.target)
        fresh = self.claim()
        self.assertNotEqual(key, fresh)
        self.assertEqual(self.cat.describe(fresh)["epoch"], 2)
        with self.assertRaisesRegex(CatalogError, "identity_changed"):
            self.cat.check(fresh, Target(self.target.path, "another"), "review")

    def test_file_scan_budget_and_offline(self):
        self.target.path.write_bytes(b"first")
        key = self.claim(kind="file", caps=["observe"])
        first = observe(self.cat, key, self.target)
        self.assertEqual(first["fingerprint"], hashlib.sha256(b"first").hexdigest())
        self.assertEqual(first["coverage"], "complete")
        self.assertIsNone(first["changed"])
        self.target.path.write_bytes(b"second")
        result = observe(self.cat, key, self.target, budget=1)
        self.assertEqual(result["reason"], "size_budget")
        self.assertIsNone(result["changed"])
        self.assertTrue(observe(self.cat, key, self.target)["changed"])
        self.target.path.unlink()
        result = observe(self.cat, key, self.target)
        self.assertEqual(result["coverage"], "unknown")
        self.assertIsNone(result["changed"])

    def test_frozen_schema_no_business_values_or_sidecars(self):
        path = self.target.path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE private_marker(x TEXT PRIMARY KEY)")
            db.execute("INSERT INTO private_marker VALUES('row_marker')")
        key = self.claim(kind="sqlite", caps=["observe"], role="backup")
        before = path.read_bytes()
        first = observe(self.cat, key, self.target)
        self.assertEqual(first["coverage"], "complete")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(set(self.root.iterdir()), {self.cat.path, path})
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT INTO private_marker VALUES('another')")
        self.assertFalse(observe(self.cat, key, self.target)["changed"])
        with closing(sqlite3.connect(path)) as db:
            db.execute("ALTER TABLE private_marker ADD COLUMN y INTEGER")
        self.assertTrue(observe(self.cat, key, self.target)["changed"])
        Path(str(path) + "-wal").touch()
        self.assertEqual(observe(self.cat, key, self.target)["reason"], "sidecars")
        for marker in (b"private_marker", b"row_marker"):
            self.assertNotIn(marker, self.cat.path.read_bytes())

    def test_not_a_live_sql_engine(self):
        self.target.path.write_bytes(b"invalid")
        key = self.claim(kind="sqlite", caps=["observe"], role="live")
        self.assertEqual(observe(self.cat, key, self.target)["reason"], "snapshot_required")
        with self.assertRaises(CatalogError):
            self.cat.check(key, self.target, "history")


class Reports(Fixture):
    def setUp(self):
        super().setUp()
        self.wb.ingest_text("lab", "a", 1, "Alpha measured 23 ms. Unique-private-marker.")
        self.wb.ingest_text("lab", "b", 1, "Beta measured 32 ms.")
        self.grant = self.wb.grant("author", "lab", documents=["a", "b"])
        self.token = self.grant["token"]
        with self.wb.reader(self.token) as reader:
            items = []
            for term, quote in (("Alpha", "23 ms"), ("Beta", "32 ms")):
                ref = reader.search(term)["results"][0]["ref"]
                hit, = reader.resolve_evidence([dict(ref=ref, quote=quote)])["results"]
                items.append(hit["citation"])
            self.asset = reader.pack_asset(dict(id="study", items=items, claims=[
                dict(id="fig4", text="Confidential-claim", by="a", requires=[0]),
                dict(id="fig5", text="Other", by="b", requires=[1]),
                dict(id="summary", text="First only", by="c", requires=[], depends_on=["fig4"]),
            ]))
        self.key = self.claim()
        self.rules = dict(transform="t1", extractions={"a": "units1", "b": "base"})
        self.args = (self.cat, self.key, self.target, self.token, "run1", self.asset)
        self.assertEqual(record_use(*self.args, **self.rules)["status"], "recorded")

    def test_anchor_record_follows_only_dependent_rules_and_revisions(self):
        with self.wb.reader(self.token) as reader:
            items = [dict(anchor=reader.locate_evidence(**item)["anchor"]) for item in self.asset["items"]]
            asset = reader.pack_asset(dict(id="durable", items=items, claims=self.asset["claims"]))
        args = (*self.args[:4], "run2", asset)
        record_use(*args, **self.rules)
        self.assertEqual(review_output(*args, **self.rules)["status"], "current")
        changed = review_output(*args, transform="t1", extractions={"a": "units2", "b": "base"})
        self.assertEqual(changed["rule_claims"], ["fig4", "summary"])
        self.wb.ingest_text("lab", "b", 2, "Beta measured 42 ms.")
        self.assertEqual(review_output(*args, **self.rules)["review_claims"], ["fig5"])

    def test_reopen_idempotence_and_no_plaintext(self):
        self.assertEqual(record_use(*self.args, **self.rules)["status"], "duplicate")
        with self.assertRaisesRegex(CatalogError, "run_conflict"):
            record_use(*self.args, **dict(self.rules, transform="t2"))
        with self.assertRaisesRegex(CatalogError, "incomplete_rules"):
            record_use(*self.args, transform="t1", extractions={"a": "units1"})
        copied = Catalog(self.cat.path)
        self.assertEqual(copied.affected(self.key, doc="a", revision=1),
                         [{"run": "run1", "name": "study", "number": 1}])
        self.assertFalse(copied.affected(self.key, doc="a", revision=2))
        self.assertEqual(review_output(copied, *self.args[1:], **self.rules)["status"], "current")
        raw = self.cat.path.read_bytes()
        for marker in ("Confidential-claim", "Unique-private-marker", "23 ms",
                       self.token, str(self.target.path), self.target.instance):
            self.assertNotIn(marker.encode(), raw)

    def test_new_report_revision_blocks_late_capture_without_history(self):
        from warpbeam_management import lineage
        self.wb.ingest_text("lab", "a", 2, "Alpha revised measurement.")
        with self.wb.reader(self.token) as reader:
            ref = reader.search("Alpha")["results"][0]["ref"]
            asset = reader.pack_asset(dict(id="other", items=[dict(ref=ref)], claims=[
                dict(id="result", text="Observed", by="author", requires=[0])]))
        record_use(self.cat, self.key, self.target, self.token, "run2", asset,
                   transform="t1", extractions={"a": "units1"})
        self.assertEqual([row["run"] for row in pending(self.cat, self.key)], ["run1"])
        with self.assertRaisesRegex(CatalogError, "stale_input"):
            lineage.capture(self.cat, "old", "run1", binding=self.key)
        self.assertFalse(lineage.capture(self.cat, "new", "run2", binding=self.key)["stale"])

    def test_frozen_binding_hides_dependencies(self):
        self.cat.freeze(self.key)
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            self.cat.affected(self.key, doc="a")

    def test_rules_and_indirect_claim(self):
        new = dict(self.rules, extractions={"a": "units2", "b": "base"})
        result = review_output(*self.args, **new)
        self.assertEqual(result["review_claims"], ["fig4", "summary"])
        self.assertEqual(result["evidence_status"], "current")
        self.assertEqual(self.cat.affected(self.key, extraction="units1")[0]["run"], "run1")
        changed = review_output(*self.args, **dict(self.rules, transform="t2"))
        self.assertEqual(changed["rule_claims"], ["fig4", "fig5", "summary"])
        self.assertEqual(review_output(*self.args, **self.rules)["status"], "current")

    def test_knowledge2_derived_and_revised(self):
        draft = assets.revise(self.asset)
        draft["items"][0]["derived"] = dict(inputs=[1], activity="conversion")
        with self.wb.reader(self.token) as reader:
            revised = reader.pack_asset(draft)
        args = (*self.args[:4], "run2", revised)
        record_use(*args, **self.rules)
        result = review_output(*args, transform="t1", extractions={"a": "units1", "b": "new"})
        self.assertEqual(result["rule_claims"], ["fig4", "fig5", "summary"])
        self.assertEqual(result["unchecked_derivations"], [0])

    def test_change_withdraw_restore_and_no_retarget(self):
        self.wb.ingest_text("lab", "a", 2, "Alpha corrected to 45 ms.")
        result = review_output(*self.args, **self.rules)
        self.assertEqual(result["review_claims"], ["fig4", "summary"])
        self.assertEqual(result["current_input_indexes"], [1])
        self.wb.withdraw("lab", "b", 2)
        self.assertEqual(review_output(*self.args, **self.rules)["current_input_indexes"], [])
        self.wb.ingest_text("lab", "b", 3, "Beta measured 32 ms.")
        self.assertEqual(review_output(*self.args, **self.rules)["current_input_indexes"], [])
        with self.assertRaisesRegex(CatalogError, "stale_input"):
            record_use(*self.args, **self.rules)

    def test_hidden_set_and_revocation(self):
        def visible():
            with self.wb.reader(self.token) as reader:
                return reader.search("measured")
        before = visible()
        for n in range(3):
            self.wb.ingest_text("lab", "hidden" + str(n), 1, "Alpha measured secret-marker.")
        self.assertEqual(visible(), before)
        narrow = self.wb.grant("other", "lab", documents=["a"])["token"]
        denied = {"status": "unavailable"}
        self.assertEqual(review_output(*self.args[:3], narrow, *self.args[4:], **self.rules), denied)
        self.assertEqual(review_output(*self.args[:4], "missing", self.asset, **self.rules), denied)
        self.assertEqual(review_output(*self.args[:-1], dict(self.asset, id="bad"), **self.rules), denied)
        self.wb.revoke(self.grant["id"])
        self.assertEqual(review_output(*self.args, **self.rules), denied)
        with self.assertRaises(UnauthorizedError):
            record_use(*self.args, **self.rules)

    def test_revocation_between_audit_and_return(self):
        original = ScopedReader.audit_asset

        def revoke(reader, asset):
            result = original(reader, asset)
            self.wb.revoke(self.grant["id"])
            return result

        with patch.object(ScopedReader, "audit_asset", revoke):
            self.assertEqual(review_output(*self.args, **self.rules), {"status": "unavailable"})

    def test_copy_and_offline_cannot_use_old_record(self):
        fork = Target(self.root / "copy", self.target.instance)
        shutil.copytree(self.target.path, fork.path)
        self.assertEqual(review_output(*self.args[:2], fork, *self.args[3:], **self.rules),
                         {"status": "unavailable"})
        self.target.path.rename(self.root / "offline")
        self.assertEqual(review_output(*self.args, **self.rules), {"status": "unavailable"})
        self.assertFalse(self.target.path.exists())

    def test_same_bytes_different_segmentation_and_ambiguous(self):
        text = "Alpha target. Repeated.\n\nBeta repeated. Repeated."
        self.wb.ingest_text("lab", "unit", 1, text)
        with self.wb.reader(self.wb.grant("first", "lab")["token"]) as reader:
            ref = reader.search("target")["results"][0]["ref"]
            original = reader.resolve_evidence([dict(ref=ref, quote=x)
                                                for x in ("target", "Repeated.")])["results"]
        joined = " ".join(text.splitlines())
        other = WarpBeam(self.root / "new-view")
        with patch("warpbeam.store.extract", return_value=[Passage(None, joined, chunk_digest(None, 0, joined))]):
            other.ingest_text("lab", "unit", 1, text)
        with other.reader(other.grant("second", "lab")["token"]) as reader:
            anchor = reader.search("target")["results"][0]["ref"]
            self.assertNotEqual(ref, anchor)
            candidate = relocate(reader, original[0]["citation"], anchor, "target")
            self.assertEqual(candidate["status"], "candidate")
            self.assertEqual(candidate["citation"]["ref"], anchor)
            self.assertEqual(relocate(reader, original[1]["citation"], anchor, "Repeated.")["status"],
                             "ambiguous")
            self.assertEqual(reader.audit_evidence([original[0]["citation"]])["status"], "needs_review")

class History(Fixture):
    def publish(self, text):
        path = self.root / "trial.txt"
        path.write_text(text, encoding="utf8")
        item, = intake_queue.stage(self.target.path, "lab", [path], kind="note")["items"]
        return self.approve(item)

    def approve(self, item):
        intake_queue.decide(self.target.path, item["id"], "approve", item["plan"])
        return publication.publish(self.target.path, item["id"])

    def setUp(self):
        super().setUp()
        publication.manage(self.target.path, "lab")
        self.key = self.claim(caps=["review", "history"])
        self.args = (self.cat, self.key, self.target)

    def test_non_enabling_rollback_and_fork(self):
        with self.assertRaisesRegex(SourceError, "history_not_enabled"):
            sync_page(*self.args)
        info = source_history.enable(self.target.path, "lab")
        self.publish("A first measurement.")
        self.publish("A second measurement.")
        page = source_history.log(self.target.path, "lab")
        page["entries"][1]["position"] = 3
        with patch.object(source_history, "log", return_value=page):
            with self.assertRaisesRegex(CatalogError, "history_gap"):
                sync_page(*self.args)
        with self.cat._db() as db:
            for table in ("feed", "receipt", "revision", "outbox"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual(sync_page(*self.args)["processed"], 2)
        source_history.forget(self.target.path, "lab", info["stream"])
        source_history.enable(self.target.path, "lab")
        with self.assertRaisesRegex(CatalogError, "history_fork"):
            sync_page(*self.args)

    def test_duplicate_then_same_digest_withdrawal_on_page_two(self):
        source_history.enable(self.target.path, "lab")
        for n in range(49):
            row = self.publish(f"The final measurement is {n} ms.")
        grant = self.wb.grant("user", "lab")
        with self.wb.reader(grant["token"]) as reader:
            ref = reader.search("measurement")["results"][0]["ref"]
            asset = reader.pack_asset(dict(id="paper", items=[dict(ref=ref)], claims=[
                dict(id="result", text="Observed", by="user", requires=[0])]))
        record_use(*self.args, grant["token"], "r1", asset, transform="t",
                   extractions={row["doc_id"]: "e"})
        from warpbeam_management import lineage
        report = lineage.capture(self.cat, "imported", "r1", binding=self.key)
        pins = [report["outputs"][0]["ref"]]
        outputs = [dict(kind=k, name=k, version="1", digest="1"*64) for k in ("index", "memory")]
        lineage.derive(self.cat, "build", "v1", pins, outputs)
        self.assertEqual(self.publish("The final measurement is 48 ms.")["operation"], "duplicate")
        withdrawn = self.approve(publication.withdraw(self.target.path, "lab", row["doc_id"]))
        self.assertEqual(row["sha256"], withdrawn["sha256"])
        page = sync_page(*self.args)
        self.assertEqual((page["applied"], page["observed"]), (50, 51))
        self.assertFalse(lineage.inspect_run(self.cat, "build")["stale"])
        self.assertEqual(pending(self.cat, self.key), [])
        walk = lineage._walk

        def one_edge(db, seeds, limit, **options):
            return walk(db, seeds, 1, **options)

        with patch.object(lineage, "_walk", one_edge):
            with self.assertRaisesRegex(CatalogError, "incomplete"):
                sync_page(*self.args)
        self.assertEqual(pending(self.cat, self.key), [])
        self.assertFalse(lineage.inspect_run(self.cat, "build")["stale"])
        self.assertEqual(sync_page(*self.args)["processed"], 1)
        self.assertEqual(sync_page(*self.args)["processed"], 0)
        self.assertTrue(lineage.inspect_run(self.cat, "build")["stale"])
        with self.assertRaisesRegex(CatalogError, "stale_input"):
            lineage.derive(self.cat, "late", "v1", pins, outputs)
        task, = pending(self.cat, self.key)
        self.assertEqual(task["run"], "r1")
        for _ in range(2):
            acknowledge(self.cat, self.key, **task)
        self.assertEqual(pending(self.cat, self.key), [])
        self.assertEqual(sync_page(*self.args)["processed"], 0)
        self.assertEqual(pending(self.cat, self.key), [])
        for kind in ("index", "memory"):
            self.assertEqual(len(lineage.pending(self.cat, kind)), 1)
        with self.cat._db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM receipt").fetchone()[0], 51)
            self.assertEqual(db.execute("SELECT count(*) FROM revision").fetchone()[0], 50)
            self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
