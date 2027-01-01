"""Session isolation, ranked definitions, and static hints for scoped readers."""
from pathlib import Path
import tempfile
import unittest

from warpbeam import WarpBeam, WarpBeamError, mcp
from warpbeam.service import Service


class Incremental(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.w = WarpBeam(Path(folder.name) / "lib")
        self.token = self.w.grant("reader", "lab")["token"]
        self.r = self.w.reader(self.token)
        self.addCleanup(self.r.close)

    def add(self, doc, body, rev=1):
        self.w.ingest_text("lab", doc, rev, body)

    def test_documents_and_modes(self):
        for i in range(4):
            self.add(f"{i}.md", "chapter summary" + str(i))
        first = self.r.search("chapter", incremental=True, limit=2)["results"]
        second = self.r.search("chapter", mode="literal", incremental=True, limit=2)["results"]
        self.assertEqual(len({x["ref"] for x in first + second}), 4)
        self.assertFalse(any("static_calls" in x for x in first + second))
        self.assertEqual(self.r.search("chapter", incremental=True)["diagnostic"]["reason"], "no_new_evidence")
        self.assertEqual(len(self.r.search("chapter")["results"]), 4)
        with self.w.reader(self.token) as other:
            self.assertEqual(len(other.search("chapter", incremental=True)["results"]), 4)
        self.add("0.md", "chapter updated", 2)
        self.assertIn("chapter updated", [x["snippet"] for x in self.r.search("chapter", incremental=True)["results"]])
        self.assertFalse(self.r.search("missing", incremental=True)["results"])
        with self.assertRaises(WarpBeamError):
            self.r.search("chapter", incremental="yes")
        with self.assertRaises(WarpBeamError):
            self.r.search("chapter", incremental=True, limit=51)

    def test_qualified_entry_and_followup(self):
        self.add("aaa.py", "import worker\nworker.render()")
        self.add("worker.py", "import util\ndef render():\n    return util.load()\n")
        self.add("util.py", "def load(): return parse()\ndef parse(): return 1")
        for query in ("worker render", "worker.render", "worker.render 读取资料", "render 读取资料",
                      "path:worker.py render 读取资料"):
            hit = self.r.search(query, mode="auto")["results"][0]
            self.assertEqual(hit["doc_id"], "worker.py")
            self.assertEqual(hit["static_calls"]["rows"], [
                ["worker.py", "render", 3, "util.py", "load", 1],
                ["util.py", "load", 1, "util.py", "parse", 2]])
            self.assertEqual(self.r.resolve(hit["ref"])["text"], hit["snippet"])
        self.assertNotIn("static_calls", self.r.search("render")["results"][0])
        self.assertFalse(self.r.search("path:aaa.py render 读取资料", mode="auto")["results"])
        self.assertFalse(self.r.search("worker render MISSING_CONSTANT", mode="auto")["results"])
        page = self.r.search("worker.render", mode="auto", incremental=True)
        self.assertEqual(len(page["results"]), 1)
        follow = self.r.search("worker.render", mode="auto", incremental=True)
        self.assertEqual(follow["results"][0]["doc_id"], "aaa.py")

    def test_scope_and_new_snapshot(self):
        self.add("root.py", "import util\ndef start(): return util.open_doc()")
        self.add("util.py", "def open_doc(): return next_step()\ndef next_step(): return 1")
        limited = self.w.grant("other", "lab", documents=["root.py"])
        with self.w.reader(limited["token"]) as reader:
            self.assertNotIn("static_calls", reader.search("root.start", mode="auto")["results"][0])
            self.assertFalse(reader.search("util next_step", mode="auto")["results"])
        self.assertIn("static_calls", self.r.search("root.start", mode="auto", incremental=True)["results"][0])
        self.w.withdraw("lab", "util.py", 2)
        self.assertNotIn("static_calls", self.r.search("root.start", mode="auto", incremental=True)["results"][0])

    def test_same_passage_different_function(self):
        self.add("same.py", "def alpha(): return beta()\ndef beta(): return gamma()\ndef gamma(): pass")
        for query in ("alpha", "beta"):
            result = self.r.search(query, mode="auto", incremental=True)
            self.assertEqual(result["results"][0]["static_calls"]["entry"], query)
        self.assertEqual(self.r.search("alpha", mode="auto", incremental=True)["diagnostic"]["reason"],
                         "no_new_evidence")
        self.add("broken.py", "def something():\n    return !")
        self.assertNotIn("static_calls", self.r.search("something", mode="auto")["results"][0])

    def test_mcp_incremental_opt_in(self):
        self.add("notes.md", "summary example")
        with Service(self.w.home) as svc:
            for enabled in (True, True, False):
                session = mcp.Session(svc, self.token, reader_profile=enabled)
                session.phase = "ready"
                params = dict(name="search", arguments=dict(query="summary", incremental=True))
                for i in (1, 0):
                    reply = session.dispatch(dict(jsonrpc="2.0", id=1, method="tools/call", params=params))
                    if enabled:
                        self.assertEqual(len(reply["result"]["structuredContent"]["results"]), i)
                    else:
                        self.assertTrue(reply["result"]["isError"])
