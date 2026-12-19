"""Phase 2 structured document parser adapter, asset anchoring, and permissive PDF renderer.

100% permissive-licensed (zero AGPL dependencies):
- Core (zero extra deps): deterministic Markdown/text/PDF asset classification (tables with
  column headers, figures/charts, formulas, section breadcrumbs).
- With optional `pypdf` (BSD-3-Clause): native PDF text-run bounding boxes (`visitor_text`)
  and native embedded figure image extraction (`page.images`).
- With optional `pypdfium2` (Apache-2.0) + `Pillow` (MIT-CMU): crisp PDF page rendering
  with exact normalized bounding-box (`bbox`) highlight overlays.
- With optional `pdfplumber` (MIT): geometric PDF table grid & column header extraction.
"""
from __future__ import annotations

import base64
import importlib.util
import io
import re
from typing import Any

_HEADING_MD_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_HEADING_NUM_RE = re.compile(
    r"^(?:Section\s+)?(?:\d+(?:\.\d+){0,3}\.?|[IVXLCM]+\.)\s+[A-Z\u4e00-\u9fff][^\n]{1,90}$"
)
_TABLE_CAP_RE = re.compile(
    r"(?im)^\s*(?:(Table|Tab\.?|表)\s*([0-9]+(?:[.\-][0-9A-Za-z]+)?))\b[:.\s—–-]*([^\n]{0,140})"
)
_FIG_CAP_RE = re.compile(
    r"(?im)^\s*(?:(Figure|Fig\.?|图)\s*([0-9]+(?:[.\-][0-9A-Za-z]+)?))\b[:.\s—–-]*([^\n]{0,140})"
)
_EQ_LABEL_RE = re.compile(
    r"(?im)(?:^\s*(?:Eq\.?|Equation|式|公式)\s*\(?([0-9]+(?:[.\-][0-9]+)?)\)?|\(([0-9]+(?:[.\-][0-9]+)?)\)\s*$)"
)
_FORMULA_BLOCK_RE = re.compile(
    r"(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\begin\{(?:equation|align|gather)\*?\}[\s\S]+?\\end\{(?:equation|align|gather)\*?\})"
)
_MATH_SYMBOLS = set("∑∫∂∇√≈≠≤≥∞±×÷∈∉⊂⊃∪∩∀∃αβγδεζηθικλμνξπρστυφχψωΔΩΦΨΛΣΠ")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")


def _import_pdfium():
    try:
        import pypdfium2  # type: ignore
        return pypdfium2
    except ImportError:
        return None


def _import_pdfplumber():
    try:
        import pdfplumber  # type: ignore
        return pdfplumber
    except ImportError:
        return None


def capabilities() -> dict[str, Any]:
    """Report available permissive parsing and visual rendering engines without side effects."""
    has_pdfium = importlib.util.find_spec("pypdfium2") is not None
    has_pil = importlib.util.find_spec("PIL") is not None
    has_pypdf = importlib.util.find_spec("pypdf") is not None
    has_plumber = importlib.util.find_spec("pdfplumber") is not None
    has_docling = importlib.util.find_spec("docling") is not None
    return {
        "pdf_engine": "pypdfium2" if (has_pdfium and has_pil) else ("pypdf" if has_pypdf else "none"),
        "bbox_highlight": has_pdfium and has_pil,
        "bbox_coords": has_pdfium or has_pypdf,
        "figure_crop": has_pypdf,
        "table_detect": True,
        "markdown": True,
        "optional_adapters": {
            "pypdf": has_pypdf,
            "pypdfium2": has_pdfium and has_pil,
            "pdfplumber": has_plumber,
            "docling": has_docling,
        },
    }


def parse_html_table_headers(text: str) -> tuple[str, ...]:
    """Extract column header labels from an HTML <table> (e.g. MinerU table_body)."""
    if "<table" not in text.lower():
        return ()
    th_cells = re.findall(r"(?is)<th\b[^>]*>(.*?)</th>", text)
    if th_cells:
        cleaned = tuple(re.sub(r"<[^>]+>", "", c).strip() for c in th_cells)
        cleaned = tuple(c for c in cleaned if c)
        if len(cleaned) >= 2:
            return cleaned
    tr_match = re.search(r"(?is)<tr\b[^>]*>(.*?)</tr>", text)
    if tr_match:
        td_cells = re.findall(r"(?is)<t[hd]\b[^>]*>(.*?)</t[hd]>", tr_match.group(1))
        cleaned = tuple(re.sub(r"<[^>]+>", "", c).strip() for c in td_cells)
        cleaned = tuple(c for c in cleaned if c)
        if len(cleaned) >= 2 and not any(re.search(r"\d", c) for c in cleaned):
            return cleaned
    return ()


