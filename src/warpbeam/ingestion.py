"""Page-local text extraction, Markdown/table chunking, PDF cleanup, and deterministic lexical terms."""
import hashlib
import io
import re
from dataclasses import dataclass

from .contracts import SourceError

MAX_TEXT = 4_000_000
MAX_CHUNKS = 10_000
TERM = re.compile(r"[一-鿿]+|[^\W_一-鿿]+(?:-[^\W_一-鿿]+)*")
REFERENCES = re.compile(r"(?im)^[ \t]*(?:references|参考文献)[ \t]*[:：]?[ \t]*$")
_MD_HEADING = re.compile(r"^(#{1,6})\s+.+")
_MD_TABLE_SEP = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")
_LINE_NUM_ONLY = re.compile(r"^\s*(\d{1,3})\s*$")
_LINE_NUM_TRAIL = re.compile(r"^(.*\S)\s+(\d{1,3})\s*$")


def terms(text):
    # Encode hyphenated identifiers as one FTS token, distinct from "EF 204".
    for word in TERM.findall(text.casefold()):
        pieces = word if "一" <= word[0] <= "鿿" else (word,)
        yield " ".join(piece.encode().hex() for piece in pieces)


def chunk_digest(page, ordinal, text):
    key = f"chunk/1:{page}:{ordinal}:{text}".encode()
    return hashlib.sha256(key).hexdigest()


@dataclass(frozen=True)
class Passage:
    page: int | None
    text: str
    chunk_id: str
    asset_type: str = "text"
    asset_label: str = ""
    section: str = ""
    headers: tuple[str, ...] = ()
    bbox: tuple[float, float, float, float] | None = None
    page_size: tuple[float, float] | None = None
    image_key: str = ""


def garbled(raw):
    return "\x00" in raw or "\ufffd" in raw or bool(re.search(r"\(cid:\d+\)", raw))


