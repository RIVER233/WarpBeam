"""Transaction boundaries, abrupt process exit and derived index compatibility."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from warpbeam import access, retrieval
from warpbeam.contracts import Event, SourceError
from warpbeam.service import Service
from warpbeam.store import SourceStore, apply_locked


def event(text, revision=1, name="rule"):
    return Event("source/1", "policy", name, "upsert", revision, "text/plain", sha256(text).hexdigest())


OLD = b"Policy edition one.\n\nCheck the log quarterly."
NEW = b"Policy edition two.\n\nCheck the log monthly."


def crash(home, stage):
    store = SourceStore(home)
    with store.connect() as db:
        db.execute("PRAGMA cache_size=4")
        db.execute("BEGIN IMMEDIATE")
        if stage == "cleared":
            retrieval.clear_index(db, ("policy", "rule"))
            os._exit(81)
        apply_locked(db, event(NEW, 2), lambda: NEW)
        if stage == "staged":
            # Force dirty pages out of the small connection cache before exit.
            data = b"spare " * 20000
            apply_locked(db, event(data, name="spill"), lambda: data)
            os._exit(82)
    os._exit(83)


class Systems(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.store = SourceStore(self.home)
        self.put(OLD)
        self.ref = self.store.search("quarterly")["results"][0]["ref"]
        self.put(b"Policy appendix remains available.", name="appendix")
        self.token = access.grant(self.home, "reader", "policy", documents=["rule","appendix"])["token"]

    def put(self, body, revision=1, name="rule"):
        change = event(body, revision, name)
        (self.home / change.sha256).write_bytes(body)
        return self.store.ingest(change, self.home)

    def scoped(self):
        result, status, code = Service(self.home).agent_call(self.token, "search", {"query":"policy"})
        self.assertEqual((status, code), (200, 0))
        return result

    def verify(self, committed):
        with self.store.connect() as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            db.execute("INSERT INTO passages(passages) VALUES('integrity-check')")
        self.assertEqual(self.store.status("policy","rule")["revision"], 2 if committed else 1)
        self.assertEqual(self.store.resolve(self.ref)["status"], "stale" if committed else "ok")
        self.assertEqual(len(self.store.search("monthly")["results"]), int(committed))
        self.assertEqual(len(self.store.search("quarterly")["results"]), int(not committed))
        self.assertFalse(self.store.search("spare")["results"])
        self.assertEqual(len(self.scoped()["results"]), 2)

    def test_process_exit_and_replay(self):
        for stage, code in (("cleared",81), ("staged",82), ("committed",83)):
            with self.subTest(stage=stage):
                result = subprocess.run([sys.executable, "-B", __file__, "--interrupt", stage, str(self.home)],
                                        timeout=20, capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
                self.verify(stage == "committed")
        self.assertEqual(self.put(NEW, 2), "duplicate")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.put(OLD)
        self.verify(True)

    def test_full_rolls_back(self):
        body = b"volume " * 100000
        with self.assertRaises(sqlite3.OperationalError) as failure:
            with self.store.connect() as db:
                pages = db.execute("PRAGMA page_count").fetchone()[0]
                db.execute(f"PRAGMA max_page_count={pages}")
                db.execute("BEGIN IMMEDIATE")
                apply_locked(db, event(body,2), lambda:body)
        self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.verify(False)
        self.assertEqual(self.put(NEW,2), "applied")
        self.verify(True)

    def test_same_base_writers(self):
        barrier = Barrier(2, timeout=8)
        writers = [access.grant(self.home, name, "policy", "manager", ["update"],
                                documents=["rule"])["token"] for name in ("a","b")]

        def attempt(i):
            barrier.wait()
            return Service(self.home).agent_call(writers[i], "update", dict(
                doc_id="rule", expected_revision=1, text=f"Policy update {i}"))[1]

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, (0,1)))
        self.assertEqual(sorted(results), [200,409])
        self.assertEqual(self.store.search("update")["results"][0]["snippet"],
                         f"Policy update {results.index(200)}")
        self.assertEqual(self.store.resolve(self.ref)["status"], "stale")

    def test_old_partial_and_wrong_ranges(self):
        self.put(b"Policy confidential.", name="hidden")
        self.put(b"Policy additional.", name="ignored")
        expected = self.scoped()
        self.assertEqual({r["doc_id"] for r in expected["results"]}, {"rule","appendix"})
        for sql in ("UPDATE passage_ranges SET last_id=first_id WHERE doc_id='rule'",
                    "UPDATE passage_ranges SET first_id=4,last_id=4 WHERE doc_id='rule'",
                    "DROP TABLE passage_ranges"):
            with self.store.connect() as db:
                db.execute(sql)
            self.assertEqual(self.scoped(), expected)
            self.assertEqual(self.store.resolve(self.ref)["status"], "ok")
        self.put(b"Policy confidential revised.", 2, "hidden")
        self.assertEqual(self.scoped(), expected)
        self.put(NEW, 2)
        self.verify(True)
        self.assertEqual(len(self.store.search("confidential")["results"]), 1)

    def test_scoped_ranks_match_legacy_scan_with_reused_rowids(self):
        self.put(b"Policy hidden policy policy.", name="hidden")
        self.put(b"Policy rare.\n\nPolicy policy.\n\nPolicy archive.", 2)
        self.put(b"Appendix policy.\n\nPolicy filing.", 2, "appendix")
        scoped = self.scoped()
        self.assertEqual(len(scoped["results"]), 5)
        self.assertTrue(all("hidden" not in hit["snippet"] for hit in scoped["results"]))
        with self.store.connect() as db:
            db.execute("DROP TABLE passage_ranges")
        self.assertEqual(self.scoped(), scoped)

    def test_damaged_hint_cannot_erase_neighbour(self):
        with self.store.connect() as db:
            db.execute("UPDATE passage_ranges SET first_id=3,last_id=3 WHERE doc_id='rule'")
        self.put(NEW, 2)
        self.verify(True)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM passages").fetchone()[0], 3)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--interrupt" and sys.argv[2] in ("cleared","staged","committed"):
        crash(Path(sys.argv[3]), sys.argv[2])
    else:
        unittest.main()
