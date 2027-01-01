"""Owner-managed local MCP launches. Client configuration never contains a bearer."""
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import tomllib

from . import access
from .contracts import SourceError
from .store import SourceStore

TARGETS = ("Codex", "Antigravity", "DSH")
_JSON_CONTAINER = {"Antigravity": "mcpServers", "DSH": "servers"}


def server_name(key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise SourceError("invalid_profile")
    return "warpbeam_" + key[:12]


def secret(home, key):
    server_name(key)
    return home / "profiles" / key


def continuous_marker(home, key):
    """Local launch preference. Never consulted by authorization or paired sessions."""
    return secret(home, key).with_suffix(".continuous")


def default_config_path(target):
    if target == "Codex":
        base = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
        return base / "config.toml"
    if target == "Antigravity":
        return Path.home() / ".gemini" / "config" / "mcp_config.json"
    if target == "DSH":
        return None
    raise SourceError("invalid_target")


def issue(home, agent, domain, role, direct, ttl, documents, *, suggest=False, memory=None, memory_write=False):
    directory = home / "profiles"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink():
        raise SourceError("invalid_profile")
    grant = access.grant(home, agent, domain, role, direct, ttl, documents, suggest=suggest,
                         memory=memory, memory_write=memory_write)
    return save_profile(home,grant)


def save_profile(home,grant):
    key = grant["id"]
    try:
        fd = os.open(secret(home, key), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(grant["token"])
    except OSError:
        access.revoke(home, key)
        raise
    return key


def load(home, key):
    return load_grant(home, key)[0]


def load_grant(home, key):
    path = secret(home, key)
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise SourceError("invalid_profile")
    token = path.read_bytes()
    if not token.isascii():
        raise SourceError("invalid_profile")
    token = token.decode()
    with SourceStore(home, readonly=True).connect() as db:
        grant = access.authorize(db, token)
        if grant["id"] != key:
            raise SourceError("invalid_profile")
    return token, grant


def command(home, key, *, paired=False, options=None):
    server_name(key)
    cmd = [sys.executable, "-I", "-m", "warpbeam.cli", "--home", str(Path(home).resolve()), "mcp"]
    if paired:
        return [*cmd, "--pair", key]
    if options is None:
        from .launch import LaunchOptions
        _, grant = load_grant(home, key)
        with SourceStore(home, readonly=True).connect() as db:
            options = LaunchOptions.read(db, grant, continuous=continuous_marker(home, key).is_file())
    return [*cmd, "--profile", key, *options.flags()]


def _entry(home, key, target):
    exe, *args = command(home, key)
    entry = {"command": exe, "args": args}
    if target == "DSH":
        entry["transport"] = "stdio"
    elif target not in ("Codex", "Antigravity"):
        raise SourceError("invalid_target")
    return entry


def _toml_block(name, entry):
    return (f"[mcp_servers.{name}]\ncommand = "
            + json.dumps(entry["command"], ensure_ascii=False)
            + "\nargs = " + json.dumps(entry["args"], ensure_ascii=False))


def render(home, key, target):
    load(home, key)
    name = server_name(key)
    entry = _entry(home, key, target)
    if target == "Codex":
        return _toml_block(name, entry)
    return json.dumps({_JSON_CONTAINER[target]: {name: entry}},
                      indent=2, ensure_ascii=False)


def _resolve_path(target, path):
    if target not in TARGETS:
        raise SourceError("invalid_target")
    cfg = Path(path) if path is not None else default_config_path(target)
    if cfg is None:
        raise SourceError("manual_merge_required")
    return cfg


def _check_config_path(cfg):
    if cfg.is_symlink() or (cfg.exists() and cfg.is_dir()):
        raise SourceError("invalid_client_config")
    if cfg.parent.exists() and cfg.parent.is_symlink():
        raise SourceError("invalid_client_config")


def _atomic_write(cfg, text):
    _check_config_path(cfg)
    cfg.parent.mkdir(parents=True, exist_ok=True)
    if cfg.parent.is_symlink():
        raise SourceError("invalid_client_config")
    mode = cfg.stat().st_mode & 0o777 if cfg.exists() else 0o600
    fd, tmp_name = tempfile.mkstemp(prefix=".warpbeam-", suffix=".tmp", dir=cfg.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix":
            os.chmod(tmp, mode)
        os.replace(tmp, cfg)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _read_json_config(cfg, container_key):
    if not cfg.exists():
        return {}
    _check_config_path(cfg)
    try:
        raw = cfg.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise SourceError("invalid_client_config") from None
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        raise SourceError("invalid_client_config") from None
    if not isinstance(data, dict):
        raise SourceError("invalid_client_config")
    container = data.get(container_key)
    if container is not None and not isinstance(container, dict):
        raise SourceError("invalid_client_config")
    return data


def _toml_header_parts(line):
    match = re.match(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$", line)
    if not match:
        return None
    parts = [part.strip() for part in match.group(1).split(".")]
    cleaned = []
    for part in parts:
        if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"'):
            cleaned.append(part[1:-1])
        else:
            cleaned.append(part)
    return cleaned


def _toml_strip_server(text, name):
    out = []
    skipping = False
    for line in text.splitlines(keepends=True):
        if re.match(r"^\s*\[", line):
            parts = _toml_header_parts(line)
            if parts is not None and len(parts) >= 2 and parts[0] == "mcp_servers" and parts[1] == name:
                skipping = True
                continue
            skipping = False
        if not skipping:
            out.append(line)
    return "".join(out)


def _read_toml_config(cfg):
    if not cfg.exists():
        return "", {}
    _check_config_path(cfg)
    try:
        raw = cfg.read_text(encoding="utf-8")
        parsed = tomllib.loads(raw)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise SourceError("invalid_client_config") from None
    servers = parsed.get("mcp_servers")
    if servers is not None and not isinstance(servers, dict):
        raise SourceError("invalid_client_config")
    return raw, parsed


def register(home, key, target, path=None, *, graph=False, binding=None, paired=False):
    name = server_name(binding or key)
    if paired:
        from . import pairing
        if target != "Codex" or graph or binding != key:
            raise SourceError("invalid_target")
        with SourceStore(home, readonly=True).connect() as db:
            item = next((p for p in pairing._pairs(db) if p["id"] == key), None)
        if not item or item["state"] != "active":
            raise SourceError("profile_inactive")
        entry = item["stdio"]
    else:
        load(home, key)
        entry = _entry(home, key, target)
    if graph and "--graph" not in entry["args"]:
        raise SourceError("invalid_grant")
    cfg = _resolve_path(target, path)
    if target == "Codex":
        raw, before = _read_toml_config(cfg)
        existed = isinstance(before.get("mcp_servers"), dict) and name in before["mcp_servers"]
        if binding and existed:
            prior = before["mcp_servers"][name]
            if not isinstance(prior, dict):
                raise SourceError("invalid_client_config")
            if all(prior.get(k)==v for k,v in entry.items()):
                return dict(status="unchanged",target=target,name=name,path=str(cfg))
            if set(prior)-set(entry):
                raise SourceError("manual_merge_required")
        stripped = _toml_strip_server(raw, name).rstrip()
        block = _toml_block(name, entry)
        updated = (stripped + "\n\n" + block + "\n") if stripped else (block + "\n")
        try:
            after = tomllib.loads(updated)
        except tomllib.TOMLDecodeError:
            raise SourceError("manual_merge_required") from None
        expected = copy.deepcopy(before)
        expected.setdefault("mcp_servers", {})[name] = entry
        if after != expected:
            raise SourceError("manual_merge_required")
        _atomic_write(cfg, updated)
    else:
        container_key = _JSON_CONTAINER[target]
        data = _read_json_config(cfg, container_key)
        servers = data.setdefault(container_key, {})
        existed = name in servers
        servers[name] = entry
        _atomic_write(cfg, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return {"status": "updated" if existed else "created", "target": target,
            "name": name, "path": str(cfg)}


def unregister(key, target, path=None):
    name = server_name(key)
    cfg = _resolve_path(target, path)
    if not cfg.exists():
        return {"status": "not_found", "target": target, "name": name, "path": str(cfg)}
    if target == "Codex":
        raw, before = _read_toml_config(cfg)
        servers = before.get("mcp_servers")
        if not isinstance(servers, dict) or name not in servers:
            return {"status": "not_found", "target": target, "name": name, "path": str(cfg)}
        stripped = _toml_strip_server(raw, name).rstrip()
        updated = (stripped + "\n") if stripped else ""
        try:
            after = tomllib.loads(updated)
        except tomllib.TOMLDecodeError:
            raise SourceError("manual_merge_required") from None
        expected = copy.deepcopy(before)
        expected["mcp_servers"].pop(name, None)
        if not expected["mcp_servers"] and "mcp_servers" not in after:
            expected.pop("mcp_servers", None)
        if after != expected:
            raise SourceError("manual_merge_required")
        _atomic_write(cfg, updated)
    else:
        container_key = _JSON_CONTAINER[target]
        data = _read_json_config(cfg, container_key)
        servers = data.get(container_key)
        if not isinstance(servers, dict) or name not in servers:
            return {"status": "not_found", "target": target, "name": name, "path": str(cfg)}
        del servers[name]
        _atomic_write(cfg, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return {"status": "removed", "target": target, "name": name, "path": str(cfg)}


def inspect_config(home, key, target, path=None):
    name = server_name(key)
    if target not in TARGETS:
        raise SourceError("invalid_target")
    cfg = Path(path) if path is not None else default_config_path(target)
    if cfg is None:
        return {"state": "manual_only", "target": target, "name": name, "path": None, "command": None}
    if not cfg.exists():
        return {"state": "not_registered", "target": target, "name": name, "path": str(cfg), "command": None}
    try:
        if target == "Codex":
            _, parsed = _read_toml_config(cfg)
            entry = (parsed.get("mcp_servers") or {}).get(name)
        else:
            parsed = _read_json_config(cfg, _JSON_CONTAINER[target])
            entry = (parsed.get(_JSON_CONTAINER[target]) or {}).get(name)
    except SourceError:
        return {"state": "invalid_config", "target": target, "name": name, "path": str(cfg), "command": None}
    if not isinstance(entry, dict) or not isinstance(entry.get("command"), str):
        return {"state": "not_registered", "target": target, "name": name, "path": str(cfg), "command": None}
    args = entry.get("args", [])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return {"state": "invalid_config", "target": target, "name": name, "path": str(cfg), "command": None}
    configured = [entry["command"], *args]
    # The owner also inspects entries immediately after revocation to remove them.
    try:
        expected = command(home, key)
    except SourceError as exc:
        if str(exc) not in ("unauthorized", "invalid_profile"):
            raise
        expected = None
    state = "registered" if configured == expected else "outdated"
    return {"state": state, "target": target, "name": name, "path": str(cfg), "command": configured}


def probe(home, key, target=None, path=None, timeout=8.0, command_override=None):
    name = server_name(key)
    try:
        load(home, key)
    except SourceError as exc:
        return {"ok": False, "code": str(exc), "source": "profile", "name": name}
    source = "profile_command"
    if command_override is not None:
        cmd = list(command_override)
        source = "override"
    elif target is not None:
        status = inspect_config(home, key, target, path)
        if status["state"] in ("registered", "outdated") and status["command"]:
            cmd = status["command"]
            source = "registered_config"
        else:
            cmd = command(home, key)
    else:
        cmd = command(home, key)
    requests = (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                    "clientInfo": {"name": "warpbeam-probe", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    payload = "".join(json.dumps(r) + "\n" for r in requests).encode("utf-8")
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, cwd=Path(home).resolve(), input=payload,
                              capture_output=True, timeout=timeout)
    except FileNotFoundError:
        return {"ok": False, "code": "executable_not_found", "source": source, "name": name,
                "command": cmd[0]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "code": "timeout", "source": source, "name": name}
    except OSError as exc:
        return {"ok": False, "code": "spawn_failed", "source": source, "name": name,
                "detail": str(exc)}
    elapsed_ms = round((time.monotonic() - started) * 1000)
    stderr_text = proc.stderr.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        code = "package_not_installed" if "No module named" in stderr_text else "process_failed"
        return {"ok": False, "code": code, "source": source, "name": name,
                "returncode": proc.returncode, "stderr": stderr_text[:300],
                "elapsed_ms": elapsed_ms}
    if stderr_text:
        return {"ok": False, "code": "stderr_not_empty", "source": source, "name": name,
                "stderr": stderr_text[:300], "elapsed_ms": elapsed_ms}
    lines = proc.stdout.splitlines()
    if len(lines) != 2:
        return {"ok": False, "code": "handshake_failed", "source": source, "name": name,
                "elapsed_ms": elapsed_ms}
    try:
        init, listing = json.loads(lines[0]), json.loads(lines[1])
    except ValueError:
        return {"ok": False, "code": "handshake_failed", "source": source, "name": name,
                "elapsed_ms": elapsed_ms}
    if "error" in init or "error" in listing:
        err = init.get("error") or listing.get("error")
        return {"ok": False, "code": "mcp_error", "source": source, "name": name,
                "detail": err.get("message", "") if isinstance(err, dict) else str(err),
                "elapsed_ms": elapsed_ms}
    info = (init.get("result") or {}).get("serverInfo") or {}
    tool_list = (listing.get("result") or {}).get("tools") or []
    return {
        "ok": True,
        "source": source,
        "name": name,
        "server_name": info.get("name"),
        "server_version": info.get("version"),
        "protocol_version": (init.get("result") or {}).get("protocolVersion"),
        "tool_count": len(tool_list),
        "tools": [t["name"] for t in tool_list if isinstance(t, dict) and "name" in t],
        "elapsed_ms": elapsed_ms,
    }
