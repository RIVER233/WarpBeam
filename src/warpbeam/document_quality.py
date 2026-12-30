"""Owner PDF diagnostics. A missing text layer is a risk, not proof of a scan."""
import hashlib
import json
import re
import shutil
import subprocess
from collections import defaultdict
from tempfile import TemporaryDirectory
from pathlib import Path

from . import ingestion
from .contracts import SourceError

PDF = "application/pdf"


def _issue(text, unmapped):
    if ingestion.garbled(text):
        return "garbled"
    if not ingestion.TERM.search(text):
        return "no_text"
    if unmapped:
        return "unmapped_cid"


def summarize(count, passages, raw=None, *, unmapped=(), gaps=None):
    grouped = defaultdict(list)
    for p in passages:
        grouped[p.page].append(p)
    rows, missing = [], []
    first = None
    repeated = count > 1
    for pg in range(1, count+1):
        parts = grouped[pg]
        text = raw[pg] if raw is not None else "\n".join(p.text for p in parts)
        if repeated:
            line = " ".join(text.split())
            if pg == 1:
                first = line
            repeated = 0 < len(line) <= 100 and line == first
        flags = []
        issue = (gaps and gaps.get(pg)) or _issue(text, pg in unmapped)
        if issue:
            flags.append(issue)
            missing.append(pg)
        if any(p.asset_type == "table" and not p.headers for p in parts):
            flags.append("missing_header")
        if (text.count("$$") % 2 or text.count("{") != text.count("}")
                or re.search(r"(?m)[=+±×÷^]\s*$", text)):
            flags.append("broken_formula")
        if any(p.asset_type == "figure" and not p.image_key for p in parts):
            flags.append("unbound_caption")
        rows.append(dict(page=pg, chars=len("".join(text.split())), flags=flags, passages=len(parts)))
    # Identical short pages warrant a look at the original, not automatic OCR.
    if repeated and not missing:
        for row in rows:
            row["flags"].append("repeated_text")
    return dict(pages=rows, count=count, covered=count-len(missing), ocr=missing,
                status="pending_ocr" if len(missing) == count else "mixed" if missing else "text")


def inspect_pdf(data, *, runs=None, strict=False):
    rows, unmapped, gaps = [], set(), None if strict else {}
    passages = ingestion.extract(PDF, data, inspection=rows, unmapped=unmapped, gaps=gaps, runs=runs)
    if strict and not passages:
        raise SourceError("no_searchable_text")
    if strict and any(ingestion.garbled(raw) for _, raw in rows):
        raise SourceError("invalid_glyph")
    return passages, summarize(len(rows), passages, dict(rows), unmapped=unmapped, gaps=gaps)


def _run(cmd, data=None):
    try:
        return subprocess.run(cmd, input=data, capture_output=True, timeout=60, check=True).stdout
    except subprocess.TimeoutExpired:
        raise SourceError("ocr_timeout") from None
    except OSError:
        raise SourceError("ocr_unavailable") from None
    except subprocess.CalledProcessError:
        raise SourceError("ocr_failed") from None


def _recognize(render, ocr, source, pg, language):
    """Retry sparse, uncertain pages at a lower scale before assuming they are empty."""
    best, best_score = "", -1
    for scale, lang, layout in [(2200,language,"3"),(1000,language,"3"),
                                (1000,language.split("+")[0],"6")]:
        image = _run([render, "-f", str(pg), "-l", str(pg), "-singlefile",
                      "-scale-to", str(scale), "-png", str(source)])
        tsv = _run([ocr,"stdin","stdout","-l",lang,"--psm",layout,"tsv"],image)
        lines = defaultdict(list)
        scores = []
        for row in tsv.decode(errors="replace").splitlines():
            cols = row.split("\t",11)
            if len(cols) != 12 or cols[0] != "5" or not cols[11].strip():
                continue
            lines[tuple(cols[2:5])].append(cols[11].strip())
            scores.append(float(cols[10]))
        if not scores:
            continue
        value = "\n".join(" ".join(words) for words in lines.values())
        # Joining TSV words can break every Chinese bigram in the passage index.
        if "chi_sim" in lang:
            value = re.sub(r"(?<=[一-鿿]) (?=[一-鿿])", "", value)
        if ingestion.garbled(value) or not ingestion.TERM.search(value):
            continue
        score = sum(scores)/len(scores)
        if score > best_score:
            best, best_score = value, score
        if len(scores) >= 20 or min(scores) >= 90 or score >= 92:
            break
    return best, best_score


def local_ocr(data, language):
    if language not in ("eng", "chi_sim", "chi_sim+eng"):
        raise SourceError("invalid_language")
    render, ocr = shutil.which("pdftoppm"), shutil.which("tesseract")
    if not render or not ocr:
        raise SourceError("ocr_unavailable")
    available = _run([ocr, "--list-langs"]).decode(errors="replace").split()
    if not set(language.split("+")).issubset(available):
        raise SourceError("ocr_language_missing")
    pages, recognized, total, uncertain = [], 0, 0, []
    with TemporaryDirectory() as tmp:
        source = Path(tmp) / "document.pdf"
        source.write_bytes(data)
        unmapped = set()
        for pg, raw in ingestion.pages(PDF, data, unmapped=unmapped, gaps={}):
            if _issue(raw, pg in unmapped):
                value, score = _recognize(render,ocr,source,pg,language)
                if pg in unmapped and not re.search("[一-鿿]", value):
                    # Do not replace an existing bilingual page with only its Latin text.
                    raise SourceError("ocr_failed")
                if not value:
                    continue
                if score < 80:
                    uncertain.append(pg)
                recognized += 1
            else:
                value = ingestion.clean_pdf_text(raw)
            total += len(value)
            if total > ingestion.MAX_TEXT:
                raise SourceError("text_too_large")
            pages.append((pg, value))
    if not recognized:
        raise SourceError("ocr_empty")
    version = _run([ocr, "--version"]).decode(errors="replace").splitlines()[0]
    return dict(pages=pages, version=version, uncertain=uncertain)


def digest(config):
    public = {k: config.get(k) for k in ("provider", "mode", "language", "base_url")}
    return hashlib.sha256(json.dumps(public, sort_keys=True).encode()).hexdigest()


def sample():
    """Fixed one-page diagnostic, independent of the library and current selection."""
    stream = b"BT /F1 18 Tf 20 140 Td (WarpBeam 7319) Tj ET"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(b"%010d 00000 n \n" % len(pdf))
        pdf.extend(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    start = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n"+b"".join(offsets))
    pdf.extend(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n" % start + b"%%EOF\n")
    return bytes(pdf)
