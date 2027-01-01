"""Regression checks for guided search and branch pagination."""
from pathlib import Path
import tempfile
import unittest

from warpbeam import WarpBeam, WarpBeamError, mcp
from warpbeam.actions import SearchFeedback
from warpbeam.service import Service


class GuidedSearch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.w = WarpBeam(Path(folder.name) / "lib")
        self.token = self.w.grant("reader", "lab")["token"]
        self.r = self.w.reader(self.token)
        self.addCleanup(self.r.close)

    def add(self, path, text, rev=1):
        self.w.ingest_text("lab", path + ".py", rev, text)

    def test_invalid_attempt_budget_and_no_echo(self):
        control = SearchFeedback()
        bad = control.check({"tool": "unexpected_private_value"}, ["search"], remaining=2)
        self.assertTrue(bad["retry"])
        self.assertNotIn("unexpected_private_value", str(bad))
        self.assertFalse(control.check(None, ["search"], remaining=1)["retry"])
        self.assertIsNone(control.check(dict(tool="search", query="valid"), ["search"], remaining=1))
        self.assertFalse(SearchFeedback().check({}, ["search"], remaining=0)["retry"])

    def test_search_diagnostic(self):
        with Service(self.w.home) as svc:
            session = mcp.Session(svc, self.token, reader_profile=True)
            session.phase = "ready"
            for args in ({}, {"query": ""}, {"query": 42}):
                request = dict(name="search", arguments=args)
                result = session.dispatch(dict(jsonrpc="2.0", id=1, method="tools/call", params=request))
                body = result["result"]["structuredContent"]
                self.assertEqual(body["diagnostic"]["reason"], "missing_query")

    def test_pagination_and_snapshot(self):
        body = "def start():\n" + "".join(f"    step{i}()\n" for i in range(19))
        body += "".join(f"def step{i}(): pass\n" for i in range(19))
        self.add("jobs", body)
        rows = []
        for index in range(3):
            result = self.r.search("jobs.start", mode="auto", incremental=True)
            page = result["results"][0]["static_calls"]
            self.assertEqual(page["truncated"], index < 2)
            self.assertEqual(len(page["context"]), len(page["rows"]))
            self.assertEqual(page["depth"], [1] * len(page["rows"]))
            rows.extend(page["rows"])
        self.assertEqual(len({r[4] for r in rows}), 19)
        self.assertFalse(self.r.search("jobs.start", mode="auto", incremental=True)["results"])
        self.add("jobs", body + "\n", 2)
        hit = self.r.search("jobs.start", mode="auto", incremental=True)["results"][0]
        self.assertEqual(hit["static_calls"]["rows"][0], rows[0])

    def test_depth_branch_context_and_qualified_path(self):
        self.add("left", "def format_row(): pass")
        self.add("right", "def format_row(): pass")
        self.add("flow", "import left, right\ndef start(): return process()\n"
                 "def process():\n    if ready: return left.format_row()\n    return right.format_row()")
        hit = self.r.search("flow.start", mode="auto")["results"][0]
        calls = hit["static_calls"]
        self.assertEqual(calls["depth"], [1, 2, 2])
        self.assertIn("if ready", calls["context"][1])
        path = ["start", "process", "format_row"]
        result = self.r.verify_chain(hit["ref"], path)
        self.assertEqual(result["candidate_modules"], ["left", "right"])
        self.assertEqual(result["citations"], [])
        result = self.r.verify_chain(hit["ref"], path, modules=[None, None, "right"])
        self.assertEqual(result["status"], "verified_static")
        self.assertEqual(result["citations"][-1]["anchor"]["doc_id"], "right.py")
        for modules in (["right"], [None, 4, None], [None, None, "../right"]):
            with self.assertRaises(WarpBeamError):
                self.r.verify_chain(hit["ref"], path, modules=modules)
        with self.assertRaises(WarpBeamError):
            self.r.verify_chain(hit["ref"], ["flow.start", "process"], modules=["right", None])

    def test_private_branch_is_not_a_candidate(self):
        self.add("main", "import hidden, visible\ndef run():\n    hidden.step()\n    visible.step()")
        for name in ("hidden", "visible"):
            self.add(name, "def step(): pass")
        grant = self.w.grant("limited", "lab", documents=["main.py", "visible.py"])
        with self.w.reader(grant["token"]) as reader:
            hit = reader.search("main.run", mode="auto", incremental=True)["results"][0]
            self.assertEqual([x[3] for x in hit["static_calls"]["rows"]], ["visible.py"])
            result = reader.verify_chain(hit["ref"], ["run", "step"], modules=[None, "hidden"])
            self.assertEqual(result["status"], "unverified")
            self.assertNotIn("candidate_modules", result)
