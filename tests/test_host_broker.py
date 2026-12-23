"""Real stdio -> local IPC -> owner tests, no model or network service."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, clients, host_broker, pairing, vault
from warpbeam.cli import parser, run
from warpbeam.contracts import SourceError
from warpbeam.store import SourceStore


SUPPORTED = sys.platform.startswith("linux") or (
    os.name == "nt" and all(importlib.util.find_spec(m) for m in ("win32pipe", "psutil", "win32cred")))

HOST = """
import subprocess, sys
sys.exit(subprocess.run(sys.argv[1:]).returncode)
"""


@unittest.skipUnless(SUPPORTED, "local broker platform dependencies")
class BrokerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "library"
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.first = self.root / "host one.py"
        self.second = self.root / "host two.py"
        self.first.write_text(HOST)
        self.second.write_text(HOST)
        wb = WarpBeam(self.home)
        wb.ingest_text("lab", "A", 1, "Azurelamp note")
        wb.ingest_text("lab", "B", 1, "Copperglow note")
        self.exe = str(Path(sys._base_executable if os.name == "nt" else sys.executable).resolve())
        self.broker = host_broker.Broker(self.home).start()
        self.addCleanup(self.broker.close)
        self.pair = self.agent("pair", "A", "--project", "lab", "--domain", "lab", "--doc", "A",
                               "--doc", "B", "--host-exe", self.exe, "--host-script", str(self.first),
                               "--delegate-to", "B", "--delegate-exe", self.exe, "--delegate-script", str(self.second))
        self.key = self.pair["id"]
        self.addCleanup(self.agent, "unpair", self.key)

    def agent(self, *args):
        return run(parser().parse_args(["--home", str(self.home), "agent", *args]))[0]

    def invoke(self, entry, host, name="search", denied=False, **args):
        frames = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-11-25", capabilities={},
                                                      clientInfo=dict(name="A", version="1"))),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/call", params=dict(name=name, arguments=args))]
        data = "".join(json.dumps(dict(m,jsonrpc="2.0"))+"\n" for m in frames)
        proc = subprocess.run([sys.executable, str(host), entry["command"], *entry["args"]],
                              cwd=self.root, input=data, text=True, capture_output=True, timeout=25)
        if denied:
            self.assertEqual(proc.returncode, 6, proc.stderr)
            self.assertEqual(proc.stdout, "")
            return
        self.assertEqual(proc.returncode, 0, proc.stderr)
        init, reply = map(json.loads, proc.stdout.splitlines())
        self.assertIn("serverInfo", init["result"])
        return reply["result"]["structuredContent"]

    def test_launch_copy_script_replacement_and_direct_path(self):
        entry = self.pair["stdio"]
        self.assertNotIn(str(self.home), str(entry))
        self.assertIn("bridge", entry["args"])
        with self.assertRaisesRegex(SourceError, "host_required"):
            pairing.Reader(self.home, self.key)
        self.invoke(entry, self.second, denied=True)
        self.assertTrue(self.invoke(entry, self.first, query="Azurelamp")["results"])
        self.first.write_text(HOST + "\n# updated")
        self.invoke(entry, self.first, denied=True)
        with self.assertRaisesRegex(SourceError, "host_script_required"):
            host_broker.pin(self.exe)

    def test_recipient_isolated_and_parent_pause(self):
        result = self.invoke(self.pair["stdio"], self.first, "library_grant_reader",
                             doc="A", agent="B", ttl=300)
        key, entry = result["profile"], result["stdio"]
        self.assertFalse(clients.secret(self.home, key).exists())
        self.invoke(entry, self.first, denied=True)
        self.assertTrue(self.invoke(entry, self.second, query="Azurelamp")["results"])
        self.assertFalse(self.invoke(entry, self.second, query="Copperglow")["results"])
        with self.assertRaisesRegex(SourceError, "denied"):
            self.agent("rescope", key, "--doc", "B")
        self.agent("pause", self.key)
        self.agent("resume", self.key)
        self.invoke(entry, self.second, denied=True)

    def test_capacity_and_readiness(self):
        name = host_broker.channel(self.home)
        with self.assertRaisesRegex(SourceError, "broker_running"):
            host_broker.Broker(self.home).start()
        self.assertTrue(host_broker.responsive(name))
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(self.invoke, self.pair["stdio"], self.first, query="Azurelamp")
                    for _ in range(4)]
            for job in jobs:
                self.assertEqual(job.result()["results"][0]["doc_id"], "A")
        # Hold all available permits: readiness remains independent of reader slots.
        held = 0
        try:
            while self.broker.sessions.acquire(False):
                held += 1
            self.assertGreater(held, 0)
            self.assertTrue(host_broker.responsive(name))
            self.invoke(self.pair["stdio"], self.first, denied=True)
        finally:
            for _ in range(held):
                self.broker.sessions.release()
        self.assertTrue(self.invoke(self.pair["stdio"], self.first, query="Azurelamp")["results"])

    def test_snapshot_and_inactive_config(self):
        out = self.root / "snapshot"
        vault.transfer(self.home, "backup", out)
        with SourceStore(out, readonly=True).connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM host_bindings").fetchone()[0], 0)
        self.agent("pause", self.key)
        with self.assertRaisesRegex(SourceError, "profile_inactive"):
            self.agent("pair-config", self.key, "--target", "Codex")
        self.invoke(self.pair["stdio"], self.first, denied=True)