def clean_pdf_text(raw: str) -> str:
    """Clean submission margin line numbers and broken hyphens from extracted PDF text."""
    text = raw.replace("\r\n", "\n")
    lines = text.split("\n")

    # Detect consecutive manuscript line numbers (standalone or trailing integers incrementing by +1)
    candidates: list[tuple[int, int, str]] = []
    for idx, line in enumerate(lines):
        m_only = _LINE_NUM_ONLY.match(line)
        if m_only:
            candidates.append((idx, int(m_only.group(1)), "only"))
            continue
        m_trail = _LINE_NUM_TRAIL.match(line)
        if m_trail:
            num = int(m_trail.group(2))
            prefix = m_trail.group(1)
            # Avoid stripping years or decimal/unit endings like "p. 12" or "2024"
            if num <= 250 and not re.search(r"(?:p\.|pp\.|Fig\.|Table|Eq\.|Section|Vol\.|No\.|=|±)$", prefix, re.I):
                candidates.append((idx, num, "trail"))

    # A numeric column or a series of measured values is not a margin.
    # Require interleaved manuscript numbers, consecutive from 1, with prose.
    strip_indices = {}
    run = []
    for idx, num, kind in candidates:
        if num != len(run) + 1 or (run and idx != run[-1][0] + 1):
            if run:
                break
            continue
        run.append((idx, kind))
    if (len(run) >= 6 and [k for _, k in run[:4]] == ["trail", "only"] * 2
            and sum(len(lines[i].split()) >= 4 for i, k in run if k == "trail") >= 2):
        strip_indices = dict(run)

    if strip_indices:
        cleaned_lines = []
        for idx, line in enumerate(lines):
            kind = strip_indices.get(idx)
            if kind == "only":
                continue
            if kind == "trail":
                m = _LINE_NUM_TRAIL.match(line)
                cleaned_lines.append(m.group(1) if m else line)
            else:
                cleaned_lines.append(line)
        text = "\n".join(cleaned_lines)

    # Strip PDF invisible soft hyphens and fix spurious spaces around hyphens
    text = text.replace("\u00ad", "")
    text = re.sub(r"([A-Za-z])\s+-([a-z]{2,})", r"\1-\2", text)
    # Rejoin line-wrapped hyphenated words without breaking double newlines
    text = re.sub(r"([A-Za-z]{2,})-\n([a-z]{2,})", r"\1\2", text)
    # Reflow jagged single-line PDF wraps inside prose paragraphs while keeping paragraph breaks
    out_paras: list[str] = []
    for para in re.split(r"\n[ \t]*\n", text):
        plines = [ln.strip() for ln in para.split("\n") if ln.strip()]
        if len(plines) <= 1:
            out_paras.append("\n".join(plines))
            continue
        merged: list[str] = [plines[0]]
        for ln in plines[1:]:
            prev = merged[-1]
            # Keep intentional breaks before headings, list items, captions, or equations
            if (
                re.match(r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z]|[-*•]\s+|Table\s+\d|Fig\.?\s*\d|Figure\s+\d|Eq\.?\s*\(|#)", ln)
                or len(prev) < 28
                or prev.endswith((":", "："))
            ):
                merged.append(ln)
            elif prev.endswith("-") and len(prev) >= 3 and prev[-2].isalpha() and ln[0].islower():
                merged[-1] = prev[:-1] + ln
            else:
                merged[-1] = prev + " " + ln
        out_paras.append("\n".join(merged))
    return "\n\n".join(out_paras)


def _split_markdown_blocks(body: str) -> list[str]:
    """Split Markdown into coherent heading, table (header-preserving), code, and prose blocks."""
    lines = body.split("\n")
    blocks: list[str] = []
    buf: list[str] = []
    in_fence = False
    i = 0

    def flush():
        nonlocal buf
        chunk = "\n".join(buf).strip()
        if chunk:
            blocks.append(chunk)
        buf = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("$$"):
            if not in_fence:
                flush()
                in_fence = True
                buf.append(line)
                if stripped.startswith("$$") and len(stripped) > 2 and stripped.endswith("$$"):
                    in_fence = False
                    flush()
            else:
                buf.append(line)
                in_fence = False
                flush()
            i += 1
            continue
        if in_fence:
            buf.append(line)
            i += 1
            continue
        # Detect Markdown pipe table and keep caption + header + separator attached if chunked
        if i + 1 < len(lines) and "|" in line and _MD_TABLE_SEP.match(lines[i + 1]):
            flush()
            caption_prefix = ""
            if blocks and re.match(r"(?i)^(?:Table|Tab\.?|表)\s*[0-9]+", blocks[-1]) and len(blocks[-1]) <= 180:
                caption_prefix = blocks.pop() + "\n"
            table_lines = [line, lines[i + 1]]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                table_lines.append(lines[i])
                i += 1
            header_prefix = caption_prefix + "\n".join(table_lines[:2])
            rows = table_lines[2:]
            full_table = caption_prefix + "\n".join(table_lines)
            if len(full_table) <= 1000 or not rows:
                blocks.append(full_table)
            else:
                cur = [header_prefix]
                cur_len = len(header_prefix)
                for r in rows:
                    if cur_len + len(r) + 1 > 980 and len(cur) > 1:
                        blocks.append("\n".join(cur))
                        cur = [header_prefix, r]
                        cur_len = len(header_prefix) + len(r) + 1
                    else:
                        cur.append(r)
                        cur_len += len(r) + 1
                if cur:
                    blocks.append("\n".join(cur))
            continue
        if _MD_HEADING.match(stripped):
            flush()
            blocks.append(line.strip())
            i += 1
            continue
        if not stripped:
            flush()
            i += 1
            continue
        buf.append(line)
        i += 1
    flush()
    return blocks


def _unmapped_gb1(font):
    # Identity maps character codes to glyph IDs, not to Unicode. Only inspect
    # fonts actually used to draw text, including those nested in form XObjects.
    if (not font or "/ToUnicode" in font or font.get("/Encoding") not in ("/Identity-H", "/Identity-V")
            or not font.get("/DescendantFonts")):
        return False
    try:
        info = font["/DescendantFonts"][0].get_object()["/CIDSystemInfo"]
        return info.get("/Registry") == "Adobe" and info.get("/Ordering") == "GB1"
    except (KeyError, IndexError, TypeError, AttributeError):
        return False


def pages(media_type, payload, *, unmapped=None, geometry=None, gaps=None):
    if media_type in ("text/plain", "text/markdown"):
        try:
            yield None, payload.decode("utf-8-sig")
        except UnicodeError:
            raise SourceError("invalid_utf8") from None
        return
    try:
        from pypdf import PdfReader
        from pypdf.errors import LimitReachedError
    except ImportError:
        raise SourceError("pdf_unavailable") from None
    try:
        reader = PdfReader(io.BytesIO(payload))
        if reader.is_encrypted:
            raise SourceError("encrypted_pdf")
        count = len(reader.pages)
        if not count:
            raise SourceError("invalid_pdf")

        def observe(text, cm, tm, font, size):
            if number not in unmapped and not text.isascii() and _unmapped_gb1(font):
                unmapped.add(number)

        visitor = observe if unmapped is not None else None
        for number, page in enumerate(reader.pages, 1):
            if geometry is not None:
                geometry.clear()
            try:
                if geometry is None:
                    text = page.extract_text(visitor_text=visitor) or ""
                else:
                    from .parser_adapter import _pypdf_page_text
                    text, geometry[number] = _pypdf_page_text(page, visitor)
            except LimitReachedError:
                # Only owner inspection can represent partial coverage. Stop at
                # the first limit, without trying another stream or raising it.
                if gaps is None:
                    raise
                for pg in range(number, count + 1):
                    gaps[pg] = "parse_limit" if pg == number else "not_extracted"
                    yield pg, ""
                return
            yield number, text
    except SourceError:
        raise
    except Exception:
        raise SourceError("invalid_pdf") from None


def _table_parts(text):
    """Repeat the caption and explicit header. Leave complex row spans intact."""
    if len(text) <= 4000 or re.search(r"(?i)\browspan\s*=", text):
        yield text
        return
    rows = list(re.finditer(r"(?is)<tr\b[^>]*>.*?</tr\s*>", text))
    if not rows or len(re.findall(r"(?i)<table\b", text)) != 1:
        yield text
        return
    first = 0
    header_end = text.lower().find("</thead>")
    while first < len(rows) and (re.search(r"(?i)<th\b", rows[first][0])
                                  or rows[first].start() < header_end):
        first += 1
    if first == len(rows) or any(text[a.end():b.start()].strip()
                                 for a,b in zip(rows[first:], rows[first+1:])):
        yield text
        return
    prefix, suffix = text[:rows[first].start()], text[rows[-1].end():]
    # Do not amplify a very long header across thousands of pieces.
    if len(prefix)+len(suffix) >= 2000:
        yield text
        return
    body = ""
    for row in rows[first:]:
        if body and len(prefix)+len(body)+len(row[0])+len(suffix) > 4000:
            yield prefix + body + suffix
            body = ""
        body += row[0]
    yield prefix + body + suffix


def _parts(text, kind="text"):
    if "<table" in text.lower():
        yield from _table_parts(text)
    elif kind == "table" and any(_MD_TABLE_SEP.match(line) for line in text.splitlines()):
        yield from _split_markdown_blocks(text)
    elif kind in ("formula", "figure", "table") or "$$" in text or any(
            _MD_TABLE_SEP.match(line) for line in text.splitlines()):
        yield text
    else:
        start = 0
        while start < len(text):
            end = min(start + 1000, len(text))
            if end < len(text):
                split = text.rfind(" ", start + 500, end)
                if split > start:
                    end = split
            chunk = text[start:end].strip()
            if chunk:
                yield chunk
            if end >= len(text):
                break
            overlap = max(end - 128, start + 1)
            snap = text.find(" ", overlap, end)
            next_start = snap + 1 if 0 <= snap < end - 24 else overlap
            start = next_start if next_start > start else end


def extract(media_type, payload, *, inspection=None, unmapped=None, gaps=None, runs=None):
    passages = []
    size = 0
    finished = False
    geometry = {}
    remaining = 16_384
    chars_left = 500_000
    for page, raw in pages(media_type, payload, unmapped=unmapped, geometry=geometry, gaps=gaps):
        size += len(raw)
        if size > MAX_TEXT:
            raise SourceError("text_too_large")
        if runs is not None and page in geometry:
            # Bound both visitor objects and text held for an immediate reparse.
            entries = geometry[page][2]
            remaining -= 1 + len(entries)
            chars_left -= sum(len(row[0]) for row in entries)
            if remaining < 0 or chars_left < 0:
                runs.clear()
                runs = None
            else:
                runs[page] = geometry[page]
        if inspection is not None:
            inspection.append((page, raw))
            if finished or garbled(raw):
                continue
        if "\x00" in raw or "\ufffd" in raw:
            raise SourceError("invalid_glyph")
        normalized = clean_pdf_text(raw) if media_type == "application/pdf" else raw.replace("\r\n", "\n")
        body, *tail = REFERENCES.split(normalized, maxsplit=1)
        paragraphs = (
            _split_markdown_blocks(body)
            if media_type == "text/markdown"
            else re.split(r"\n[ \t]*\n", body)
        )
        for paragraph in paragraphs:
            for text in _parts(paragraph):
                if not TERM.search(text) and not text.startswith("$$"):
                    continue
                if len(passages) >= MAX_CHUNKS:
                    raise SourceError("too_many_chunks")
                digest = chunk_digest(page, len(passages), text)
                bbox = page_size = None
                if page in geometry:
                    from .parser_adapter import _locate_runs_bbox
                    w, h, page_runs = geometry[page]
                    bbox = _locate_runs_bbox(w, h, page_runs, text)
                    page_size = (round(w, 1), round(h, 1))
                passages.append(Passage(page, text, digest, bbox=bbox, page_size=page_size))
        if tail:
            if inspection is None:
                break
            finished = True
    if not passages:
        if inspection and b"%%EOF" in payload and all(garbled(s) or not TERM.search(s) for _,s in inspection):
            return []
        raise SourceError("no_searchable_text")

    # Fast-path skip for trivial plain text without headings/tables/figures/formulas
    needs_enrich = media_type in ("text/markdown", "application/pdf") or any(
        any(tok in p.text for tok in ("|", "#", "$$", "\\", "Table", "Fig", "Eq.", "表", "图", "公式"))
        for p in passages
    )
    if needs_enrich:
        from . import parser_adapter
        passages = parser_adapter.enrich_passages(media_type, payload, passages)
    return passages


def extract_from_structured_blocks(
    blocks: list[dict],
    raw_pdf: bytes | None = None,
    *, runs=None,
) -> list[Passage]:
    """Build structured Passages from MinerU / Docling / Mistral structured blocks preserving bbox & images."""
    from . import parser_adapter

    passages: list[Passage] = []
    size = 0
    section = ""
    for b in blocks:
        page = int(b.get("page") or 1)
        btype = str(b.get("type") or "text")
        text = str(b.get("text") or "").replace("\r\n", "\n").strip()
        if not text:
            continue
        size += len(text)
        if size > MAX_TEXT:
            raise SourceError("text_too_large")
        bbox_raw = b.get("bbox")
        bbox = tuple(float(v) for v in bbox_raw) if (isinstance(bbox_raw, (list, tuple)) and len(bbox_raw) == 4) else None
        img_key = str(b.get("image_key") or "")
        headers = tuple(str(h) for h in (b.get("headers") or []) if str(h).strip())
        alabel = str(b.get("asset_label") or "")

        if btype == "title":
            section = text.lstrip("# ").strip()[:120]

        for piece in _parts(text, btype):
            if not TERM.search(piece) and not img_key and btype != "formula":
                continue
            if len(passages) >= MAX_CHUNKS:
                raise SourceError("too_many_chunks")
            info = parser_adapter.classify_passage(piece, section)
            section = info["section"] or section
            atype = btype if btype in ("table", "figure", "formula") else info["asset_type"]
            label = alabel or info["asset_label"]
            hdrs = headers or info["headers"]
            digest = chunk_digest(page, len(passages), piece)
            passages.append(Passage(
                page=page,
                text=piece,
                chunk_id=digest,
                asset_type=atype,
                asset_label=label,
                section=section,
                headers=tuple(hdrs),
                bbox=bbox,
                image_key=img_key,
            ))
    if not passages:
        raise SourceError("no_searchable_text")
    # Fill missing bboxes via pypdf if any block lacked external bbox
    if raw_pdf and any(p.bbox is None for p in passages):
        passages = parser_adapter.enrich_passages("application/pdf", raw_pdf, passages, runs=runs)
    return passages


def extract_from_markdown_pages(page_items: list[tuple[int, str]], raw_pdf: bytes | None = None) -> list[Passage]:
    """Build structured Passage list from externally parsed per-page Markdown (MinerU/Mistral/Docling/Gemini)."""
    passages: list[Passage] = []
    size = 0
    for page, raw in page_items:
        text_norm = (raw or "").replace("\r\n", "\n")
        size += len(text_norm)
        if size > MAX_TEXT:
            raise SourceError("text_too_large")
        body, *tail = REFERENCES.split(text_norm, maxsplit=1)
        for paragraph in _split_markdown_blocks(body):
            for text in _parts(paragraph):
                if not TERM.search(text) and not text.startswith("$$"):
                    continue
                if len(passages) >= MAX_CHUNKS:
                    raise SourceError("too_many_chunks")
                digest = chunk_digest(page, len(passages), text)
                passages.append(Passage(page, text, digest))
        if tail:
            break
    if not passages:
        raise SourceError("no_searchable_text")
    from . import parser_adapter
    if raw_pdf:
        passages = parser_adapter.enrich_passages("application/pdf", raw_pdf, passages)
    else:
        passages = parser_adapter.enrich_passages("text/markdown", b"", passages)
    return passages
