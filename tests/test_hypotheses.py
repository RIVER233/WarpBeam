"""Owner journal, projection replay and authenticated loopback stream."""
from dataclasses import replace
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from warpbeam import discovery, graph, intake_queue, lab_demo as demo, publication
from warpbeam.contracts import SourceError
from warpbeam.hypotheses import Journal
from warpbeam.lab import Server

TEST = dict(result="inconclusive", note="repeat", reviewer="analyst")
REVIEW = dict(decision="accepted", note="ok", reviewer="curator")


READING = "20–40 °C 的 S1 读数比（末值与初值之比，单位 1）采用均值。"


class Hypotheses(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.j = demo.seed(self.home)
        self.plan = dict(demo.DRAFT, pin=self.j.read()["fresh"]["pair"]["pin"])

    def register(self):
        self.j.append(0, "register", self.plan)

    def version(self, n=-1):
        return self.j.read()["versions"][n]

    def withdraw(self, doc):
        item = publication.withdraw(self.home, "lab", doc)
        intake_queue.decide(self.home, item["id"], "approve", item["plan"])
        publication.publish(self.home, item["id"])

    def test_frozen_protocol_and_independent_axes(self):
        for k in self.plan:
            with self.assertRaises(SourceError):
                self.j.append(0, "register", dict(self.plan, **{k: ""}))
        self.register()
        self.j.append(1, "review", REVIEW)
        with self.assertRaisesRegex(SourceError, "conflict"):
            self.j.append(1, "register", self.plan)
        demo.sample(self.j, 2)
        candidate, = self.version()["candidates"]
        self.assertEqual(candidate["unit"]["end"], candidate["definition"]["end"])
        self.j.append(2, "test", dict(TEST, candidate=candidate["candidate"], result="refute"))
        self.j.append(3, "register", dict(self.plan, prediction="new forecast"))
        old, new = Journal(self.home, "lab", demo.RULE.name, "S1").read()["versions"]
        self.assertEqual(old["plan"]["prediction"], self.plan["prediction"])
        self.assertEqual(old["review"], "accepted")
        self.assertEqual(old["tests"][0]["data"]["result"], "refute")
        self.assertEqual(new["plan"]["prediction"], "new forecast")
        self.assertEqual((new["review"], new["tests"], new["candidates"]), ("pending", [], []))
        self.assertEqual(Journal(self.home, "lab", demo.RULE.name, "other").read()["seq"], 0)

    def test_reject_prior_family_repeat_and_stale_submission(self):
        demo.add(self.home, "early", "reading", "先前" + READING, measurement=True)
        self.register()
        demo.add(self.home, "again", "reading", "先前" + READING, measurement=True)
        demo.add(self.home, "copy", "reading", "同源" + READING, family="method", measurement=True)
        self.assertEqual(self.version()["candidates"], [])
        demo.sample(self.j, 1)
        item, = self.version()["candidates"]
        self.withdraw(item["study"])
        with self.assertRaisesRegex(SourceError, "ineligible"):
            self.j.append(1, "test", dict(TEST, candidate=item["candidate"]))
        self.assertEqual(self.j.read()["seq"], 1)

    def test_test_withdrawal_does_not_rewrite_history(self):
        self.register()
        demo.sample(self.j, 1)
        item, = self.version()["candidates"]
        self.j.append(1, "test", dict(TEST, candidate=item["candidate"]))
        with self.assertRaisesRegex(SourceError, "ineligible"):
            self.j.append(2, "test", dict(TEST, candidate=item["candidate"]))
        self.withdraw(item["study"])
        version = self.version()
        self.assertIsNone(version["tests"][0]["live"])
        self.assertEqual(version["dependency"], "matched")
        self.assertNotIn("1.051", json.dumps(version, ensure_ascii=False))
        self.assertEqual(version["tests"][0]["data"]["receipt"], item["receipt"])

    def test_recheck_dependencies_at_write_and_read(self):
        self.register()
        self.j.append(1, "review", REVIEW)
        self.withdraw("method")
        self.assertEqual(self.version()["dependency"], "needs_review")
        self.assertEqual(self.version()["review"], "accepted")
        self.assertIsNone(self.version()["pair"])
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.append(2, "review", REVIEW)
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.append(2, "register", self.plan)
        self.assertNotIn("方法手册", json.dumps(self.version(), ensure_ascii=False))

    def test_new_exception_and_new_rule(self):
        self.register()
        demo.add(self.home, "block", "compensation", "20–40 °C 已启用补偿。")
        self.assertEqual(self.version()["dependency"], "blocked")
        discovery.publish(self.home, "lab", replace(demo.RULE, revision=2, exceptions=()))
        self.assertEqual(self.version()["dependency"], "rule_changed")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.append(1, "register", self.plan)

    def test_rejected_measurement_and_multiple_outcomes(self):
        self.register()
        for i, result in enumerate(("support", "refute", "inconclusive"), 1):
            demo.sample(self.j, i)
            item, = self.version()["candidates"]
            self.j.append(i, "test", dict(TEST, candidate=item["candidate"], result=result))
        graph.review(self.home, item["link"], "curator", "rejected", expected=1)
        self.assertEqual([bool(e["live"]) for e in self.version()["tests"]], [True, True, False])

    def test_page_keeps_old_families_spent_and_rechecks_pins(self):
        self.register()
        demo.sample(self.j, 1)
        measurement, = self.version()["candidates"]
        self.j.append(1, "test", dict(TEST, candidate=measurement["candidate"]))
        for seq in range(2, 13):
            self.j.append(seq, "register", self.plan)
        demo.add(self.home, "late", "reading", "同一研究补充报告" + READING, family=measurement["study"],
                 measurement=True)
        page = self.j.window()
        self.assertEqual(page["latest"], 12)
        self.assertEqual(page["versions"], self.j.read()["versions"][-8:])
        self.assertEqual(page["versions"][-1]["candidates"], [])
        self.assertEqual(self.j.window(2)["versions"], self.j.read()["versions"][:2])
        self.withdraw("calibration")
        self.assertEqual(self.j.window(1)["versions"][0]["dependency"], "needs_review")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.j.append(13, "review", REVIEW)

    def test_writes_do_not_materialize_the_journal(self):
        from unittest.mock import patch
        with patch.object(self.j, "_snapshot", side_effect=AssertionError("history read")):
            self.register()
            self.j.append(1, "review", REVIEW)
            with self.assertRaisesRegex(SourceError, "conflict"):
                self.j.append(1, "review", REVIEW)
        demo.sample(self.j, 2)
        item, = self.j.window()["versions"][0]["candidates"]
        with patch.object(self.j, "_snapshot", side_effect=AssertionError("history read")):
            self.j.append(2, "test", dict(TEST, candidate=item["candidate"]))
        self.assertEqual(self.j.read()["seq"], 3)

    def test_page_rejects_bad_versions(self):
        for n in (False, -1, 2**65):
            with self.assertRaisesRegex(SourceError, "invalid_version"):
                self.j.window(n)

    def test_stream_requires_capability_and_tracks_external_writes(self):
        with Server(self.j) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            def post(path, headers, data=None):
                conn = HTTPConnection(server.host, timeout=5)
                self.addCleanup(conn.close)
                conn.request("POST", path, json.dumps(data), headers)
                return conn.getresponse()
            try:
                headers = {"Content-Type": "application/json", "Origin": "http://" + server.host}
                self.assertEqual(post("/stream", headers).status, 403)
                headers["Authorization"] = "Bearer " + server.secret
                self.assertEqual(post("/stream", dict(headers, Origin="null")).status, 403)
                stream = post("/stream", headers)
                self.assertEqual(stream.status, 200)
                def snapshot():
                    while line := stream.readline():
                        if line.strip():
                            return json.loads(line)
                    self.fail("stream closed")
                self.assertEqual(snapshot()["seq"], 0)
                self.register()
                self.assertEqual(snapshot()["seq"], 1)
                self.assertEqual(post("/append", headers, dict(action="review", expected=1, data=REVIEW)).status, 200)
                self.assertEqual(snapshot()["versions"][0]["review"], "accepted")
                self.withdraw("method")
                self.assertEqual(snapshot()["versions"][0]["dependency"], "needs_review")
                self.assertNotEqual(post("/append", headers, dict(action="sample", expected=2)).status, 200)
                stream.close()
            finally:
                server.shutdown()
                thread.join(timeout=3)
