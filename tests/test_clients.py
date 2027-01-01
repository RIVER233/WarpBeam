import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest

from warpbeam import access, benchmark, clients, panel
from warpbeam.contracts import SourceError


class ClientProfiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "lab space 中文"
        benchmark.demo(self.home)

    def test_client_configs_and_revocation(self):
        key = clients.issue(self.home, "codex", "lab", "reader", [], 600, ["EF-204"])
        token = clients.load(self.home, key)
        for client in clients.TARGETS:
            snippet = clients.render(self.home, key, client)
            self.assertNotIn(token, snippet)
            mapping = tomllib.loads(snippet) if client == "Codex" else json.loads(snippet)
            spec, = next(iter(mapping.values())).values()
            self.assertEqual([spec["command"], *spec["args"]], clients.command(self.home, key))
        access.revoke(self.home, key)
        with self.assertRaises(SourceError):
            clients.load(self.home, key)
        with self.assertRaises(SourceError):
            clients.load(self.home, "../x")

    def test_profile_selects_only_own_grant(self):
        manager = clients.issue(self.home, "a", "lab", "manager", [], 60, None)
        reader = clients.issue(self.home, "b", "lab", "reader", [], 60, None)
        clients.secret(self.home, reader).write_text(clients.load(self.home, manager))
        with self.assertRaises(SourceError):
            clients.load(self.home, reader)

    def test_profile_launch(self):
        key = clients.issue(self.home, "agent", "lab", "reader", [], 60, ["EF-204"])
        other = access.grant(self.home, "other", "lab", "manager")
        calls = [("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                "clientInfo": {"name": "probe", "version": "1"}}),
                 ("notifications/initialized", {}), ("tools/list", {}),
                 ("tools/call", {"name": "search", "arguments": {"query": "混凝土"}})]
        frames = [dict(jsonrpc="2.0", method=m, params=p, **({} if i == 1 else {"id": i}))
                  for i, (m, p) in enumerate(calls)]
        cmd = clients.command(self.home, key)
        if "PYTHONPATH" in os.environ:  # Source checkout. Installed runs use isolated mode.
            cmd[1] = "-P"
        proc = subprocess.run(cmd, cwd=self.home,
                              env=dict(os.environ, WARPBEAM_TOKEN=other["token"]),
                              input="".join(json.dumps(f)+"\n" for f in frames).encode(),
                              capture_output=True, timeout=10)
        self.assertEqual((proc.returncode, proc.stderr), (0, b""))
        _, listing, result = map(json.loads, proc.stdout.splitlines())
        self.assertCountEqual([tool["name"] for tool in listing["result"]["tools"]],
                              ["describe", "search", "resolve", "read", "list_documents", "audit_report"])
        self.assertEqual(result["result"]["structuredContent"]["results"], [])

    def test_codex_register_update_unregister_and_guards(self):
        key = clients.issue(self.home, "codex", "lab", "reader", [], 600, ["EF-204"])
        cfg = self.root / "codex" / "config.toml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text('# keep comment\nmodel = "o3"\n\n[mcp_servers.other]\ncommand = "other"\nargs = ["--flag"]\n',
                       encoding="utf-8")
        self.assertEqual(clients.inspect_config(self.home, key, "Codex", cfg)["state"], "not_registered")
        created = clients.register(self.home, key, "Codex", cfg)
        self.assertEqual(created["status"], "created")
        self.assertEqual(clients.inspect_config(self.home, key, "Codex", cfg)["state"], "registered")
        text = cfg.read_text(encoding="utf-8")
        self.assertIn("# keep comment", text)
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["model"], "o3")
        self.assertIn("other", parsed["mcp_servers"])
        self.assertIn(created["name"], parsed["mcp_servers"])
        # Idempotent update
        updated = clients.register(self.home, key, "Codex", cfg)
        self.assertEqual(updated["status"], "updated")
        # Unregister works even after revoke and preserves other entries
        access.revoke(self.home, key)
        self.assertEqual(clients.inspect_config(self.home, key, "Codex", cfg)["state"], "outdated")
        self.assertFalse(clients.probe(self.home, key, target="Codex", path=cfg)["ok"])
        removed = clients.unregister(key, "Codex", cfg)
        self.assertEqual(removed["status"], "removed")
        parsed_after = tomllib.loads(cfg.read_text(encoding="utf-8"))
        self.assertNotIn(created["name"], parsed_after.get("mcp_servers", {}))
        self.assertIn("other", parsed_after["mcp_servers"])
        self.assertEqual(clients.unregister(key, "Codex", cfg)["status"], "not_found")
        # Guard against malformed TOML and inline-table mcp_servers
        key2 = clients.issue(self.home, "codex2", "lab", "reader", [], 600, None)
        bad = self.root / "bad.toml"
        bad.write_text("not = [valid\n", encoding="utf-8")
        with self.assertRaises(SourceError) as ctx:
            clients.register(self.home, key2, "Codex", bad)
        self.assertEqual(str(ctx.exception), "invalid_client_config")
        inline = self.root / "inline.toml"
        inline.write_text(f'mcp_servers = {{ {clients.server_name(key2)} = {{ command = "x" }} }}\n', encoding="utf-8")
        with self.assertRaises(SourceError) as ctx:
            clients.register(self.home, key2, "Codex", inline)
        self.assertEqual(str(ctx.exception), "manual_merge_required")

    def test_antigravity_and_dsh_json_register_and_guards(self):
        key = clients.issue(self.home, "agy", "lab", "reader", [], 600, ["EF-204"])
        cfg = self.root / "gemini" / "mcp_config.json"
        cfg.parent.mkdir(parents=True)
        # Empty 0-byte file (matches fresh Antigravity install)
        cfg.write_text("", encoding="utf-8")
        created = clients.register(self.home, key, "Antigravity", cfg)
        self.assertEqual(created["status"], "created")
        self.assertEqual(clients.inspect_config(self.home, key, "Antigravity", cfg)["state"], "registered")
        # Preserve unrelated keys and other servers
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["extra"] = True
        data["mcpServers"]["keep"] = {"command": "echo", "args": ["ok"]}
        cfg.write_text(json.dumps(data), encoding="utf-8")
        updated = clients.register(self.home, key, "Antigravity", cfg)
        self.assertEqual(updated["status"], "updated")
        removed = clients.unregister(key, "Antigravity", cfg)
        self.assertEqual(removed["status"], "removed")
        after = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertTrue(after["extra"])
        self.assertIn("keep", after["mcpServers"])
        self.assertNotIn(created["name"], after["mcpServers"])
        # DSH default has no fixed file path; explicit JSON path works
        self.assertEqual(clients.inspect_config(self.home, key, "DSH")["state"], "manual_only")
        with self.assertRaises(SourceError) as ctx:
            clients.register(self.home, key, "DSH")
        self.assertEqual(str(ctx.exception), "manual_merge_required")
        dsh_cfg = self.root / "dsh.json"
        dsh_res = clients.register(self.home, key, "DSH", dsh_cfg)
        self.assertEqual(dsh_res["status"], "created")
        dsh_data = json.loads(dsh_cfg.read_text(encoding="utf-8"))
        self.assertEqual(dsh_data["servers"][dsh_res["name"]]["transport"], "stdio")
        # Guard against invalid JSON
        bad_json = self.root / "bad.json"
        bad_json.write_text("{broken", encoding="utf-8")
        with self.assertRaises(SourceError) as ctx:
            clients.register(self.home, key, "Antigravity", bad_json)
        self.assertEqual(str(ctx.exception), "invalid_client_config")

    def test_probe_and_error_guidance(self):
        reader = clients.issue(self.home, "r", "lab", "reader", [], 60, ["EF-204"])
        manager = clients.issue(self.home, "m", "lab", "manager", [], 60, None)
        for key, expected_tools in ((reader, 6), (manager, 7)):
            cmd = clients.command(self.home, key)
            if "PYTHONPATH" in os.environ:
                cmd[1] = "-P"
            res = clients.probe(self.home, key, command_override=cmd)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["server_name"], "warpbeam")
            self.assertEqual(res["tool_count"], expected_tools)
        access.revoke(self.home, reader)
        revoked = clients.probe(self.home, reader)
        self.assertFalse(revoked["ok"])
        self.assertEqual(revoked["code"], "unauthorized")
        missing_exe = clients.probe(self.home, manager, command_override=[str(self.root / "no-such-bin")])
        self.assertFalse(missing_exe["ok"])
        self.assertEqual(missing_exe["code"], "executable_not_found")
        self.assertIn("1–1440", panel.format_error(SourceError("invalid_ttl")))
        self.assertIn("ASCII", panel.format_error(SourceError("invalid_identity")))
