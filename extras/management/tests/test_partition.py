"""Synthetic post-delete exports. The tests never locate a user dataset."""
from dataclasses import replace
import hashlib
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from warpbeam_management import Catalog, CatalogError, Target
from warpbeam_management.partition import Control, Partition, Permit, Request, admit, compare, require_current, ticket
from warpbeam_management.partition_host import TrialLedger

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    pa = None


def _in_new_process(ledger_path, catalog_path, target, request, permit):
    ledger = TrialLedger(ledger_path)
    try:
        return ledger.compare(Catalog(catalog_path), target, request, lambda *_: permit)
    except CatalogError as exc:
        return str(exc)


class Admission(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "one.parquet"
        self.path.write_bytes(b"placeholder")
        self.db = Catalog.create(root / "catalog.db")
        self.target = Target(self.path, "snapshot-copy")
        binding = self.db.register("test", host="local", role="backup", kind="file",
                                   scope="local", capabilities=["analyze"])
        self.db.claim(binding["id"], self.target)
        self.now = int(time.time())
        self.manifest = Partition(binding["id"], binding["epoch"], "catalog1", "table1", "s32",
                                  "jan", self.now - 60, "pages", 11, "0"*64, "b"*64, "hold1", 5, 7)
        self.pin()

    def pin(self):
        data = self.path.read_bytes()
        m = replace(self.manifest, size=len(data), sha256=hashlib.sha256(data).hexdigest())
        self.ask = Request("run1", "owner1", m, Control(3, 1, 298))
        self.grant = Permit(ticket(self.ask), "decision1", m.snapshot, m.recovery_epoch,
                            m.watermark, self.now - 1, self.now + 300, True)

    def current(self, *args):
        return self.grant

    def test_preflight_never_runs_a_query(self):
        with patch("warpbeam_management.partition._compute", side_effect=AssertionError):
            result = admit(self.db, self.target, self.ask, self.current)
            self.assertEqual(result["status"], "metadata_only")
        self.assertNotIn(str(self.path), str(result))

    def test_no_authority_no_data(self):
        with patch("warpbeam_management.partition.os.open", side_effect=AssertionError):
            for change in (dict(active=False), dict(recovery_epoch=4), dict(watermark=8),
                           dict(expires=self.now), dict(snapshot="s33"), dict(request_digest="a"*64)):
                with self.subTest(change=change), self.assertRaises(CatalogError):
                    compare(self.db, self.target, self.ask, lambda *a: replace(self.grant, **change))
            with self.assertRaises(CatalogError):
                compare(self.db, self.target, self.ask, None)
            self.db.freeze(self.manifest.binding)
            with self.assertRaises(CatalogError):
                compare(self.db, self.target, self.ask, self.current)

    def test_plan_and_controls_are_bound(self):
        for change in (dict(unit="kg"), dict(partition="feb"), dict(table_id="other"),
                       dict(delete_receipt="c"*64), dict(retention_ref="other"), dict(deletes="raw"),
                       dict(columns=("item_key",)), dict(query="other"), dict(schema="other")):
            with self.subTest(change=change), self.assertRaises(CatalogError):
                admit(self.db, self.target, replace(self.ask, source=replace(self.ask.source, **change)), self.current)
        for change in (dict(max_bytes=1), dict(max_rows=2), dict(owner="other"),
                       dict(expected=Control(3, 0, 298)), dict(timeout_ms=0), dict(recipient="other")):
            with self.subTest(change=change), self.assertRaises(CatalogError):
                admit(self.db, self.target, replace(self.ask, **change), self.current)

    def test_nonadditive_unit(self):
        for unit in ("%", "percent", "pct", "celsius"):
            with self.assertRaises(ValueError):
                ticket(replace(self.ask, source=replace(self.ask.source, unit=unit)))

    def test_missing_isolation_before_open(self):
        with patch("warpbeam_management.partition.sys.platform", "win32"), \
                patch("warpbeam_management.partition.os.open", side_effect=AssertionError):
            with self.assertRaisesRegex(CatalogError, "isolation_unavailable"):
                compare(self.db, self.target, self.ask, self.current)

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_expires_in_final_catalog_check(self):
        clock = [self.now]
        checked = self.db._checked
        reads = []
        def inspect(*args):
            result = checked(*args)
            reads.append(True)
            if len(reads) == 3:
                clock[0] = self.grant.expires + 1
            return result
        with patch("warpbeam_management.partition.time.time", side_effect=lambda: clock[0]), \
                patch.object(self.db, "_checked", side_effect=inspect), \
                patch("warpbeam_management.partition._compute", return_value=self.ask.expected):
            with self.assertRaisesRegex(CatalogError, "unavailable"):
                compare(self.db, self.target, self.ask, self.current)
            self.assertEqual(len(reads), 3)

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_missing_and_same_size_replacement(self):
        self.path.write_bytes(b"changedfile")
        with self.assertRaisesRegex(CatalogError, "changed_input"):
            compare(self.db, self.target, self.ask, self.current)
        self.path.rename(self.path.with_suffix(".gone"))
        with self.assertRaises(CatalogError):
            admit(self.db, self.target, self.ask, self.current)

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_stop_before_return_and_after_open(self):
        for n in (2, 3):
            ticks = iter([self.grant]*(n-1) + [replace(self.grant, active=False)])
            with patch("warpbeam_management.partition._compute", return_value=self.ask.expected) as work:
                with self.assertRaises(CatalogError):
                    compare(self.db, self.target, self.ask, lambda *args: next(ticks))
                self.assertEqual(work.call_count, n - 2)

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_changed_during_comparison(self):
        def changed(*args):
            self.path.write_bytes(b"changedfile")
            return self.ask.expected
        with patch("warpbeam_management.partition._compute", side_effect=changed):
            with self.assertRaisesRegex(CatalogError, "changed_input"):
                compare(self.db, self.target, self.ask, self.current)

    def export(self, keys, partitions, amounts, *, extra=False):
        fields = dict(item_key=keys, partition=partitions, amount=pa.array(amounts, type=pa.int64()))
        if extra:
            fields["extra"] = keys
        pq.write_table(pa.table(fields), self.path, compression="NONE", row_group_size=2)
        self.pin()

    @unittest.skipUnless(pa and pa.__version__ == "24.0.0" and sys.platform == "linux", "optional pyarrow profile")
    def test_real_parquet(self):
        self.export(["A", "B", "C"], ["jan"] * 3, [100, None, 198])
        def state():
            return [(p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest())
                    for p in (self.path, self.db.path)]
        before = state()
        first = compare(self.db, self.target, self.ask, self.current)
        again = compare(self.db, self.target, self.ask, self.current)
        self.assertEqual(first["result"], {"rows": 3, "unknown": 1, "known_sum": 298})
        self.assertEqual(first["result_digest"], again["result_digest"])
        self.assertEqual(before, state())
        self.assertNotIn(str(self.path), str(first))
        self.assertEqual(len(list(self.path.parent.iterdir())), 2)
        self.ask = replace(self.ask, expected=Control(3, 0, 298))
        self.grant = replace(self.grant, request_digest=ticket(self.ask))
        with self.assertRaisesRegex(CatalogError, "control_mismatch"):
            compare(self.db, self.target, self.ask, self.current)

    @unittest.skipUnless(pa and pa.__version__ == "24.0.0" and sys.platform == "linux", "optional pyarrow profile")
    def test_bad_partitions(self):
        for key, part, amount, extra in (("A", "jan", 198, False), ("C", "feb", 198, False),
                                         ("C", "jan", -1, False), ("C", "jan", 198, True),
                                         (" ", "jan", 198, False), ("A B", "jan", 198, False)):
            self.export(["A", "B", key], ["jan", "jan", part], [100, None, amount], extra=extra)
            with self.assertRaisesRegex(CatalogError, "invalid_partition"):
                compare(self.db, self.target, self.ask, self.current)
        base = pa.table(dict(item_key=["A", "B", "C"], partition=["jan"]*3, amount=[100, None, 198]))
        meta = {b"note": b"synthetic"}
        for table in (base.replace_schema_metadata(meta),
                      base.cast(base.schema.set(0, base.schema.field(0).with_metadata(meta)))):
            pq.write_table(table, self.path)
            self.pin()
            with self.assertRaisesRegex(CatalogError, "invalid_partition"):
                compare(self.db, self.target, self.ask, self.current)

    def test_projection_bounds_and_separate_use(self):
        for control in (Control(0, 0, 3), Control(3, 3, 3)):
            with self.assertRaisesRegex(CatalogError, "invalid_request"):
                ticket(replace(self.ask, expected=control))
        for change in ({"purpose": "owner-recall"}, {"retention": "approved-aggregate"}):
            with self.assertRaisesRegex(CatalogError, "invalid_request"):
                ticket(replace(self.ask, **change))
        recall = replace(self.ask, purpose="owner-recall", retention="approved-aggregate")
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            require_current(self.db, self.target, recall, self.current)
        permit = replace(self.grant, request_digest=ticket(recall), revision="recall")
        self.assertEqual(require_current(self.db, self.target, recall, lambda *_: permit), permit)
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            require_current(self.db, self.target, recall, lambda *_: replace(permit, expires=permit.expires+1),
                            permit)
        with self.assertRaisesRegex(CatalogError, "invalid_approval"):
            self.ledger([(recall, permit)])

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    def test_last_catalog_check_precedes_decision(self):
        from warpbeam_management import partition
        for stage in ("probe", "before_bytes", "before_return"):
            with self.subTest(stage=stage):
                self.pin()
                calls, reads = [], []
                check, fdopen = self.db._checked, partition.os.fdopen

                def stop():
                    self.grant = replace(self.grant, active=False)

                def runtime(deadline):
                    if stage == "probe":
                        stop()

                def checked(*args):
                    row = check(*args)
                    calls.append(True)
                    if ((len(calls) == 2 and stage == "before_bytes")
                            or (len(calls) == 3 and stage == "before_return")):
                        stop()
                    return row

                def opened(*args, **kwargs):
                    stream = fdopen(*args, **kwargs)
                    read = stream.read

                    def measure(*args):
                        reads.append(read(*args))
                        return reads[-1]
                    stream.read = measure
                    return stream

                with patch.object(self.db, "_checked", checked), patch.object(partition, "_runtime", runtime), \
                        patch.object(partition.os, "fdopen", side_effect=opened) as opened_spy, \
                        patch.object(partition, "_compute", return_value=self.ask.expected):
                    with self.assertRaisesRegex(CatalogError, "unavailable"):
                        compare(self.db, self.target, self.ask, self.current)
                    self.assertFalse(self.grant.active)
                    self.assertEqual(opened_spy.call_count, int(stage != "probe"))
                    self.assertEqual(reads, [b"placeholder"] if stage == "before_return" else [])

    def ledger(self, approvals=None, **limits):
        limits = {"max_calls": 2, "max_bytes": 2*self.ask.source.size, "max_ms": 20000, **limits}
        return TrialLedger.create(self.path.with_suffix(".trial"), approvals or [(self.ask, self.grant)], **limits)

    def second(self):
        request = replace(self.ask, run="run2")
        return request, replace(self.grant, request_digest=ticket(request), revision="decision2")

    def test_trial_pins_and_all_limits(self):
        second = self.second()
        with self.assertRaisesRegex(CatalogError, "invalid_approval"):
            self.ledger([(self.ask, self.grant), (second[0], replace(second[1], revision=self.grant.revision))])
        for budget in (dict(max_bytes=self.ask.source.size-1), dict(max_ms=self.ask.timeout_ms-1)):
            with tempfile.TemporaryDirectory() as tmp:
                limits = {"max_calls": 1, "max_bytes": 1000, "max_ms": 20000, **budget}
                ledger = TrialLedger.create(Path(tmp)/"trial", [(self.ask, self.grant)], **limits)
                with self.assertRaisesRegex(CatalogError, "trial_budget"):
                    ledger.compare(self.db, self.target, self.ask, self.current)
                self.assertEqual(ledger.usage()["attempts"], [])
        ledger = self.ledger()
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            ledger.compare(self.db, self.target, second[0], lambda *_: second[1])
        with self.assertRaisesRegex(CatalogError, "unavailable"):
            ledger.compare(self.db, self.target, self.ask, lambda *_: replace(self.grant, revision="new"))
        with self.assertRaises(FileExistsError):
            self.ledger()
        self.assertEqual(ledger.usage()["attempts"], [])

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_concurrent_limit_and_restart(self):
        from concurrent.futures import ThreadPoolExecutor
        grants = [(self.ask, self.grant), self.second()]
        ledger = self.ledger(grants, max_calls=1)

        def trial(pair):
            request, permit = pair
            try:
                receipt = TrialLedger(ledger.path).compare(self.db, self.target, request, lambda *_: permit)
                return receipt["status"]
            except CatalogError as exc:
                return str(exc)

        with patch("warpbeam_management.partition._compute", return_value=self.ask.expected) as work:
            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(sorted(pool.map(trial, grants)), ["matched", "trial_budget"])
            self.assertEqual(sorted(map(trial, grants)), ["attempt_spent", "trial_budget"])
            self.assertEqual(work.call_count, 1)
        usage = TrialLedger(ledger.path).usage()
        self.assertEqual(usage["remaining"], dict(calls=0, bytes=self.ask.source.size, ms=10000))
        self.assertEqual(usage["attempts"][0]["bytes_read"], self.ask.source.size)

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_failure_and_interruption_keep_reservation(self):
        second = self.second()
        ledger = self.ledger([(self.ask, self.grant), second])
        with patch("warpbeam_management.partition._compute", return_value=Control(0, 0, 0)):
            with self.assertRaisesRegex(CatalogError, "control_mismatch"):
                ledger.compare(self.db, self.target, self.ask, self.current)
        ledger._reserve(*second, time.monotonic()+5)
        ledger = TrialLedger(ledger.path)
        for request, permit in [(self.ask, self.grant), second]:
            with self.assertRaisesRegex(CatalogError, "attempt_spent"):
                ledger.compare(self.db, self.target, request, lambda *_: permit)
        usage = ledger.usage()
        self.assertEqual(usage["remaining"], dict(calls=0, bytes=0, ms=0))
        self.assertEqual([(x["state"], x["bytes_read"]) for x in usage["attempts"]],
                         [("failed", self.ask.source.size), ("reserved", None)])

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_delivery_recheck_after_settlement(self):
        ledger = self.ledger()
        def decision(*args):
            usage = ledger.usage()["attempts"]
            return replace(self.grant, active=not usage or usage[0]["state"] != "checked")
        with patch("warpbeam_management.partition._compute", return_value=self.ask.expected):
            with self.assertRaisesRegex(CatalogError, "unavailable"):
                ledger.compare(self.db, self.target, self.ask, decision)
        self.assertEqual(ledger.usage()["attempts"][0]["bytes_read"], self.ask.source.size)

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    def test_shorter_deadline_does_not_reissue_request(self):
        clock = [0.0]
        def slow(deadline):
            self.assertEqual(deadline, 0.1)
            clock[0] += 0.2
        with patch("warpbeam_management.partition._runtime", slow), \
                patch("warpbeam_management.partition.time.monotonic", side_effect=lambda: clock[0]), \
                patch("warpbeam_management.partition.os.open", side_effect=AssertionError):
            with self.assertRaisesRegex(CatalogError, "time_budget"):
                compare(self.db, self.target, self.ask, self.current, timeout_ms=100)
        self.assertEqual(ticket(self.ask), self.grant.request_digest)

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_file_growth_cannot_exceed_reservation(self):
        ledger = self.ledger()
        decisions = []
        def grew(*args):
            decisions.append(True)
            if len(decisions) == 3:  # Reservation, pre-open, read.
                with self.path.open("ab") as f:
                    f.write(b"not-approved")
            return self.grant
        with patch("warpbeam_management.partition._compute", return_value=self.ask.expected):
            with self.assertRaisesRegex(CatalogError, "changed_input"):
                ledger.compare(self.db, self.target, self.ask, grew)
        item, = ledger.usage()["attempts"]
        self.assertEqual(item["bytes_read"], 0)
        self.assertEqual(item["reserved_bytes"], self.ask.source.size)

    @unittest.skipUnless(sys.platform == "linux", "Linux read path")
    @patch("warpbeam_management.partition._runtime", lambda _: None)
    def test_lookup_cannot_hide_new_catalog_or_file_state(self):
        other = self.db.register("other", host="local", role="backup", kind="file",
                                 scope="local", capabilities=["analyze"])
        for action in ("unrelated", "revised", "frozen"):
            self.path.write_bytes(b"placeholder")
            calls = []
            def changed(*args):
                calls.append(True)
                if len(calls) == 3:
                    if action == "revised":
                        self.path.write_bytes(b"changedfile")
                    else:
                        self.db.freeze(other["id"] if action == "unrelated" else self.manifest.binding)
                return self.grant
            # Force all observed stamps to agree to simulate a coarse filesystem clock.
            with patch("warpbeam_management.partition._stamp", return_value=(1, 2, 11, 3, 4)), \
                    patch("warpbeam_management.partition._compute", return_value=self.ask.expected):
                if action == "unrelated":
                    result = compare(self.db, self.target, self.ask, changed)
                    self.assertEqual(result["status"], "matched")
                    self.assertEqual(len(calls), 4)
                else:
                    with self.assertRaises(CatalogError):
                        compare(self.db, self.target, self.ask, changed)
                    self.assertEqual(len(calls), 3)

    def test_blocked_decision_times_out(self):
        from threading import Event
        wait = Event()
        self.ask = replace(self.ask, timeout_ms=100)
        self.grant = replace(self.grant, request_digest=ticket(self.ask))
        ledger = self.ledger()
        def blocked(*args):
            wait.wait(timeout=5)
            return self.grant
        try:
            start = time.monotonic()
            with self.assertRaisesRegex(CatalogError, "time_budget"):
                ledger.compare(self.db, self.target, self.ask, blocked)
            self.assertLess(time.monotonic()-start, 3)
        finally:
            wait.set()
        self.assertEqual(ledger.usage()["attempts"], [])

    @unittest.skipUnless(pa and pa.__version__ == "24.0.0" and sys.platform == "linux", "optional pyarrow profile")
    def test_isolated_trial_and_delayed_display(self):
        self.export(["A", "B", "C"], ["jan"] * 3, [100, None, 198])
        second = self.second()
        ledger = self.ledger([(self.ask, self.grant), second])
        first = ledger.compare(self.db, self.target, self.ask, self.current)
        reopened = TrialLedger(ledger.path)
        from multiprocessing import get_context
        with get_context("spawn").Pool(1) as pool:
            def replay(request, permit):
                args = (ledger.path, self.db.path, self.target, request, permit)
                return pool.apply_async(_in_new_process, args).get(timeout=30)
            self.assertEqual(replay(self.ask, self.grant), "attempt_spent")
            again = replay(*second)
        self.assertEqual(first["result"], again["result"])
        self.assertNotEqual(first["result_digest"], again["result_digest"])
        self.assertEqual(reopened.verify(self.db, self.target, self.ask, self.current, first), first)
        with self.assertRaises(CatalogError):
            reopened.verify(self.db, self.target, self.ask, self.current, dict(first, bytes_read=0))
        with self.assertRaises(CatalogError):
            reopened.verify(self.db, self.target, self.ask, lambda *_: replace(self.grant, active=False), first)
        self.path.write_bytes(b"new release")
        with self.assertRaisesRegex(CatalogError, "changed_input"):
            reopened.verify(self.db, self.target, self.ask, self.current, first)
