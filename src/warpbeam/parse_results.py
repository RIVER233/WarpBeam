"""Bounded, in-memory imports. Never extract an archive to the filesystem."""
import base64
import hashlib
import io
import json
import math
import stat
import zipfile
import zlib
from pathlib import PurePosixPath

from .contracts import SourceError, unique_keys

LIMIT = 12 * 1024 * 1024
EXPANDED = 48 * 1024 * 1024


def path(value):
    if (not isinstance(value, str) or any(ch in value for ch in ("\\", ":", "\x00"))
            or any(part in ("", ".", "..") for part in value.split("/"))):
        raise SourceError("invalid_asset_path")
    return value


def image(raw):
    if len(raw) > 6*1024*1024:
        raise SourceError("result_too_large")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", raw
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", raw
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp", raw
    raise SourceError("invalid_asset")


def _loads(data):
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_keys)


def paper(data, sha):
    if data.get("schema") != "paper_schema/1":
        raise SourceError("unsupported_schema")
    if data.get("source_sha256") != sha:
        raise SourceError("source_mismatch")
    media = {path(k): image(base64.b64decode(v, validate=True)) for k,v in data.get("assets", {}).items()}
    return dict(blocks=data["blocks"], media=media, version="paper_schema/1")


def _same_pages(source, returned):
    # MinerU may reserialize the PDF. Never replace the uploaded bytes.
    try:
        from pypdf import PdfReader
        left, right = (PdfReader(io.BytesIO(data)) for data in (source, returned))
        if not left.pages or len(left.pages) != len(right.pages):
            return False
        for a, b in zip(left.pages, right.pages):
            if (a.mediabox != b.mediabox or a.cropbox != b.cropbox or a.rotation != b.rotation
                    or a.get_contents().get_data() != b.get_contents().get_data()):
                return False
            text = a.extract_text()
            if not text.strip() or text != b.extract_text():
                return False
        return True
    except Exception:
        return False


def _archive(z, sha, online, source):
    names = set()
    if len(z.infolist()) > 2048 or sum(i.file_size for i in z.infolist()) > EXPANDED:
        raise SourceError("result_too_large")
    for entry in z.infolist():
        key = path(entry.filename.removesuffix("/"))
        if (entry.orig_filename != entry.filename or key in names or entry.flag_bits & 1
                or stat.S_ISLNK(entry.external_attr >> 16)
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
            raise SourceError("invalid_asset_path")
        names.add(key)
    files = [n for n in names if n.endswith("_content_list.json")]
    if len(files) != 1:
        raise SourceError("unsupported_schema")
    directory = PurePosixPath(files[0]).parent
    origins = [n for n in names if n.endswith("_origin.pdf")]
    if origins:
        if len(origins) != 1:
            raise SourceError("source_mismatch")
        returned = z.read(origins[0])
        if hashlib.sha256(returned).hexdigest() != sha and not (
                online and source and hashlib.sha256(source).hexdigest() == sha and _same_pages(source, returned)):
            raise SourceError("source_mismatch")
    if "warpbeam.json" in names:
        manifest = _loads(z.read("warpbeam.json"))
        if manifest.get("schema") != "mineru/1":
            raise SourceError("unsupported_schema")
        if manifest.get("source_sha256") != sha:
            raise SourceError("source_mismatch")
    elif not online and not origins:
        raise SourceError("source_mismatch")
    blocks, media = [], {}
    raw = _loads(z.read(files[0]))
    if not isinstance(raw, list):
        raise SourceError("unsupported_schema")
    for item in raw:
        idx = item["page_idx"]
        if type(idx) != int:
            raise SourceError("invalid_page")
        kind = item["type"]
        key = item.get("img_path") or ""
        if key and key not in media:
            target = str(directory / path(key))
            if target not in names:
                raise SourceError("missing_asset")
            media[key] = image(z.read(target))
        text = (item.get("text") or "").strip()
        if kind == "equation":
            kind = "formula"
            if text and not text.startswith("$$"):
                text = "$$\n"+text+"\n$$"
        elif kind == "table":
            text = "\n".join(filter(None, [" ".join(item.get("table_caption") or []),
                                           item.get("table_body") or text,
                                           " ".join(item.get("table_footnote") or [])]))
        elif kind == "chart":
            kind = "figure"
            text = " ".join((item.get("chart_caption") or []) + (item.get("chart_footnote") or []))
        elif kind == "image":
            kind = "figure"
            text = " ".join(item.get("image_caption") or item.get("img_caption") or []) or text
            text = (text+"\n"+" ".join(item.get("image_footnote") or item.get("img_footnote") or [])).strip()
        elif item.get("text_level"):
            kind = "title"
            text = "# " + text
        else:
            kind = "text"
        bbox = item.get("bbox")
        if bbox is not None:
            if not isinstance(bbox,list) or len(bbox)!=4 or not all(
                    type(v) in (float,int) and 0 <= v <= 1000 for v in bbox):
                raise SourceError("invalid_bbox")
            bbox = [v / 1000 for v in bbox]
        blocks.append(dict(type=kind, page=idx+1, image_key=key, bbox=bbox,
                           text=text or (f"{kind} (p.{idx+1})" if key else "")))
    return dict(blocks=blocks, media=media, version="mineru-content-list/1")


def validate(parsed, count):
    blocks = parsed.get("blocks") or []
    pages = parsed.get("pages") or []
    if not isinstance(blocks, list) or len(blocks)>10000:
        raise SourceError("unsupported_schema")
    for pg in [p for p,_ in pages]+[b["page"] for b in blocks]:
        if type(pg) != int or not 1 <= pg <= count:
            raise SourceError("invalid_page")
    for b in blocks:
        if (b.get("type") not in ("text", "title", "table", "formula", "figure")
                or not isinstance(b.get("text"), str)
                or not isinstance(b.get("asset_label",""), str)
                or not isinstance(b.get("image_key",""), str)
                or not isinstance(b.get("headers", []), list)
                or not all(isinstance(v, str) for v in b.get("headers", []))):
            raise SourceError("unsupported_schema")
        if b.get("image_key") and path(b["image_key"]) not in parsed.get("media", {}):
            raise SourceError("missing_asset")
        box = b.get("bbox")
        if box is not None and (len(box) != 4 or not all(math.isfinite(v) for v in box)
                                or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)):
            raise SourceError("invalid_bbox")
    if not blocks and not pages:
        raise SourceError("parser_empty_output")
    return parsed


def load(data, sha, count, *, online=False, source=None):
    if len(data) > LIMIT:
        raise SourceError("result_too_large")
    try:
        if online and not data.startswith(b"PK"):
            raise SourceError("parser_zip_failed")
        if data.startswith(b"PK"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                result = _archive(z, sha, online, source)
        else:
            result = paper(_loads(data), sha)
        return validate(result, count)
    except SourceError:
        raise
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError,
            zipfile.BadZipFile, zlib.error, RuntimeError, OSError, EOFError):
        raise SourceError("invalid_result") from None
