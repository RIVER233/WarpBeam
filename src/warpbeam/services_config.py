"""Owner-only pluggable service configuration, provider registry, and document/LLM adapters.

Design inspired by DeepSeek Harness (dsh) model configuration:
- Document Parsing Services (strictly separate from LLM services):
  `builtin` | `mineru` | `mistral_ocr` | `docling`
- LLM Providers Registry (provider-first, multi-protocol, zero hardcoded models):
  Users add built-in third-party or custom providers with protocol (`openai-completions`,
  `google-generative-ai`, `anthropic-messages`), API URL, write-only API key (or env fallback),
  live model discovery (`fetch_models`), and manual model IDs.
- Task Bindings:
  Assign any configured `provider/model` to `proposal` (Discovery & Proposals) or optional
  `ingest` (Concept Extraction, disabled by default).

Secrets live strictly in `<home>/services.json` (owner-readable only, chmod 0600 on POSIX),
never inside `sources.sqlite` and never exposed to scoped Agent/MCP readers.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import uuid
from . import parse_results, parser_adapter

from .contracts import SourceError

PARSER_PROVIDERS = ("builtin", "mineru", "mistral_ocr", "docling")
LLM_PROTOCOLS = ("openai-completions", "google-generative-ai", "anthropic-messages")

# Built-in provider templates supply ONLY endpoint/protocol/env defaults — never hardcoded model lists.
PROVIDER_CATALOG: dict[str, dict[str, str]] = {
    "google": {
        "id": "google",
        "name": "Google Gemini",
        "protocol": "google-generative-ai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "env_var": "GEMINI_API_KEY",
        "model_placeholder": "gemini-4-hydrogen",
    },
    "deepseek": {
        "id": "deepseek",
        "name": "DeepSeek",
        "protocol": "openai-completions",
        "base_url": "https://api.deepseek.com/v1",
        "env_var": "DEEPSEEK_API_KEY",
        "model_placeholder": "deepseek-chat",
    },
    "openai": {
        "id": "openai",
        "name": "OpenAI",
        "protocol": "openai-completions",
        "base_url": "https://api.openai.com/v1",
        "env_var": "OPENAI_API_KEY",
        "model_placeholder": "gpt-4.1",
    },
    "anthropic": {
        "id": "anthropic",
        "name": "Anthropic",
        "protocol": "anthropic-messages",
        "base_url": "https://api.anthropic.com/v1",
        "env_var": "ANTHROPIC_API_KEY",
        "model_placeholder": "claude-sonnet-4-6",
    },
    "openrouter": {
        "id": "openrouter",
        "name": "OpenRouter",
        "protocol": "openai-completions",
        "base_url": "https://openrouter.ai/api/v1",
        "env_var": "OPENROUTER_API_KEY",
        "model_placeholder": "google/gemini-4-hydrogen",
    },
}

DEFAULT_CONFIG: dict[str, Any] = {
    "parser": {
        "provider": "builtin",  # builtin | mineru | mistral_ocr | docling
        "base_url": "",
        "api_key": "",
        "mode": "vlm",          # mineru: vlm|pipeline; docling: accurate|fast; mistral_ocr: model id
        "language": "en",       # mineru: en|ch
        "auto_on_import": False,
    },
    "providers": {},  # provider_id -> {id, name, protocol, base_url, api_key, env_var, models: [str]}
    "bindings": {
        "proposal": {"provider": "", "model": ""},
        "ingest": {"enabled": False, "provider": "", "model": ""},
    },
}

PARSER_DEFAULTS = {
    "builtin": {"base_url": "", "mode": ""},
    "mineru": {"base_url": "https://mineru.net", "mode": "vlm"},
    "mistral_ocr": {"base_url": "https://api.mistral.ai/v1/ocr", "mode": "mistral-ocr-latest"},
    "docling": {"base_url": "http://127.0.0.1:5001", "mode": "accurate"},
}

_PROVIDER_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")


def _config_path(home: Path) -> Path:
    return Path(home) / "services.json"


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 12:
        return "•" * max(8, len(k))
    return k[:5] + "••••••••" + k[-4:]


def _migrate_legacy(saved: dict[str, Any], cfg: dict[str, Any]) -> None:
    """Seamlessly migrate older flat proposal_llm / ingest_llm configs if present."""
    if isinstance(saved.get("parser"), dict):
        p = saved["parser"]
        prov = p.get("provider", "builtin")
        if prov not in PARSER_PROVIDERS:
            prov = "builtin"
        cfg["parser"].update({
            "provider": prov,
            "base_url": str(p.get("base_url") or ""),
            "api_key": str(p.get("api_key") or ""),
            "credential": "windows" if prov == "mineru" and p.get("credential") == "windows" else "",
            "mode": str(p.get("mode") or p.get("model") or PARSER_DEFAULTS[prov]["mode"]),
            "language": str(p.get("language") or "en"),
            "auto_on_import": bool(p.get("auto_on_import")),
        })
    if isinstance(saved.get("providers"), dict):
        for pid, entry in saved["providers"].items():
            if not isinstance(entry, dict) or not _PROVIDER_ID_RE.match(str(pid)):
                continue
            proto = entry.get("protocol", "openai-completions")
            if proto not in LLM_PROTOCOLS:
                proto = "openai-completions"
            models = [str(m).strip() for m in (entry.get("models") or []) if str(m).strip()]
            cfg["providers"][pid] = {
                "id": pid,
                "name": str(entry.get("name") or pid),
                "protocol": proto,
                "base_url": str(entry.get("base_url") or "").strip(),
                "api_key": str(entry.get("api_key") or "").strip(),
                "env_var": str(entry.get("env_var") or "").strip(),
                "models": list(dict.fromkeys(models)),
            }
    if isinstance(saved.get("bindings"), dict):
        for role in ("proposal", "ingest"):
            if isinstance(saved["bindings"].get(role), dict):
                cfg["bindings"][role].update(saved["bindings"][role])
    # Legacy flat proposal_llm / ingest_llm migration
    for legacy_key, role in (("proposal_llm", "proposal"), ("ingest_llm", "ingest")):
        leg = saved.get(legacy_key)
        if isinstance(leg, dict) and leg.get("base_url") and leg.get("model") and not cfg["bindings"][role]["provider"]:
            pid = "migrated-" + role
            cfg["providers"][pid] = {
                "id": pid,
                "name": "Migrated " + role.title(),
                "protocol": "openai-completions",
                "base_url": str(leg.get("base_url", "")).strip(),
                "api_key": str(leg.get("api_key", "")).strip(),
                "env_var": "",
                "models": [str(leg["model"]).strip()],
            }
            cfg["bindings"][role]["provider"] = pid
            cfg["bindings"][role]["model"] = str(leg["model"]).strip()
            if role == "ingest":
                cfg["bindings"][role]["enabled"] = bool(leg.get("enabled"))


def load_config(home: Path) -> dict[str, Any]:
    """Load owner service config with safe defaults."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    path = _config_path(home)
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                _migrate_legacy(saved, cfg)
        except (OSError, ValueError):
            pass
    return cfg