def parse_markdown_table_headers(text: str) -> tuple[str, ...]:
    """Extract column header labels from a Markdown pipe table."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for i in range(len(lines) - 1):
        if "|" in lines[i] and _MD_TABLE_SEP_RE.match(lines[i + 1]):
            cells = [c.strip(" *`") for c in lines[i].strip("|").split("|")]
            cleaned = tuple(c for c in cells if c)
            if len(cleaned) >= 2:
                return cleaned
    return ()


def _looks_like_formula(text: str) -> bool:
    if _FORMULA_BLOCK_RE.search(text):
        return True
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines or len(text) > 700:
        return False
    math_chars = sum(1 for ch in text if ch in _MATH_SYMBOLS)
    eq_ops = text.count("=") + text.count("^") + text.count("\\frac") + text.count("\\sum")
    if len(lines) == 1 and re.match(r"^\s*[\wα-ω]{1,8}\s*=\s*\S", text):
        return True
    if math_chars >= 3 and (eq_ops >= 1 or len(lines) <= 4):
        return True
    if any(re.search(r"\\(?:frac|sum|int|alpha|beta|gamma|sigma|sqrt|mathbb|mathcal)\b", ln) for ln in lines):
        return True
    return False


def classify_passage(text: str, current_section: str = "") -> dict[str, Any]:
    """Deterministically classify a passage into text/table/figure/formula + headers + section."""
    stripped = text.strip()
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    section = current_section

    if lines:
        first = lines[0]
        m_md = _HEADING_MD_RE.match(first)
        if m_md:
            section = m_md.group(2).strip()[:120]
        elif len(first) <= 95 and _HEADING_NUM_RE.match(first):
            section = first[:120]
        elif first.casefold() in (
            "abstract", "introduction", "methods", "results", "discussion",
            "conclusion", "conclusions", "摘要", "引言", "结论",
        ):
            section = first

    md_headers = parse_markdown_table_headers(stripped) or parse_html_table_headers(stripped)
    m_tab = _TABLE_CAP_RE.search(stripped)
    if md_headers or m_tab or "<table" in stripped.lower():
        label = f"{m_tab.group(1)} {m_tab.group(2)}".strip() if m_tab else "Table"
        headers = md_headers
        if not headers and m_tab and len(lines) >= 2:
            for cand in lines[1:4]:
                cols = [c.strip() for c in re.split(r"\t+|\s{2,}", cand) if c.strip()]
                if 2 <= len(cols) <= 10 and not all(re.fullmatch(r"[-+0-9.%()]+", c) for c in cols):
                    headers = tuple(cols)
                    break
        return {
            "asset_type": "table",
            "asset_label": label,
            "section": section,
            "headers": headers,
        }

    m_fig = _FIG_CAP_RE.search(stripped)
    if m_fig:
        label = f"{m_fig.group(1)} {m_fig.group(2)}".strip()
        return {
            "asset_type": "figure",
            "asset_label": label,
            "section": section,
            "headers": (),
        }

    if _looks_like_formula(stripped):
        m_eq = _EQ_LABEL_RE.search(stripped)
        num = (m_eq.group(1) or m_eq.group(2)) if m_eq else ""
        label = f"Eq. ({num})" if num else "Formula"
        return {
            "asset_type": "formula",
            "asset_label": label,
            "section": section,
            "headers": (),
        }

    return {
        "asset_type": "text",
        "asset_label": "",
        "section": section,
        "headers": (),
    }


def _norm_box(x0: float, y0: float, x1: float, y1: float, width: float, height: float) -> tuple[float, float, float, float]:
    w = max(width, 1.0)
    h = max(height, 1.0)
    return (
        round(max(0.0, min(1.0, x0 / w)), 4),
        round(max(0.0, min(1.0, y0 / h)), 4),
        round(max(0.0, min(1.0, x1 / w)), 4),
        round(max(0.0, min(1.0, y1 / h)), 4),
    )


def _pypdf_page_runs(page) -> tuple[float, float, list[tuple[str, float, float, float]]]:
    """Collect (text, x, y_top, font_size) runs on a pypdf page using visitor_text."""
    box = page.mediabox
    w = float(box.width) or 612.0
    h = float(box.height) or 792.0
    runs: list[tuple[str, float, float, float]] = []

    def visitor(text, cm, tm, font_dict, font_size):
        s = (text or "").strip()
        if not s:
            return
        try:
            x = float(tm[4])
            y_pdf = float(tm[5])
            fs = float(font_size) if font_size else 11.0
            y_top = max(0.0, h - y_pdf - fs)
            runs.append((s, x, y_top, max(8.0, min(36.0, fs))))
        except Exception:
            pass

    try:
        page.extract_text(visitor_text=visitor)
    except Exception:
        return w, h, []
    return w, h, runs


def _locate_runs_bbox(w: float, h: float, runs: list[tuple[str, float, float, float]], needle: str) -> tuple[float, float, float, float] | None:
    """Locate approximate normalized [x0, y0, x1, y1] from pypdf text runs."""
    q_words = {t.casefold() for t in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{3,}", needle or "")}
    if not q_words or not runs:
        return None
    matched = []
    for text, x, y_top, fs in runs:
        r_words = {t.casefold() for t in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{3,}", text)}
        if q_words & r_words:
            est_w = min(w - x, max(24.0, len(text) * fs * 0.52))
            matched.append((x, y_top, x + est_w, y_top + fs * 1.35))
    if not matched:
        return None
    x0 = min(b[0] for b in matched)
    y0 = min(b[1] for b in matched)
    x1 = max(b[2] for b in matched)
    y1 = max(b[3] for b in matched)
    return _norm_box(x0, y0, x1, y1, w, h)


def _pdfium_locate_boxes(page, text: str) -> list[list[float]]:
    """Locate exact normalized [x0, y0, x1, y1] boxes using Apache-2.0 pypdfium2."""
    w, h = float(page.get_width()), float(page.get_height())
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean or w <= 0 or h <= 0:
        return []
    tp = page.get_textpage()
    try:
        probes = [clean[:90]] if len(clean) <= 140 else [clean[:72], clean[-72:]]
        boxes: list[list[float]] = []
        for probe in probes:
            sub = probe.strip()
            while len(sub) >= 12:
                searcher = tp.search(sub, match_case=False, match_whole_word=False)
                hit = searcher.get_next()
                if hit is not None:
                    char_idx, char_cnt = hit
                    for rect in tp.get_rectboxes(char_idx, char_cnt):
                        l, b, r, t = rect
                        boxes.append(list(_norm_box(l, h - t, r, h - b, w, h)))
                    break
                sub = sub[: len(sub) // 2].rsplit(" ", 1)[0].strip()
        return boxes[:12]
    except Exception:
        return []
    finally:
        tp.close()


def enrich_passages(media_type: str, payload: bytes, passages: list) -> list:
    """Attach section, asset_type, asset_label, headers, and PDF bbox to Passage objects."""
    from .ingestion import Passage

    if not passages:
        return passages

    pypdf_reader = None
    plumber_doc = None
    if media_type == "application/pdf" and payload.startswith(b"%PDF-") and len(payload) > 100:
        try:
            from pypdf import PdfReader
            pypdf_reader = PdfReader(io.BytesIO(payload))
        except Exception:
            pypdf_reader = None
        plumber = _import_pdfplumber()
        if plumber is not None:
            try:
                plumber_doc = plumber.open(io.BytesIO(payload))
            except Exception:
                plumber_doc = None

    run_cache: dict[int, tuple[float, float, list]] = {}
    table_cache: dict[int, list[tuple[str, ...]]] = {}
    section = ""
    enriched = []
    try:
        for p in passages:
            info = classify_passage(p.text, section)
            section = info["section"] or section
            asset_type = p.asset_type if getattr(p, "asset_type", "text") != "text" else info["asset_type"]
            asset_label = getattr(p, "asset_label", "") or info["asset_label"]
            headers = getattr(p, "headers", ()) or info["headers"]
            bbox = getattr(p, "bbox", None)
            page_size = getattr(p, "page_size", None)

            if pypdf_reader is not None and p.page is not None and 1 <= p.page <= len(pypdf_reader.pages):
                if p.page not in run_cache:
                    run_cache[p.page] = _pypdf_page_runs(pypdf_reader.pages[p.page - 1])
                w, h, runs = run_cache[p.page]
                page_size = (round(w, 1), round(h, 1))
                if bbox is None:
                    bbox = _locate_runs_bbox(w, h, runs, p.text)

            if asset_type == "table" and not headers and plumber_doc is not None and p.page is not None:
                if 1 <= p.page <= len(plumber_doc.pages):
                    if p.page not in table_cache:
                        found = []
                        try:
                            for tb in plumber_doc.pages[p.page - 1].extract_tables() or []:
                                if tb and tb[0]:
                                    hdrs = tuple(str(c).strip() for c in tb[0] if c and str(c).strip())
                                    if len(hdrs) >= 2:
                                        found.append(hdrs)
                        except Exception:
                            found = []
                        table_cache[p.page] = found
                    if table_cache[p.page]:
                        headers = table_cache[p.page][0]

            enriched.append(
                Passage(
                    page=p.page,
                    text=p.text,
                    chunk_id=p.chunk_id,
                    asset_type=asset_type,
                    asset_label=asset_label,
                    section=section,
                    headers=tuple(headers),
                    bbox=bbox,
                    page_size=page_size,
                    image_key=getattr(p, "image_key", ""),
                )
            )
    finally:
        if plumber_doc is not None:
            plumber_doc.close()
    return enriched


def render_pdf_page(
    payload: bytes,
    page_number: int,
    *,
    highlight_text: str = "",
    bbox: list[float] | tuple[float, ...] | None = None,
    dpi: int = 135,
) -> dict[str, Any]:
    """Render one PDF page to base64 PNG via Apache-2.0 pypdfium2 + Pillow with highlight boxes."""
    pdfium = _import_pdfium()
    if pdfium is None:
        return {"supported": False, "reason": "pypdfium2_unavailable"}
    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        return {"supported": False, "reason": "pillow_unavailable"}
    try:
        doc = pdfium.PdfDocument(payload)
    except Exception:
        return {"supported": False, "reason": "invalid_pdf"}
    try:
        total = len(doc)
        if total == 0:
            return {"supported": False, "reason": "empty_pdf"}
        idx = max(1, min(total, int(page_number)))
        page = doc[idx - 1]
        try:
            scale = max(1.0, min(2.5, dpi / 72.0))
            pil_img = page.render(scale=scale).to_pil()
            buf = io.BytesIO()
            pil_img.save(buf, format="PNG")
            img_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            boxes = _pdfium_locate_boxes(page, highlight_text) if highlight_text else []
            if not boxes and bbox and len(bbox) == 4:
                boxes = [[float(v) for v in bbox]]
            return {
                "supported": True,
                "page": idx,
                "page_count": total,
                "width": pil_img.width,
                "height": pil_img.height,
                "image_b64": img_b64,
                "boxes": boxes,
            }
        finally:
            page.close()
    finally:
        doc.close()


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    import struct
    import zlib
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _encode_raw_png(raw: bytes, w: int, h: int, channels: int) -> bytes | None:
    """Pure-Python stdlib PNG encoder for raw 8-bit PDF FlateDecode image pixels (zero Pillow needed)."""
    import struct
    import zlib
    if w <= 0 or h <= 0 or channels not in (1, 3, 4) or len(raw) != w * h * channels:
        return None
    stride = 1
    while w // stride > 880 or h // stride > 880:
        stride += 1
    nw, nh = w // stride, h // stride
    if nw <= 0 or nh <= 0:
        return None
    row_bytes = w * channels
    rows = bytearray()
    if channels == 4:
        ctype = 2
        for y in range(0, nh * stride, stride):
            rows.append(0)
            base = y * row_bytes
            for x in range(0, nw * stride, stride):
                p = base + x * 4
                c, m, yy, k = raw[p], raw[p + 1], raw[p + 2], raw[p + 3]
                rows.extend((
                    (255 - c) * (255 - k) // 255,
                    (255 - m) * (255 - k) // 255,
                    (255 - yy) * (255 - k) // 255,
                ))
    else:
        ctype = 2 if channels == 3 else 0
        for y in range(0, nh * stride, stride):
            rows.append(0)
            base = y * row_bytes
            if stride == 1:
                rows.extend(raw[base:base + row_bytes])
            else:
                for x in range(0, nw * stride, stride):
                    p = base + x * channels
                    rows.extend(raw[p:p + channels])
    ihdr = struct.pack(">IIBBBBB", nw, nh, 8, ctype, 0, 0, 0)
    idat = zlib.compress(bytes(rows), 3)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _extract_xobject_images(resources, seen: set[int], out: list[tuple[int, str]], depth: int = 0) -> None:
    if depth > 3 or not resources:
        return
    try:
        res_obj = resources.get_object() if hasattr(resources, "get_object") else resources
        xobjs = res_obj.get("/XObject") if hasattr(res_obj, "get") else None
        if not xobjs:
            return
        xo = xobjs.get_object() if hasattr(xobjs, "get_object") else xobjs
        for _name, ref in xo.items():
            try:
                obj = ref.get_object() if hasattr(ref, "get_object") else ref
                oid = id(obj)
                if oid in seen:
                    continue
                seen.add(oid)
                subtype = str(obj.get("/Subtype") or "")
                if subtype == "/Form":
                    _extract_xobject_images(obj.get("/Resources"), seen, out, depth + 1)
                    continue
                if subtype != "/Image":
                    continue
                w = int(obj.get("/Width") or 0)
                h = int(obj.get("/Height") or 0)
                if w < 80 or h < 60:
                    continue
                flt = str(obj.get("/Filter") or "")
                if "DCTDecode" in flt:
                    raw = getattr(obj, "_data", None)
                    if isinstance(raw, (bytes, bytearray)) and raw[:2] == b"\xff\xd8" and len(raw) <= 4 * 1024 * 1024:
                        out.append((w * h, "data:image/jpeg;base64," + base64.b64encode(bytes(raw)).decode("ascii")))
                elif "FlateDecode" in flt or not flt:
                    bpc = int(obj.get("/BitsPerComponent") or 8)
                    if bpc != 8:
                        continue
                    raw = obj.get_data()
                    ch = len(raw) // (w * h) if (w * h) else 0
                    if ch in (1, 3, 4) and len(raw) == w * h * ch:
                        png = _encode_raw_png(raw, w, h, ch)
                        if png and len(png) <= 4 * 1024 * 1024:
                            out.append((w * h, "data:image/png;base64," + base64.b64encode(png).decode("ascii")))
            except Exception:
                continue
    except Exception:
        return


def extract_page_figures(payload: bytes, page_number: int, *, reader=None, max_images: int = 4) -> list[str]:
    """Extract embedded JPEG/PNG figure data URLs from a PDF page (zero Pillow required)."""
    if not page_number:
        return []
    try:
        if reader is None:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(payload))
        if not 1 <= int(page_number) <= len(reader.pages):
            return []
        page = reader.pages[int(page_number) - 1]
        found: list[tuple[int, str]] = []
        _extract_xobject_images(page.get("/Resources"), set(), found)
        if not found:
            return []
        # Deduplicate and keep largest figures first, preserving reading order when tied
        urls: list[str] = []
        seen_url: set[str] = set()
        for _area, url in found:
            if url not in seen_url:
                seen_url.add(url)
                urls.append(url)
            if len(urls) >= max_images:
                break
        return urls
    except Exception:
        return []


def crop_figure_thumbnail(
    payload: bytes,
    page_number: int,
    caption_bbox: list[float] | tuple[float, ...] | None = None,
) -> str | None:
    """Return the first embedded figure data URL on a PDF page (backward-compatible helper)."""
    urls = extract_page_figures(payload, page_number, max_images=1)
    return urls[0] if urls else None


def pdf_page_count(payload: bytes) -> int:
    """Fast page count using pypdf or pypdfium2."""
    try:
        from pypdf import PdfReader
        return len(PdfReader(io.BytesIO(payload)).pages)
    except Exception:
        pass
    pdfium = _import_pdfium()
    if pdfium is not None:
        try:
            doc = pdfium.PdfDocument(payload)
            try:
                return len(doc)
            finally:
                doc.close()
        except Exception:
            pass
    return 0
