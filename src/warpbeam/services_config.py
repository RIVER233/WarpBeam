"""Owner-only parser configuration. Secrets never enter the library database."""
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
DEFAULT_CONFIG: dict[str, Any] = {
    "parser": {
        "provider": "builtin",  # builtin | mineru | mistral_ocr | docling
        "base_url": "",
        "api_key": "",
        "mode": "vlm",          # mineru: vlm|pipeline; docling: accurate|fast; mistral_ocr: model id
        "language": "en",       # mineru: en|ch
        "auto_on_import": False,
    },
}

PARSER_DEFAULTS = {
    "builtin": {"base_url": "", "mode": ""},
    "mineru": {"base_url": "https://mineru.net", "mode": "vlm"},
    "mistral_ocr": {"base_url": "https://api.mistral.ai/v1/ocr", "mode": "mistral-ocr-latest"},
    "docling": {"base_url": "http://127.0.0.1:5001", "mode": "accurate"},
}


def _config_path(home: Path) -> Path:
    return Path(home) / "services.json"


def _mask_key(key: str) -> str:
    return "••••••••" if (key or "").strip() else ""


def _migrate_legacy(saved: dict[str, Any], cfg: dict[str, Any]) -> None:
    """Read only parser settings, retaining compatibility with the old model field."""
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
            "auto_on_import": False,
        })


def load_config(home: Path) -> dict[str, Any]:
    """Load owner service config with safe defaults."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    path = _config_path(home)
    if path.is_symlink():
        raise SourceError("invalid_home")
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
    # Create the private file before writing any bytes. Never follow a symlink
    # or expose a partially written credential to another process.
    from tempfile import NamedTemporaryFile
    if path.is_symlink():
        raise SourceError("invalid_home")
    # Do not discard unrelated legacy settings when updating the parser.
    if path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf8"))
        except ValueError:
            raise SourceError("invalid_service_config") from None
        if not isinstance(saved, dict):
            raise SourceError("invalid_service_config")
        cfg = {**saved, "parser": cfg["parser"]}
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf8", delete=False) as tmp:
        name = Path(tmp.name)
        try:
            json.dump(cfg, tmp, ensure_ascii=False, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(name, path)
        finally:
            tmp.close()
            name.unlink(missing_ok=True)


def public_config(home: Path) -> dict[str, Any]:
    """Expose only the parser settings with a fixed-size credential placeholder."""
    cfg = load_config(home)
    p = dict(cfg["parser"])
    p["auto_on_import"] = False
    p_key = p.pop("api_key", "")
    p["has_api_key"] = bool(p_key)
    p["api_key_masked"] = _mask_key(p_key)

    return {"parser": p}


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
    if prov != "builtin":
        try:
            destination(cur)
        except ValueError:
            raise SourceError("invalid_parser_url") from None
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
    """Quick connectivity probe for configured parser."""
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

    raise SourceError("invalid_arguments")