def _write_config(home: Path, cfg: dict[str, Any]) -> None:
    path = _config_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _resolve_provider_key(entry: dict[str, Any]) -> str:
    direct = (entry.get("api_key") or "").strip()
    if direct:
        return direct
    env_name = (entry.get("env_var") or "").strip()
    if env_name and re.fullmatch(r"[A-Z0-9_]{2,64}", env_name):
        return (os.environ.get(env_name) or "").strip()
    return ""


def public_config(home: Path) -> dict[str, Any]:
    """Return UI-safe config with write-only masked API keys and env var detection."""
    cfg = load_config(home)
    p = dict(cfg["parser"])
    p["auto_on_import"] = False
    p_key = p.pop("api_key", "")
    p["has_api_key"] = bool(p_key)
    p["api_key_masked"] = _mask_key(p_key)

    pub_providers: list[dict[str, Any]] = []
    for pid, entry in cfg["providers"].items():
        env_var = (entry.get("env_var") or "").strip()
        env_detected = bool(env_var and os.environ.get(env_var))
        raw_key = (entry.get("api_key") or "").strip()
        pub_providers.append({
            "id": pid,
            "name": entry.get("name") or pid,
            "protocol": entry.get("protocol", "openai-completions"),
            "base_url": entry.get("base_url", ""),
            "env_var": env_var,
            "env_detected": env_detected,
            "has_api_key": bool(raw_key),
            "api_key_masked": _mask_key(raw_key),
            "authenticated": bool(raw_key or env_detected),
            "models": list(entry.get("models") or []),
        })

    return {
        "parser": p,
        "providers": pub_providers,
        "bindings": cfg["bindings"],
        "catalog": list(PROVIDER_CATALOG.values()),
        "config_path": str(_config_path(home).name),
    }


