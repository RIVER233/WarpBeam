import json
import os
import tempfile
import unittest
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from warpbeam import WarpBeam, access, clients, delegation, pairing, vault
from warpbeam.cli import parser, run
from warpbeam.contracts import SourceError
from warpbeam.mcp import Session
from warpbeam.service import Service
from warpbeam.store import SourceStore


class Pairing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "library"
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        if os.name == "nt":
            keys = {}
            def fake(key, action, value=None):
                if action == "delete":
                    keys.pop(key, None)
                elif action == "save":
                    keys[key] = value
                else:
                    if key not in keys:
                        raise SourceError("credential_unavailable")
                    return keys[key]
            self.enterContext(patch.object(pairing, "_credential", fake))
        wb = WarpBeam(self.home)
        wb.ingest_text("lab", "a", 1, "Auroracell measurement.")
        wb.ingest_text("lab", "b", 1, "Hiddenlamp private.")
        self.args = ("pair", "Codex", "--trust-local", "--domain", "lab", "--project", "demo", "--doc", "a")
        self.result = self.agent(*self.args, "--delegate-to", "DSH")
        self.key = self.result["id"]
        self.svc = Service(self.home, pool=True)
        self.addCleanup(self.svc.close)

    def agent(self, *params):
        return run(parser().parse_args(["--home", str(self.home), "agent", *params]))[0]

    def connect(self):
        reader = pairing.Reader(self.home, self.key)
        self.addCleanup(reader.close)
        session = Session(self.svc, reader.token)
        session.phase = "ready"
        def call(name, **args):
            return reader.dispatch(session, dict(jsonrpc="2.0", id=1, method="tools/call",
                                                  params=dict(name=name, arguments=args)))
        return reader, call

    def test_same_session_rollover_scope_and_parallel_reader(self):
        r, call = self.connect()
        other, second = self.connect()
        old = r.token
        self.assertNotIn(old, json.dumps(self.agent("pairs")))
        self.assertNotIn("token", json.dumps(self.result))
        self.assertEqual(self.result["stdio"]["args"][-2:], ["--pair", self.key])
        self.assertEqual(call("search", query="Hiddenlamp")["result"]["structuredContent"]["results"], [])
        with patch("time.time", return_value=r.until-110):
            self.assertTrue(call("search", query="Auroracell")["result"]["structuredContent"]["results"])
            self.assertNotEqual(old, r.token)
            with SourceStore(self.home, readonly=True).connect() as db:
                with self.assertRaises(SourceError):
                    access.authorize(db, old)
                self.assertEqual(access.authorize(db, other.token)["id"], self.key)
            self.assertEqual(self.agent("pairs")["pairs"][0]["leases"], 2)
        with patch("time.time", return_value=r.until+1):
            self.assertTrue(second("search", query="Auroracell")["result"]["structuredContent"]["results"])

    def test_handoff_pause_resume_revoke(self):
        r, call = self.connect()
        def give(doc="a", agent="DSH", ttl=900):
            return call("library_grant_reader", doc=doc, agent=agent, ttl=ttl)["result"]
        for bad in (dict(doc="b"), dict(agent="other"), dict(ttl=901), dict(ttl=True)):
            self.assertTrue(give(**bad)["isError"])
        child = give()["structuredContent"]["profile"]
        self.assertTrue(clients.load(self.home, child))
        self.agent("pause", self.key)
        self.assertIn("error", call("search", query="Auroracell"))
        with self.assertRaises(SourceError):
            clients.load(self.home, child)
        self.agent("resume", self.key)
        with patch("time.time", return_value=r.until+1), self.assertRaises(SourceError):
            r.refresh(True)
        new, call = self.connect()
        self.agent("unpair", self.key)
        self.assertIn("error", call("search", query="Auroracell"))
        with self.assertRaises(SourceError):
            self.agent("resume", self.key)
        with self.assertRaises(SourceError):
            pairing.Reader(self.home, self.key)

    def test_no_implicit_delegation_or_revive(self):
        self.key = self.agent(*self.args)["id"]
        reader, call = self.connect()
        with self.assertRaises(SourceError):
            delegation.dispatch(self.home, reader.token, self.key, "lab", "library_grant_reader",
                                dict(doc="a", agent="DSH", ttl=15))
        access.revoke(self.home, self.key)
        with self.assertRaises(SourceError):
            reader.check()

    def test_idle_and_absolute_limits(self):
        last = self.result["last_used"]
        with patch("time.time", return_value=last+pairing.IDLE-30):
            r, _ = self.connect()
            self.assertEqual(r.until, last+pairing.IDLE)
        with patch("time.time", return_value=last+pairing.IDLE):
            with self.assertRaises(SourceError):
                r.refresh(True)
        self.key = self.agent(*self.args, "--days", "1")["id"]
        with patch("time.time", return_value=last+pairing.DAY-20):
            reader, _ = self.connect()
            self.assertLessEqual(reader.until, last+pairing.DAY+2)

    def test_preview_is_bound_to_revision_and_invalidates_all_leases(self):
        r, call = self.connect()
        child = call("library_grant_reader", doc="a", agent="DSH", ttl=600)["result"]["structuredContent"]
        params = ("rescope", self.key, "--doc", "b")
        preview = self.agent(*params)
        self.assertEqual((preview["added"], preview["removed"]), (["b"], ["a"]))
        r.check()
        WarpBeam(self.home).ingest_text("lab", "b", 2, "Newlamp changed.")
        with self.assertRaisesRegex(SourceError, "scope_changed"):
            self.agent(*params, "--confirm", preview["confirm"])
        confirm = self.agent(*params)["confirm"]
        self.agent(*params, "--confirm", confirm)
        with self.assertRaises(SourceError):
            clients.load(self.home, child["profile"])
        with self.assertRaises(SourceError):
            r.check()
        _, after = self.connect()
        self.assertTrue(after("search", query="Newlamp")["result"]["structuredContent"]["results"])
        self.assertFalse(after("search", query="Auroracell")["result"]["structuredContent"]["results"])

    def test_config_roundtrip_and_backup(self):
        codex = self.agent("pair-config", self.key, "--target", "Codex")
        parsed = tomllib.loads(codex["toml"])
        self.assertEqual(parsed["mcp_servers"][self.result["server"]], self.result["stdio"])
        dsh = self.agent("pair-config", self.key, "--target", "DSH")
        self.assertEqual(dsh[0]["insert"][0]["config"]["args"], self.result["stdio"]["args"])
        self.assertEqual(self.agent("pairs")["pairs"][0]["leases"], 0)
        reader, _ = self.connect()
        backup = self.root / "backup"
        vault.transfer(self.home, "backup", backup)
        with SourceStore(backup, readonly=True).connect() as db:
            self.assertFalse(db.execute("SELECT * FROM reader_pairs").fetchall())
            with self.assertRaises(SourceError):
                access.authorize(db, reader.token)
        reader.check()

    def test_simultaneous_renewals_and_revocation(self):
        readers = [self.connect()[0] for _ in range(4)]
        with patch("time.time", return_value=max(r.until for r in readers)-60):
            with ThreadPoolExecutor(max_workers=5) as pool:
                attempts = [pool.submit(r.refresh, True) for r in readers]
                pool.submit(access.revoke, self.home, self.key).result()
                for f in attempts:
                    try:
                        f.result()
                    except SourceError as exc:
                        self.assertEqual(str(exc), "profile_inactive")
            for reader in readers:
                with self.assertRaises(SourceError):
                    reader.check()
            self.assertEqual(self.agent("pairs")["pairs"][0]["leases"], 0)

    def test_revoke_during_dispatch(self):
        reader, call = self.connect()
        original = self.svc.agent_call
        def race(*args):
            reply = original(*args)
            access.revoke(self.home, self.key)
            return reply
        with patch.object(self.svc, "agent_call", race):
            result = call("search", query="Auroracell")
            self.assertIn("error", result)
            self.assertNotIn("Auroracell", json.dumps(result))

    @unittest.skipIf(os.name == "nt", "POSIX credential store")
    def test_missing_or_insecure_proof(self):
        path = self.root / ".warpbeam-pairs" / self.key
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path.chmod(0o644)
        with self.assertRaises(SourceError):
            pairing.Reader(self.home, self.key)
        path.chmod(0o600)
        path.write_text("x"*43)
        with self.assertRaises(SourceError):
            pairing.Reader(self.home, self.key)
        path.unlink()
        with self.assertRaisesRegex(SourceError, "credential_unavailable"):
            pairing.Reader(self.home, self.key)
