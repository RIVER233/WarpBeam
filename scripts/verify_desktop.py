"""Exercise the installed desktop panel and MCP launcher using disposable data."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
import tomllib
from unittest.mock import Mock

from warpbeam import access, benchmark, clients
from warpbeam.panel import Panel
from warpbeam.service import Service


def verify(root, tmp):
    home = tmp / "Agent 资料"
    codex_cfg = tmp / "codex" / "config.toml"
    agy_cfg = tmp / "gemini" / "mcp_config.json"
    benchmark.demo(home)
    panel = Panel(root, home, config_paths={"Codex": codex_cfg, "Antigravity": agy_cfg})
    panel.dialog = Mock()
    panel.dialog.askokcancel.return_value = True
    from warpbeam import services_config
    for provider in ("mineru", "docling", "builtin"):
        panel.parser_fields["provider"].set(provider)
        panel._switch_parser()
        if provider == "mineru":
            panel.parser_fields["api_key"].set("temporary-test-credential")
        panel.save_parser()
        assert not panel.parser_fields["api_key"].get()
        saved = services_config.public_config(home)["parser"]
        assert saved["provider"] == provider and not saved["auto_on_import"]
        assert saved["has_api_key"] == (provider == "mineru")
        assert "temporary" not in str(saved)
    panel.fields["domain"].set("lab")
    panel.docs.insert(0, "EF-204")
    panel.issue()
    root.update()
    key = panel.selected(panel.grants)
    # Register into disposable Codex TOML and probe registered config
    reg = panel.register()
    assert reg and reg["status"] == "created" and codex_cfg.exists()
    probed = panel.probe()
    assert probed["ok"] and probed["source"] == "registered_config" and probed["tool_count"] == 6
    config = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
    entry, = config["mcp_servers"].values()
    requests = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25",
         "capabilities": {}, "clientInfo": {"name": "panel", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "search",
                                                     "arguments": {"query": "EF-204"}}}]
    frames = "".join(json.dumps(dict(msg, jsonrpc="2.0")) + "\n" for msg in requests)
    proc = subprocess.run([entry["command"], *entry["args"]], cwd=home, input=frames.encode(),
                          capture_output=True, check=True, timeout=10)
    init, tools, result = map(json.loads, proc.stdout.splitlines())
    assert not proc.stderr and {tool["name"] for tool in tools["result"]["tools"]} == {
        "describe", "search", "resolve", "read", "list_documents", "audit_report"}
    assert result["result"]["structuredContent"]["results"][0]["doc_id"] == "EF-204"
    # Register, probe, and unregister disposable Antigravity JSON
    panel.fields["target"].set("Antigravity")
    agy_reg = panel.register()
    assert agy_reg and agy_reg["status"] == "created" and agy_cfg.exists()
    agy_probe = panel.probe()
    assert agy_probe["ok"] and agy_probe["source"] == "registered_config"
    assert panel.unregister()["status"] == "removed"
    assert clients.server_name(key) not in json.loads(agy_cfg.read_text(encoding="utf-8"))["mcpServers"]
    # DSH snippet stays valid JSON
    panel.fields["target"].set("DSH")
    json.loads(panel.show())
    # Switch back to Codex and revoke (also cleans up disposable Codex entry)
    panel.fields["target"].set("Codex")
    panel.revoke()
    assert not clients.secret(home, key).exists()
    assert clients.server_name(key) not in tomllib.loads(codex_cfg.read_text(encoding="utf-8")).get("mcp_servers", {})
    # Manager proposal reject & approve flow
    panel.fields["role"].set("manager")
    panel.issue()
    root.update()
    manager = panel.selected(panel.grants)
    token = clients.load(home, manager)
    for approve in (False, True):
        body, status, _ = Service(home).agent_call(token, "update", {
            "doc_id": "EF-204", "expected_revision": 1, "text": "New value"})
        assert status == 202
        panel.refresh()
        panel.queue.selection_set(body["id"])
        root.update()
        assert "New value" in panel.detail.get("1.0", "end")
        panel.decide(approve)
        assert access.inspect(home, body["id"])["state"] == ("approved" if approve else "rejected")
    panel.dialog.showerror.assert_not_called()
    print(sys.platform, init["result"]["serverInfo"], "GUI, register, probe, unregister, revoke, reject, approve, stdio search OK")


if __name__ == "__main__":
    root = tk.Tk()
    root.withdraw()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            verify(root, Path(tmp))
    finally:
        root.destroy()