def save_parser_config(home: Path, patch: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise SourceError("invalid_arguments")
    cfg = load_config(home)
    prov = str(patch.get("provider") or cfg["parser"]["provider"]).strip()
    if prov not in PARSER_PROVIDERS:
        raise SourceError("invalid_arguments")
    cur = cfg["parser"]
    old = cur["provider"]
    old_url = (cur["base_url"] or PARSER_DEFAULTS[old]["base_url"]).strip().rstrip("/")
    if old != prov:
        cur.update(PARSER_DEFAULTS[prov], provider=prov, auto_on_import=False)
    if "base_url" in patch:
        cur["base_url"] = str(patch["base_url"] or "").strip()
    new_url = (cur["base_url"] or PARSER_DEFAULTS[prov]["base_url"]).strip().rstrip("/")
    if old != prov or old_url != new_url:
        cur["api_key"] = ""
        cur["credential"] = ""
        cur["auto_on_import"] = False
    if "mode" in patch:
        cur["mode"] = str(patch["mode"] or "").strip()
    if "language" in patch:
        cur["language"] = str(patch["language"] or "en").strip()
    cur["auto_on_import"] = False
    if patch.get("clear_api_key") or prov == "builtin":
        cur["api_key"] = ""
        cur["credential"] = ""
    elif patch.get("credential") == "windows":
        if prov != "mineru" or new_url != PARSER_DEFAULTS["mineru"]["base_url"]:
            raise SourceError("invalid_parser_url")
        cur["credential"], cur["api_key"] = "windows", ""
    elif isinstance(patch.get("api_key"), str) and patch["api_key"].strip():
        cur["credential"] = ""
        cur["api_key"] = patch["api_key"].strip()
    _write_config(home, cfg)
    return public_config(home)


def upsert_provider(home: Path, data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise SourceError("invalid_arguments")
    pid = str(data.get("id") or "").strip().lower()
    if not _PROVIDER_ID_RE.match(pid):
        raise SourceError("invalid_provider_id")
    protocol = str(data.get("protocol") or "openai-completions").strip()
    if protocol not in LLM_PROTOCOLS:
        raise SourceError("invalid_arguments")
    base_url = str(data.get("base_url") or "").strip().rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        raise SourceError("invalid_base_url")
    name = str(data.get("name") or pid).strip()[:64] or pid
    env_var = str(data.get("env_var") or "").strip()
    models_raw = data.get("models")
    models = [str(m).strip() for m in (models_raw if isinstance(models_raw, list) else []) if str(m).strip()]
    models = list(dict.fromkeys(models))

    cfg = load_config(home)
    existing = cfg["providers"].get(pid, {})
    same_endpoint = (existing.get("base_url") == base_url and existing.get("protocol") == protocol)
    api_key = existing.get("api_key", "") if same_endpoint else ""
    if data.get("clear_api_key"):
        api_key = ""
    elif isinstance(data.get("api_key"), str) and data["api_key"].strip():
        api_key = data["api_key"].strip()

    cfg["providers"][pid] = {
        "id": pid,
        "name": name,
        "protocol": protocol,
        "base_url": base_url,
        "api_key": api_key,
        "env_var": env_var,
        "models": models,
    }
    # If no proposal model bound yet and this provider has models, bind conveniently
    if models and not cfg["bindings"]["proposal"]["provider"]:
        cfg["bindings"]["proposal"] = {"provider": pid, "model": models[0]}
    _write_config(home, cfg)
    return public_config(home)


def delete_provider(home: Path, pid: str) -> dict[str, Any]:
    cfg = load_config(home)
    cfg["providers"].pop(str(pid or "").strip().lower(), None)
    for role in ("proposal", "ingest"):
        if cfg["bindings"][role].get("provider") == pid:
            cfg["bindings"][role]["provider"] = ""
            cfg["bindings"][role]["model"] = ""
            if role == "ingest":
                cfg["bindings"][role]["enabled"] = False
    _write_config(home, cfg)
    return public_config(home)


def save_bindings(home: Path, patch: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise SourceError("invalid_arguments")
    cfg = load_config(home)
    for role in ("proposal", "ingest"):
        inc = patch.get(role)
        if not isinstance(inc, dict):
            continue
        prov = str(inc.get("provider") or "").strip()
        model = str(inc.get("model") or "").strip()
        if prov and prov not in cfg["providers"]:
            raise SourceError("missing_provider")
        cfg["bindings"][role]["provider"] = prov
        cfg["bindings"][role]["model"] = model
        if role == "ingest" and "enabled" in inc:
            cfg["bindings"][role]["enabled"] = bool(inc["enabled"])
    _write_config(home, cfg)
    return public_config(home)


def save_config(home: Path, patch: dict[str, Any]) -> dict[str, Any]:
    """Unified patch helper supporting parser, providers, and bindings."""
    if not isinstance(patch, dict):
        raise SourceError("invalid_arguments")
    if isinstance(patch.get("parser"), dict):
        save_parser_config(home, patch["parser"])
    if isinstance(patch.get("provider"), dict):
        upsert_provider(home, patch["provider"])
    if isinstance(patch.get("bindings"), dict):
        save_bindings(home, patch["bindings"])
    return public_config(home)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class _SignedUpload(urllib.request.HTTPSHandler):
    def https_request(self, req):
        req = super().https_request(req)
        if req.get_method() == "PUT":
            # urllib injects a form MIME type that invalidates MinerU's OSS signature.
            req.remove_header("Content-type")
        return req


def _parser_open(req, timeout):
    try:
        return urllib.request.build_opener(_NoRedirect(), _SignedUpload()).open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raise SourceError({401: "parser_auth", 403: "parser_auth", 429: "parser_quota",
                           408: "parser_timeout", 504: "parser_timeout"}.get(exc.code, "service_request_failed")) from None
    except OSError as exc:
        if isinstance(getattr(exc, "reason", exc), TimeoutError):
            raise SourceError("parser_timeout") from None
        raise SourceError("service_request_failed") from None


def _parser_json(url, *, method="GET", headers=None, body=None, timeout=90):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    with _parser_open(req, timeout) as resp:
        raw = resp.read(parse_results.EXPANDED+1)
    if len(raw) > parse_results.EXPANDED:
        raise SourceError("result_too_large")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise SourceError("invalid_result")
    return data


def _mineru_data(reply):
    if reply.get("code") not in (0, "0", None):
        msg = str(reply.get("msg", "")).lower()
        if re.search("quota|limit|余额|限额|额度|频率", msg):
            raise SourceError("parser_quota")
        if re.search("token|auth|密钥|鉴权", msg):
            raise SourceError("parser_auth")
        raise SourceError("parser_task_failed")
    return reply.get("data") or {}


def _http_json(url: str, *, method: str = "GET", headers: dict[str, str] | None = None,
               body: bytes | None = None, timeout: int = 90) -> dict[str, Any]:
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:240]
        except Exception:
            pass
        raise SourceError(f"service_http_{exc.code}: {detail}" if detail else f"service_http_{exc.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        raise SourceError("service_request_failed") from None


def fetch_provider_models(home: Path, probe: dict[str, Any]) -> dict[str, Any]:
    """Live model discovery following dsh protocol rules (OpenAI / Gemini / Anthropic)."""
    if not isinstance(probe, dict):
        raise SourceError("invalid_arguments")
    cfg = load_config(home)
    pid = str(probe.get("id") or "").strip().lower()
    saved = cfg["providers"].get(pid, {})
    protocol = str(probe.get("protocol") or saved.get("protocol") or "openai-completions").strip()
    base_url = str(probe.get("base_url") or saved.get("base_url") or "").strip().rstrip("/")
    if saved.get("base_url") != base_url or saved.get("protocol") != protocol:
        saved = {}
    api_key = str(probe.get("api_key") or "").strip() or _resolve_provider_key({
        "api_key": saved.get("api_key", ""),
        "env_var": probe.get("env_var", saved.get("env_var", "")),
    })
    if protocol not in LLM_PROTOCOLS or not base_url.startswith(("http://", "https://")):
        raise SourceError("invalid_base_url")
    if not api_key:
        raise SourceError("api_key_required")

    if protocol == "google-generative-ai":
        url = f"{base_url}/models"
        data = _http_json(url, method="GET", headers={"x-goog-api-key": api_key}, timeout=20)
        raw_list = data.get("models") if isinstance(data, dict) else []
        models = []
        for item in raw_list or []:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            name = str(item.get("name") or "")
            if name.startswith("models/"):
                name = name[len("models/"):]
            if name:
                models.append(name)
        return {"models": sorted(set(models)), "protocol": protocol}

    if protocol == "anthropic-messages":
        url = f"{base_url}/models"
        data = _http_json(
            url,
            method="GET",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            timeout=20,
        )
        raw_list = data.get("data") if isinstance(data, dict) else []
        models = [str(x.get("id")).strip() for x in (raw_list or []) if isinstance(x, dict) and x.get("id")]
        return {"models": sorted(set(models)), "protocol": protocol}

    # OpenAI Chat Completions compatible
    url = f"{base_url}/models"
    data = _http_json(url, method="GET", headers={"Authorization": f"Bearer {api_key}"}, timeout=20)
    raw_list = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    models = [str(x.get("id")).strip() for x in (raw_list or []) if isinstance(x, dict) and x.get("id")]
    return {"models": sorted(set(models)), "protocol": protocol}


def resolve_role_target(home: Path, role: str) -> tuple[dict[str, Any], str]:
    """Resolve (provider_entry, model_id) for 'proposal' or 'ingest'."""
    cfg = load_config(home)
    b = cfg["bindings"].get(role) or {}
    if role == "ingest" and not b.get("enabled"):
        raise SourceError("ingest_llm_disabled")
    pid = (b.get("provider") or "").strip()
    model = (b.get("model") or "").strip()
    if not pid or not model or pid not in cfg["providers"]:
        raise SourceError("llm_not_configured")
    entry = dict(cfg["providers"][pid])
    entry["resolved_key"] = _resolve_provider_key(entry)
    if not entry["resolved_key"]:
        raise SourceError("api_key_required")
    return entry, model


def call_provider_chat(provider: dict[str, Any], model: str, system_prompt: str, user_prompt: str, *, timeout: int = 45) -> str:
    """Invoke a configured provider via its declared protocol (OpenAI / Gemini / Anthropic)."""
    protocol = provider.get("protocol", "openai-completions")
    base_url = (provider.get("base_url") or "").strip().rstrip("/")
    api_key = (provider.get("resolved_key") or _resolve_provider_key(provider)).strip()
    if not (base_url.startswith(("http://", "https://")) and api_key and model):
        raise SourceError("llm_not_configured")

    if protocol == "google-generative-ai":
        url = f"{base_url}/models/{urllib.parse.quote(model, safe='')}:generateContent"
        req_body = json.dumps({
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.15},
        }).encode("utf-8")
        data = _http_json(
            url,
            method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            body=req_body,
            timeout=timeout,
        )
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        except (KeyError, IndexError, TypeError):
            raise SourceError("ai_invalid_response") from None

    if protocol == "anthropic-messages":
        url = base_url if base_url.endswith("/messages") else f"{base_url}/messages"
        req_body = json.dumps({
            "model": model,
            "max_tokens": 2048,
            "temperature": 0.15,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }).encode("utf-8")
        data = _http_json(
            url,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            body=req_body,
            timeout=timeout,
        )
        try:
            blocks = data["content"]
            return "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        except (KeyError, IndexError, TypeError):
            raise SourceError("ai_invalid_response") from None

    # OpenAI Chat Completions compatible
    url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    req_body = json.dumps({
        "model": model,
        "temperature": 0.15,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }).encode("utf-8")
    data = _http_json(
        url,
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        body=req_body,
        timeout=timeout,
    )
    try:
        return str(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError):
        raise SourceError("ai_invalid_response") from None


def _build_multipart(field_name: str, filename: str, content: bytes, content_type: str,
                     fields: list[tuple[str, str]]) -> tuple[bytes, str]:
    boundary = "----WarpBeamBoundary" + uuid.uuid4().hex
    parts: list[bytes] = []
    for k, v in fields:
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"{field_name}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        + content
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _split_page_markers(md: str) -> list[tuple[int, str]]:
    parts = re.split(r"(?im)^[ \t]*<!--\s*page\s*:\s*(\d+)\s*-->[ \t]*$", md)
    if len(parts) >= 3:
        out: list[tuple[int, str]] = []
        prefix = parts[0].strip()
        if prefix:
            out.append((1, prefix))
        for i in range(1, len(parts), 2):
            pg = int(parts[i])
            body = parts[i + 1].strip() if i + 1 < len(parts) else ""
            if body:
                out.append((pg, body))
        if out:
            return out
    return [(1, md.strip())]


def _guess_image_mime(name: str) -> str:
    low = name.lower()
    if low.endswith(".png"):
        return "image/png"
    if low.endswith(".webp"):
        return "image/webp"
    return "image/jpeg"


def _parse_mistral_ocr(filename: str, payload: bytes, cfg: dict[str, Any]) -> dict[str, Any]:
    api_key = (cfg.get("api_key") or "").strip()
    if not api_key:
        raise SourceError("parser_key_required")
    url = (cfg.get("base_url") or PARSER_DEFAULTS["mistral_ocr"]["base_url"]).strip()
    model = (cfg.get("mode") or PARSER_DEFAULTS["mistral_ocr"]["mode"]).strip()
    b64 = base64.b64encode(payload).decode("ascii")
    req_body = json.dumps({
        "model": model,
        "document": {
            "type": "document_url",
            "document_url": f"data:application/pdf;base64,{b64}",
        },
        "include_image_base64": True,
    }).encode("utf-8")
    data = _parser_json(
        url,
        method="POST",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        body=req_body,
        timeout=120,
    )
    pages_out: list[tuple[int, str]] = []
    blocks: list[dict[str, Any]] = []
    media: dict[str, tuple[str, bytes]] = {}
    for i, pg in enumerate(data.get("pages") or [], 1):
        md = (pg.get("markdown") or "").strip()
        idx = int(pg.get("index", i - 1)) + 1 if "index" in pg else i
        page_imgs: dict[str, str] = {}
        for im in pg.get("images") or []:
            if not isinstance(im, dict):
                continue
            im_id = str(im.get("id") or "")
            raw_b64 = str(im.get("image_base64") or "")
            if im_id and raw_b64:
                if "," in raw_b64:
                    head, raw_b64 = raw_b64.split(",", 1)
                    mime = head.split(";")[0].replace("data:", "") or "image/jpeg"
                else:
                    mime = _guess_image_mime(im_id)
                try:
                    mkey = f"p{idx}_{Path(im_id).name}"
                    media[mkey] = (mime, base64.b64decode(raw_b64))
                    page_imgs[im_id] = mkey
                except Exception:
                    pass
        if md:
            pages_out.append((idx, md))
            for para in re.split(r"\n[ \t]*\n", md):
                para = para.strip()
                if not para:
                    continue
                img_match = re.search(r"!\[([^\]]*)\]\(([^)]+)\)", para)
                if img_match and img_match.group(2) in page_imgs:
                    cap = img_match.group(1).strip() or f"Figure (p.{idx})"
                    blocks.append({"page": idx, "type": "figure", "text": cap, "image_key": page_imgs[img_match.group(2)]})
                else:
                    blocks.append({"page": idx, "type": "text", "text": para})
    if not pages_out:
        raise SourceError("parser_empty_output")
    return {"pages": pages_out, "blocks": blocks, "media": media}


def _parse_docling(filename: str, payload: bytes, cfg: dict[str, Any]) -> dict[str, Any]:
    base = (cfg.get("base_url") or PARSER_DEFAULTS["docling"]["base_url"]).strip().rstrip("/")
    url = base if base.endswith("/v1/convert/file") else base + "/v1/convert/file"
    table_mode = (cfg.get("mode") or "accurate").strip()
    if table_mode not in ("fast", "accurate"):
        table_mode = "accurate"
    body, ctype = _build_multipart(
        "files",
        filename,
        payload,
        "application/pdf",
        [("to_formats", "md"), ("do_table_structure", "true"), ("table_mode", table_mode)],
    )
    headers = {"Content-Type": ctype, "Accept": "application/json"}
    api_key = (cfg.get("api_key") or "").strip()
    if api_key:
        headers["X-Api-Key"] = api_key
        headers["Authorization"] = f"Bearer {api_key}"
    data = _parser_json(url, method="POST", headers=headers, body=body, timeout=180)
    md = ""
    doc_obj = data.get("document") if isinstance(data, dict) else None
    if isinstance(doc_obj, dict):
        md = doc_obj.get("md_content") or doc_obj.get("markdown") or ""
    elif isinstance(data.get("md_content"), str):
        md = data["md_content"]
    md = md.strip()
    if not md:
        raise SourceError("parser_empty_output")
    if parser_adapter.pdf_page_count(payload) > 1 and not re.match(r"(?i)^<!--\s*page\s*:\s*\d+\s*-->", md):
        raise SourceError("missing_page_markers")
    return {"pages": _split_page_markers(md), "blocks": [], "media": {}}


def _mineru_key(cfg):
    if cfg.get("credential") != "windows":
        return (cfg.get("api_key") or "").strip()
    if cfg.get("provider") != "mineru" or destination(cfg) != "https://mineru.net":
        raise SourceError("invalid_parser_url")
    try:
        import win32cred
        entry = win32cred.CredRead("WarpBeam/MinerU", win32cred.CRED_TYPE_GENERIC, 0)
        value = entry["CredentialBlob"]
        return (value.decode("utf-16le") if isinstance(value, bytes) else value).strip()
    except Exception:
        raise SourceError("parser_key_required") from None


def _parse_mineru(filename: str, payload: bytes, cfg: dict[str, Any]) -> dict[str, Any]:
    api_key = _mineru_key(cfg)
    if not api_key:
        raise SourceError("parser_key_required")
    base = (cfg.get("base_url") or PARSER_DEFAULTS["mineru"]["base_url"]).strip().rstrip("/")
    model_ver = (cfg.get("mode") or "vlm").strip()
    if model_ver not in ("vlm", "pipeline"):
        model_ver = "vlm"
    lang = (cfg.get("language") or "en").strip() or "en"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    record = cfg.get("_checkpoint", lambda *args: None)
    batch_id = cfg.get("_resume_batch")
    if not batch_id:
        step1 = _parser_json(
            f"{base}/api/v4/file-urls/batch",
            method="POST",
            headers=headers,
            body=json.dumps({
                "enable_formula": True,
                "enable_table": True,
                "language": lang,
                "model_version": model_ver,
                "files": [{"name": filename, "is_ocr": True, "data_id": uuid.uuid4().hex[:12]}],
            }).encode("utf-8"),
            timeout=30,
        )
        d1 = _mineru_data(step1)
        batch_id = d1.get("batch_id")
        urls = d1.get("file_urls") or [f.get("upload_url") for f in (d1.get("files") or []) if isinstance(f, dict)]
        if not batch_id or not urls or not urls[0]:
            raise SourceError("parser_upload_init_failed")

        if urllib.parse.urlsplit(urls[0]).scheme != "https":
            raise SourceError("parser_upload_failed")
        record("uploading", batch_id)
        put_req = urllib.request.Request(urls[0], data=payload, method="PUT")
        try:
            with _parser_open(put_req, 120) as resp:
                if resp.status not in (200, 201, 204):
                    raise SourceError("parser_upload_failed")
        except SourceError as error:
            if str(error) == "parser_auth":
                record("rejected")
                raise SourceError("parser_upload_rejected") from None
            raise
        record("uploaded")

    zip_url = ""
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        record("polling")
        res = _parser_json(f"{base}/api/v4/extract-results/batch/{batch_id}", headers=headers, timeout=30)
        d3 = _mineru_data(res)
        items = d3.get("extract_result") or []
        if items:
            first = items[0]
            state = first.get("state") or d3.get("state")
            if state == "done" and first.get("full_zip_url"):
                zip_url = first["full_zip_url"]
                break
            if state in ("failed", "error"):
                raise SourceError("parser_task_failed")
        time.sleep(2.5)
    if not zip_url:
        raise SourceError("parser_timeout")

    if urllib.parse.urlsplit(zip_url).scheme != "https":
        raise SourceError("parser_zip_failed")
    with _parser_open(urllib.request.Request(zip_url), 120) as resp:
        data = resp.read(parse_results.LIMIT+1)
    record("downloaded", None, data)
    return parse_results.load(data, hashlib.sha256(payload).hexdigest(),
                              parser_adapter.pdf_page_count(payload), online=True, source=payload)


def destination(cfg):
    provider = cfg["provider"]
    base = (cfg.get("base_url") or PARSER_DEFAULTS[provider]["base_url"]).strip().rstrip("/")
    url = urllib.parse.urlsplit(base)
    if not url.hostname or url.username or url.password or url.query or url.fragment or not (
            url.scheme == "https" or (url.scheme == "http" and url.hostname in ("localhost","127.0.0.1","::1"))):
        raise SourceError("invalid_parser_url")
    return base


def parse_pdf_external(filename, payload, cfg):
    try:
        destination(cfg)
        return _parse_external(filename, payload, cfg)
    except SourceError:
        raise
    except TimeoutError:
        raise SourceError("parser_timeout") from None
    except (ValueError, KeyError, TypeError, AttributeError, OSError, IndexError):
        raise SourceError("invalid_result") from None


def _parse_external(filename, payload, cfg):
    provider = cfg["provider"]
    if provider == "mistral_ocr":
        return _parse_mistral_ocr(filename, payload, cfg)
    if provider == "docling":
        return _parse_docling(filename, payload, cfg)
    if provider == "mineru":
        return _parse_mineru(filename, payload, cfg)
    raise SourceError("parser_not_configured")


def test_service(home: Path, target: str) -> dict[str, Any]:
    """Quick connectivity probe for configured parser or bound LLM role."""
    cfg = load_config(home)
    if target == "parser":
        p = cfg["parser"]
        prov = p.get("provider", "builtin")
        if prov == "builtin":
            return {"ok": True, "provider": "builtin", "detail": "内置零依赖引擎就绪（离线可用）"}
        if prov == "docling":
            base = (p.get("base_url") or PARSER_DEFAULTS["docling"]["base_url"]).strip().rstrip("/")
            req = urllib.request.Request(base + "/health", method="GET")
            try:
                with urllib.request.urlopen(req, timeout=8) as r:
                    return {"ok": r.status == 200, "provider": "docling", "detail": f"Docling Serve 响应 HTTP {r.status}"}
            except Exception:
                raise SourceError("service_request_failed") from None
        if not (_mineru_key(p) if prov == "mineru" else p.get("api_key")):
            raise SourceError("parser_key_required")
        return {"ok": False, "status": "configured_only", "provider": prov,
                "detail": "已填写密钥，未联网验证认证或解析能力。"}

    if target in ("proposal", "ingest"):
        prov, model = resolve_role_target(home, target)
        reply = call_provider_chat(prov, model, "Reply with OK only.", "Ping", timeout=20)
        return {"ok": True, "model": model, "provider": prov["id"], "detail": f"{prov['name']} / {model} 连通正常：{reply.strip()[:40]}"}

    raise SourceError("invalid_arguments")
