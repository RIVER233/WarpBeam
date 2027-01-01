"""Check real fixed-profile launches, independently of the owner's environment."""
import tempfile
import unittest
from pathlib import Path

from warpbeam import WarpBeam, clients, memory, ranges
from warpbeam.cli import parser, run
from warpbeam.contracts import SourceError


class LaunchMatrix(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "library"
        self.wb = WarpBeam(self.home)
        self.wb.ingest_text("lab", "rule", 1, "Limit 5 ms")
        self.wb.ingest_text("lab", "trial", 1, "Observed 4 ms")

    def agent(self, *args):
        return run(parser().parse_args(["--home", str(self.home), "agent", *args]))[0]

    def test_continuous_profile_lifecycle(self):
        config = self.home.parent / "config.toml"
        args = ("setup", "study", "--domain", "papers", "--codex-config", str(config))
        original = self.agent(*args)
        with self.assertRaisesRegex(SourceError, "setup_scope_changed"):
            self.agent(*args, "--continuous")
        p = self.agent(*args, "--continuous", "--rotate")
        self.assertEqual(p["server"], original["server"])
        key = p["profile"]
        self.assertEqual(p["stdio"], self.agent(*args, "--continuous")["stdio"])
        self.assertEqual(self.agent("check", key)["stdio"], p["stdio"])
        self.assertIn("--continuous", config.read_text(encoding="utf-8"))
        cap = self.agent("capabilities", key, "--workflow", "anchors")
        self.assertTrue(cap["workflows"]["anchors"]["available"])
        self.assertEqual(set(cap["tools"]), set(ranges.NAMES))
        self.assertNotIn("save_memory", p["tools"])
        with self.assertRaisesRegex(SourceError, "setup_scope_changed"):
            self.agent(*args)
        self.agent("disconnect", key)
        self.assertFalse(clients.continuous_marker(self.home, key).exists())

    def test_fixed_readers(self):
        core = {"describe", "read", "resolve", "search", "list_documents", "audit_report"}
        for name, flags, launch, notebook in (
            ("basic", [], [], ()),
            ("graph", ["--graph"], ["--graph"], ()),
            ("notes", ["--memory", "study"], ["--discovery", "--retrieval"], memory.NAMES[:2]),
            ("writer", ["--memory", "study", "--memory-write"],
             ["--discovery", "--retrieval"], memory.NAMES),
        ):
            with self.subTest(name=name):
                p = self.agent("connect", name, "--domain", "lab", "--doc", "rule", *flags)
                tools = set(p["tools"])
                self.assertTrue(core <= tools)
                if name == "basic":
                    self.assertEqual(tools, core)
                self.assertEqual(tools.intersection(memory.NAMES), set(notebook))
                self.assertEqual("evidence_paths" in tools, name == "graph")
                self.assertTrue(tools.isdisjoint(ranges.NAMES))
                self.assertEqual(p["documents"], ["rule"])
                self.assertEqual(p["stdio"]["args"][-1-len(launch):], [p["profile"], *launch])
                self.assertEqual(self.agent("check", p["profile"]), p)
                self.assertNotIn(clients.load(self.home, p["profile"]), str(p))
                config = self.home.parent / "config.toml"
                key = p["profile"]
                clients.register(self.home, key, "Codex", config)
                status = clients.inspect_config(self.home, key, "Codex", config)
                self.assertEqual(status["state"], "registered")
                self.assertEqual(status["command"], [p["stdio"]["command"], *p["stdio"]["args"]])
