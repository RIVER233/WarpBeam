"""Check real fixed-profile launches, independently of the owner's environment."""
import json
import subprocess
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

    def exchange(self, profile, *calls):
        launch = profile["stdio"]
        frames = [
            dict(jsonrpc="2.0", id=0, method="initialize", params=dict(
                protocolVersion="2025-11-25", capabilities={},
                clientInfo=dict(name="workflow-test", version="1"))),
            dict(jsonrpc="2.0", method="notifications/initialized"),
        ]
        frames.extend(dict(jsonrpc="2.0", id=i, method="tools/call",
                           params=dict(name=name, arguments=args))
                      for i, (name, args) in enumerate(calls, 1))
        payload = "".join(json.dumps(frame) + "\n" for frame in frames)
        proc = subprocess.run([launch["command"], *launch["args"]], cwd=self.home,
                              input=payload.encode(), capture_output=True, timeout=20)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        replies = list(map(json.loads, proc.stdout.splitlines()))
        self.assertEqual([r["id"] for r in replies], list(range(len(calls) + 1)))
        return [r["result"]["structuredContent"] for r in replies[1:]]

    def test_reopen_notebook_after_revision_over_stdio(self):
        flags = ("--domain", "lab", "--doc", "rule", "--doc", "trial",
                 "--memory", "plan", "--continuous")
        writer = self.agent("connect", "writer", *flags, "--memory-write")
        reader = self.agent("connect", "peer", *flags)
        self.assertNotIn("save_memory", reader["tools"])
        hits = self.exchange(writer, ("search", {"query": "Limit"}), ("search", {"query": "Observed"}))
        refs = [hit["results"][0]["ref"] for hit in hits]
        quotes = ["5 ms", "4 ms"]
        locs = self.exchange(writer, *(("locate_evidence", dict(ref=r, quote=q))
                                       for r, q in zip(refs, quotes)))
        items = [dict(anchor=x["anchor"]) for x in locs]
        claims = [dict(id="limit", requires=[0]), dict(id="measurement", requires=[1]),
                  dict(id="fit", requires=[], depends_on=["measurement", "limit"])]
        rows = [dict(c, by="writer", text=t) for c, t in zip(claims, [*quotes, "Meets limit"])]
        asset, = self.exchange(writer, ("pack_asset", dict(id="study", items=items, claims=rows)))
        saved, = self.exchange(writer, ("save_memory", dict(asset=asset)))
        self.assertEqual(saved["status"], "saved")
        read = ("read_memory", {"id": "study"})
        report = ("audit_report", dict(items=items, claims=claims))
        current, resolved, audit = self.exchange(reader, read, ("resolve_anchor", items[0]), report)
        self.assertEqual(current["asset"], asset)
        self.assertEqual(resolved["text"], "5 ms")
        self.assertEqual(audit["status"], "current")
        self.wb.ingest_text("lab", "rule", 2, "Limit 3 ms")
        stale, changed = self.exchange(reader, read, report)
        self.assertNotIn("asset", stale)
        self.assertEqual(stale["current_items"], [dict(index=1, item=items[1])])
        self.assertEqual(changed["review"], stale["audit"]["review"])
        self.assertEqual([r["id"] for r in changed["review"]], ["limit", "fit"])
        self.assertEqual(changed["report_sha256"], audit["report_sha256"])
        self.assertEqual(changed["status"], "needs_review")
        selector = dict(claim="fit", index=0)
        explained, = self.exchange(reader, ("audit_report", dict(report[1], explain=selector)))
        with self.wb.reader(clients.load(self.home, reader["profile"])) as sdk:
            self.assertEqual(sdk.audit_report(items, claims, explain=selector), explained)
        self.assertEqual(explained.pop("explanation"), dict(index=0, path=["fit", "limit"], status="stale"))
        self.assertEqual(explained, changed)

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
