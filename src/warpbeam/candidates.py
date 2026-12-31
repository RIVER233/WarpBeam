"""Zero-model, incremental, read-scoped cross-document candidate discovery.

Discovers unverified cross-document candidate bridges from explicit citations,
definition sentences, and rare technical identifiers strictly inside the
caller's visible snapshot. Candidates never auto-enter the approved graph and
never chain unverified hops.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from . import access, retrieval
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .store import SourceStore

TOOL = "discover_candidates"
SCHEMA = {
    "name": TOOL,
    "description": "Find unverified links across documents via citations, definitions or rare identifiers.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "ref": {"type": "string"},
            "query": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25},
        },
    },
    "annotations": {"readOnlyHint": True},
}

_RFC_RE = re.compile(r"\bRFC[\s-]?(\d{3,5})\b|\[RFC(\d{3,5})\]", re.I)
_ARXIV_RE = re.compile(r"\barXiv:(\d{4}\.\d{4,5})(?:v\d+)?\b", re.I)
_DOI_RE = re.compile(r"\b(?:doi[:\s]+)?(10\.\d{4,9}/[A-Za-z0-9._;()/:+-]+)", re.I)

_EN_DEF_PATTERNS = (
    re.compile(
        r'(?:^|(?<=[.!?]\s))(?:"([^"]{2,48})"|([A-Z][A-Za-z0-9/_-]{1,32}(?:\s+[A-Za-z0-9/_-]{1,24}){0,3}))'
        r"\s+(?:is|are)\s+(?:defined\s+as|credentials?\s+used\s+to|a\s+security\s+token|a\s+profile\s+for|"
        r"short\s+textual\s+identifiers|a\s+credential|an?\s+[a-z-]+\s+mechanism|a\s+set\s+of|the\s+[a-z-]+\s+that|"
        r"a\s+[a-z-]+\s+that|used\s+to\s+[a-z]+)\b([^.!?]{8,220}[.!?]?)",
        re.M,
    ),
    re.compile(
        r'\b(?:term|terms)\s+"([^"]{2,48})"(?:[^.!?]{0,160}?)\bdefined\s+by\s+([^.!?]{6,120}[.!?]?)',
        re.I,
    ),
    re.compile(
        r'\b([A-Za-z][A-Za-z0-9/_-]{1,32}(?:\s+[A-Za-z0-9/_-]{1,20}){0,2})\s+'
        r"(?:means|refers\s+to)\s+([^.!?]{8,200}[.!?]?)",
        re.I,
    ),
)
_ZH_DEF_RE = re.compile(
    r"(?:^|(?<=[。！？；\s]))([A-Za-z0-9\u4e00-\u9fff_-]{1,24}?)\s*(?:是指|定义为|表示|指)([^。！？\n]{4,140}[。！？]?)"
)
_TERM_UNIT_RE = re.compile(
    r"\b(?:[A-Z]{2,}[A-Za-z0-9+_-]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*|"
    r"[A-Za-z0-9]+(?:\+[A-Za-z0-9]+|-[A-Za-z0-9]+)+|"
    r"\d+(?:\.\d+)?\s*(?:%|MPa|GPa|ms|MiB|KiB|GB|MB|kHz|MHz|GHz|Hz|deg|°C|nm|um|mm))\b"
)
_PHRASE_TECH_RE = re.compile(
    r"\b(?:access\s+token|bearer\s+token|proof-of-possession|sender-constrained|authorization\s+grant|"
    r"stub\s+resolver|recursive\s+resolver|resource\s+record|connection\s+id|flow\s+control|"
    r"dynamic\s+table|header\s+compression|kv\s+cache|paged\s+attention|flash\s*attention|"
    r"io-aware|multi-query\s+attention|head-of-line\s+blocking)\b",
    re.I,
)
_STOP_TERMS = frozenset({
    "rfc", "section", "must", "should", "may", "not", "optional", "required", "recommended",
    "http", "https", "ietf", "ieee", "iana", "utf", "ascii", "abnf", "uri", "url", "api",
    "json", "xml", "html", "pdf", "txt", "table", "figure", "abstract", "introduction",
    "this", "that", "these", "those", "such", "each", "some", "other", "more", "most",
    "model", "models", "method", "methods", "system", "systems", "data", "paper", "result",
    "results", "note", "notes", "example", "examples", "client", "server", "clients", "servers",
    "request", "response", "message", "header", "field", "value", "type", "name", "list",
    "state", "status", "error", "code", "version", "document", "specification", "standard",
    "uses", "using", "used", "based", "within", "without", "between", "through", "during",
    "however", "therefore", "although", "because", "while", "where", "which", "when",
    "also", "only", "both", "same", "different", "new", "first", "second", "one", "two",
    "the", "and", "for", "with", "from", "into", "over", "under", "about", "after", "before",
    "are", "was", "were", "been", "being", "have", "has", "had", "can", "will", "that", "its",
    "page", "pages", "doi", "arxiv", "bcp", "std", "errata", "copyright", "trust",
    "keywords", "follow", "state-of-the-art", "end-to-end", "real-time", "large-scale", "open-source",
    "pre-trained", "fine-tuned", "zero-shot", "few-shot", "high-level", "low-level",
})
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}|[\u4e00-\u9fff]+")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).casefold()


def _content_tokens(text: str) -> set[str]:
    out: set[str] = set()
    for t in _TOKEN_RE.findall(text.casefold()):
        if "一" <= t[0] <= "\u9fff":
            if len(t) == 1:
                continue
            out.update(t[i:i + 2] for i in range(len(t) - 1))
        elif t not in _STOP_TERMS and len(t) >= 2:
            out.add(t)
    return out


def _excerpt(text: str, needle: str, radius: int = 120) -> str:
    clean = text.strip()
    if len(clean) <= 280:
        return clean
    idx = clean.casefold().find(needle.casefold())
    if idx < 0:
        return clean[:280]
    start = max(0, idx - radius)
    end = min(len(clean), idx + len(needle) + radius)
    return clean[start:end].strip()


def _doc_own_ids(doc_id: str, first_passage: str) -> set[str]:
    own: set[str] = set()
    for m in _RFC_RE.finditer(doc_id):
        own.add(f"rfc:{m.group(1) or m.group(2)}")
    for m in _ARXIV_RE.finditer(doc_id):
        own.add(f"arxiv:{m.group(1).lower()}")
    for m in _DOI_RE.finditer(doc_id):
        own.add(f"doi:{m.group(1).rstrip('.,;)').lower()}")
    if own:
        return own
    head = first_passage[:140]
    m_rfc = _RFC_RE.search(head)
    if m_rfc:
        own.add(f"rfc:{m_rfc.group(1) or m_rfc.group(2)}")
    m_arxiv = _ARXIV_RE.search(head)
    if m_arxiv:
        own.add(f"arxiv:{m_arxiv.group(1).lower()}")
    m_doi = _DOI_RE.search(head)
    if m_doi:
        own.add(f"doi:{m_doi.group(1).rstrip('.,;)').lower()}")
    return own


def extract_passage_signals(doc_id: str, ref: str, text: str, own_ids: set[str]) -> list[tuple[str, str, str, str, str]]:
    """Return list of (kind, key, display, quote, detail) strictly from one passage."""
    out: list[tuple[str, str, str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, key: str, display: str, quote: str, detail: str = "") -> None:
        k = (kind, key)
        if k not in seen and key and key not in _STOP_TERMS:
            seen.add(k)
            out.append((kind, key, display, quote[:320], detail[:320]))

    # 1. Explicit document citations (RFC / arXiv / DOI)
    for m in _RFC_RE.finditer(text):
        num = m.group(1) or m.group(2)
        key = f"rfc:{num}"
        role = "self" if key in own_ids else "cite"
        add("citation", key, f"RFC {num}", _excerpt(text, m.group(0)), role)
    for m in _ARXIV_RE.finditer(text):
        aid = m.group(1).lower()
        key = f"arxiv:{aid}"
        role = "self" if key in own_ids else "cite"
        add("citation", key, f"arXiv:{aid}", _excerpt(text, m.group(0)), role)
    for m in _DOI_RE.finditer(text):
        doi = m.group(1).rstrip(".,;)").lower()
        key = f"doi:{doi}"
        role = "self" if key in own_ids else "cite"
        add("citation", key, f"DOI:{doi}", _excerpt(text, m.group(0)), role)

    # 2. Explicit definition sentences (English + Chinese)
    for pat in _EN_DEF_PATTERNS:
        for m in pat.finditer(text):
            groups = [g for g in m.groups() if g]
            if len(groups) < 2:
                continue
            term = re.sub(r"\s+", " ", groups[0]).strip(" \"'()[]{}:;,.")
            norm_term = _norm(term)
            if not norm_term or len(norm_term) < 2 or norm_term in _STOP_TERMS:
                continue
            # Strip leading determiners ("The ", "An ", "A ")
            norm_term = re.sub(r"^(?:the|an|a)\s+", "", norm_term)
            if not norm_term or norm_term in _STOP_TERMS:
                continue
            if norm_term.endswith("s") and len(norm_term) > 4 and not norm_term.endswith("ss"):
                singular = norm_term[:-1]
            else:
                singular = norm_term
            sent = m.group(0).strip()
            add("definition", f"def:{singular}", term, _excerpt(text, sent), sent)
    for m in _ZH_DEF_RE.finditer(text):
        term = m.group(1).strip()
        norm_term = _norm(term)
        if norm_term and norm_term not in _STOP_TERMS:
            sent = m.group(0).strip()
            add("definition", f"def:{norm_term}", term, _excerpt(text, sent), sent)

    # 3. Rare normative identifiers, compound terms, and units
    for m in _PHRASE_TECH_RE.finditer(text):
        phrase = re.sub(r"\s+", " ", m.group(0)).strip()
        norm_p = _norm(phrase)
        add("identifier", f"id:{norm_p}", phrase, _excerpt(text, phrase), "")
    for m in _TERM_UNIT_RE.finditer(text):
        tok = m.group(0).strip()
        norm_t = _norm(tok)
        has_alpha_or_unit = any(c.isalpha() for c in norm_t) or "%" in norm_t
        if len(norm_t) >= 3 and norm_t not in _STOP_TERMS and not norm_t.isdigit() and has_alpha_or_unit:
            if not norm_t.startswith("rfc"):
                add("identifier", f"id:{norm_t}", tok, _excerpt(text, tok), "")

    return out


def _install(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS candidate_docs(
        domain TEXT, doc_id TEXT, revision INTEGER, sha256 TEXT,
        PRIMARY KEY(domain, doc_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS candidate_signals(
        domain TEXT, doc_id TEXT, revision INTEGER, sha256 TEXT,
        ref TEXT, kind TEXT, sig_key TEXT, display TEXT, quote TEXT, detail TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS cand_sig_doc ON candidate_signals(domain, doc_id)")
    db.execute("CREATE INDEX IF NOT EXISTS cand_sig_key ON candidate_signals(domain, kind, sig_key)")


def _chunks(db, domain, doc_id, rev):
    bounds = retrieval._range(db, (domain, doc_id), rev)
    sql = "SELECT ordinal,chunk_id,body FROM passages WHERE domain=? AND doc_id=? AND revision=?"
    if bounds:
        sql += " AND rowid BETWEEN ? AND ?"
    return db.execute(sql + " ORDER BY ordinal", (domain, doc_id, rev, *(bounds or ()))).fetchall()


def sync_locked(db, domain: str, *, refresh=()) -> dict[str, int]:
    """Incrementally update candidate signals for changed/new/withdrawn docs in one transaction."""
    identity(domain)
    _install(db)
    # A source-only head can gain passages later without changing revision.
    if not retrieval.initialized(db):
        return {"indexed": 0, "removed": 0, "unchanged": 0}
    live: dict[str, tuple[int, str]] = {}
    for doc_id, rev, raw in db.execute(
        """SELECT h.doc_id, h.revision, h.event FROM indexed i JOIN heads h
           ON h.source_id=i.domain AND h.doc_id=i.doc_id AND h.revision=i.revision
           WHERE i.domain=? AND h.payload IS NOT NULL""",
        (domain,),
    ):
        live[doc_id] = (rev, json.loads(raw)["sha256"])

    cached = {
        doc_id: (rev, sha)
        for doc_id, rev, sha in db.execute(
            "SELECT doc_id, revision, sha256 FROM candidate_docs WHERE domain=?", (domain,)
        )
    }

    removed = [d for d in cached if d not in live]
    changed = [d for d, ver in live.items() if cached.get(d) != ver or d in refresh]

    for doc_id in removed + changed:
        db.execute("DELETE FROM candidate_signals WHERE domain=? AND doc_id=?", (domain, doc_id))
        db.execute("DELETE FROM candidate_docs WHERE domain=? AND doc_id=?", (domain, doc_id))
        has_llm = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_llm_docs'").fetchone()
        if has_llm:
            db.execute("DELETE FROM candidate_llm_signals WHERE domain=? AND doc_id=?", (domain, doc_id))
            db.execute("DELETE FROM candidate_llm_docs WHERE domain=? AND doc_id=?", (domain, doc_id))

    for doc_id in changed:
        rev, sha = live[doc_id]
        rows = _chunks(db, domain, doc_id, rev)
        first_body = rows[0][2] if rows else ""
        own_ids = _doc_own_ids(doc_id, first_body)
        batch = []
        for _ord, chunk_id, body in rows:
            ref = str(Reference(domain, doc_id, rev, sha, chunk_id))
            for kind, key, display, quote, detail in extract_passage_signals(doc_id, ref, body, own_ids):
                batch.append((domain, doc_id, rev, sha, ref, kind, key, display, quote, detail))
        if batch:
            db.executemany("INSERT INTO candidate_signals VALUES(?,?,?,?,?,?,?,?,?,?)", batch)
        db.execute("INSERT INTO candidate_docs VALUES(?,?,?,?)", (domain, doc_id, rev, sha))

    return {"indexed": len(changed), "removed": len(removed), "unchanged": len(live) - len(changed)}


def _install_llm(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS candidate_llm_docs(
        domain TEXT, doc_id TEXT, revision INTEGER, sha256 TEXT, model TEXT,
        PRIMARY KEY(domain, doc_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS candidate_llm_signals(
        domain TEXT, doc_id TEXT, revision INTEGER, sha256 TEXT,
        ref TEXT, kind TEXT, sig_key TEXT, display TEXT, quote TEXT, detail TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS cand_llm_doc ON candidate_llm_signals(domain, doc_id)")
    db.execute("CREATE INDEX IF NOT EXISTS cand_llm_key ON candidate_llm_signals(domain, kind, sig_key)")


def sync_llm_concepts(home, domain: str, config, *, transport=None) -> dict[str, int]:
    """Opt-in incremental ingest-time LLM concept normalization cached in SQLite.

    Runs one fail-closed verbatim-verified extraction per new/changed live document.
    Unchanged (doc_id, revision, sha256, model) entries make 0 LLM calls.
    Never writes to graph_links.
    """
    from . import llm_extract

    identity(domain)
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _install_llm(db)
        live: dict[str, tuple[int, str]] = {}
        for doc_id, rev, raw in db.execute(
            "SELECT doc_id, revision, event FROM heads WHERE source_id=? AND payload IS NOT NULL ORDER BY doc_id",
            (domain,),
        ):
            live[doc_id] = (rev, json.loads(raw)["sha256"])

        cached = {
            doc_id: (rev, sha, model)
            for doc_id, rev, sha, model in db.execute(
                "SELECT doc_id, revision, sha256, model FROM candidate_llm_docs WHERE domain=?", (domain,)
            )
        }
        removed = [d for d in cached if d not in live]
        changed = [d for d, (rev, sha) in live.items() if cached.get(d) != (rev, sha, config.model)]

        for doc_id in removed:
            db.execute("DELETE FROM candidate_llm_signals WHERE domain=? AND doc_id=?", (domain, doc_id))
            db.execute("DELETE FROM candidate_llm_docs WHERE domain=? AND doc_id=?", (domain, doc_id))

        pending_passages: list[tuple[str, int, str, str, str]] = []
        projections = {}
        for doc_id in changed:
            rev, sha = live[doc_id]
            rows = db.execute(
                "SELECT ordinal, chunk_id, body FROM passages WHERE domain=? AND doc_id=? AND revision=? ORDER BY ordinal",
                (domain, doc_id, rev),
            ).fetchall()
            if not rows:
                continue
            # Pick first substantive passage (>= 80 chars), falling back to first passage
            chosen_cid, chosen_body = rows[0][1], rows[0][2]
            for _ord, cid, body in rows:
                if len(body.strip()) >= 80:
                    chosen_cid, chosen_body = cid, body
                    break
            ref = str(Reference(domain, doc_id, rev, sha, chosen_cid))
            projections[doc_id] = db.execute(
                "SELECT digest FROM indexed WHERE domain=? AND doc_id=? AND revision=?",
                (domain, doc_id, rev)).fetchone()
            pending_passages.append((doc_id, rev, sha, ref, chosen_body))

    # Perform LLM HTTP calls outside SQLite write lock so readers/writers are never blocked
    extracted: list[tuple[str, int, str, str, list[dict[str, Any]], int]] = []
    total_rejected = 0
    for doc_id, rev, sha, ref, body in pending_passages:
        res = llm_extract.extract_concepts(ref, body, config, transport=transport)
        total_rejected += len(res["rejected"])
        extracted.append((doc_id, rev, sha, ref, res["concepts"], len(res["rejected"])))

    if extracted:
        with SourceStore(home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            _install_llm(db)
            for doc_id, rev, sha, ref, concepts, _rej in extracted:
                current = db.execute("SELECT digest FROM indexed WHERE domain=? AND doc_id=? AND revision=?",
                                     (domain, doc_id, rev)).fetchone()
                if current is None or current != projections[doc_id]:
                    raise SourceError("conflict")
                db.execute("DELETE FROM candidate_llm_signals WHERE domain=? AND doc_id=?", (domain, doc_id))
                db.execute("DELETE FROM candidate_llm_docs WHERE domain=? AND doc_id=?", (domain, doc_id))
                batch = [
                    (domain, doc_id, rev, sha, ref, "llm_concept", f"llm:{c['canonical']}", c["label"], c["quote"], config.model)
                    for c in concepts
                ]
                if batch:
                    db.executemany("INSERT INTO candidate_llm_signals VALUES(?,?,?,?,?,?,?,?,?,?)", batch)
                db.execute(
                    "INSERT INTO candidate_llm_docs VALUES(?,?,?,?,?)",
                    (domain, doc_id, rev, sha, config.model),
                )

    return {
        "indexed": len(extracted),
        "removed": len(removed),
        "unchanged": len(live) - len(changed),
        "concepts_saved": sum(len(x[4]) for x in extracted),
        "concepts_rejected": total_rejected,
    }


def sync(home, domain: str) -> dict[str, int]:
    with SourceStore(home).connect() as db:
        db.execute("BEGIN IMMEDIATE")
        return sync_locked(db, domain)


def _load_visible_signals(db, domain: str, allowed: set[str] | None) -> tuple[dict[str, tuple[int, str]], list[tuple]]:
    """Read signals strictly for visible live docs without mutating the database."""
    live: dict[str, tuple[int, str]] = {}
    for doc_id, rev, raw in db.execute(
        "SELECT doc_id, revision, event FROM heads WHERE source_id=? AND payload IS NOT NULL ORDER BY doc_id",
        (domain,),
    ):
        if allowed is not None and doc_id not in allowed:
            continue
        live[doc_id] = (rev, json.loads(raw)["sha256"])

    has_table = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_docs'").fetchone())
    cached: dict[str, tuple[int, str]] = {}
    if has_table and live:
        for doc_id, rev, sha in db.execute(
            "SELECT doc_id, revision, sha256 FROM candidate_docs WHERE domain=?", (domain,)
        ):
            if doc_id in live and live[doc_id] == (rev, sha):
                cached[doc_id] = (rev, sha)

    signals: list[tuple] = []
    if cached:
        placeholders = ",".join("?" for _ in cached)
        for row in db.execute(
            f"SELECT doc_id, ref, kind, sig_key, display, quote, detail FROM candidate_signals "
            f"WHERE domain=? AND doc_id IN ({placeholders})",
            (domain, *sorted(cached)),
        ):
            signals.append(row)

    for doc_id, (rev, sha) in live.items():
        if doc_id in cached:
            continue
        rows = _chunks(db, domain, doc_id, rev)
        first_body = rows[0][2] if rows else ""
        own_ids = _doc_own_ids(doc_id, first_body)
        for _ord, chunk_id, body in rows:
            ref = str(Reference(domain, doc_id, rev, sha, chunk_id))
            for kind, key, display, quote, detail in extract_passage_signals(doc_id, ref, body, own_ids):
                signals.append((doc_id, ref, kind, key, display, quote, detail))

    # Load optional ingest-time LLM normalized concept signals strictly for matching live visible revisions
    has_llm_table = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_llm_signals'").fetchone())
    if has_llm_table and live:
        placeholders = ",".join("?" for _ in live)
        for doc_id, rev, sha, ref, kind, key, display, quote, detail in db.execute(
            f"SELECT doc_id, revision, sha256, ref, kind, sig_key, display, quote, detail "
            f"FROM candidate_llm_signals WHERE domain=? AND doc_id IN ({placeholders})",
            (domain, *sorted(live)),
        ):
            if live.get(doc_id) == (rev, sha):
                signals.append((doc_id, ref, kind, key, display, quote, detail))

    return live, signals


def _definitions_conflict(term: str, detail_a: str, detail_b: str) -> bool:
    if not detail_a or not detail_b:
        return False
    # If either definition explicitly references an RFC/doc shared with the other, not a homonym.
    if _RFC_RE.search(detail_a) and _RFC_RE.search(detail_b):
        ids_a = {m.group(1) or m.group(2) for m in _RFC_RE.finditer(detail_a)}
        ids_b = {m.group(1) or m.group(2) for m in _RFC_RE.finditer(detail_b)}
        if ids_a & ids_b:
            return False
    term_toks = _content_tokens(term) | {t + "s" for t in _content_tokens(term)} | {t[:-1] for t in _content_tokens(term) if t.endswith("s")}
    ta = _content_tokens(detail_a) - term_toks
    tb = _content_tokens(detail_b) - term_toks
    if len(ta) < 2 or len(tb) < 2:
        return False
    overlap = len(ta & tb) / min(len(ta), len(tb))
    return overlap < 0.2


# Filter where a signal was used, not which standard the author cited.
_ADMIN = re.compile(
    r"requirement levels?|key *words? (?:in|for|follow)|meanings? of these terms|"
    r"(?:interpreted|described) (?:as|in)|all capitals|copyright|license-info|"
    r"internet standards? (?:is|are) available|status of this (?:memo|document)|"
    r"legal provisions|rights reserved|规范用语|版权声明|关键词解释", re.I)
_GENERIC = {"issn", "shall", "ietf", "iesg", "license-info", "out-of-order", "crlf",
            "get", "llm", "llms", "gpu", "gpus", "cpu", "cpus"}


def _context(quote):
    return {w for w in _content_tokens(quote) if len(w) >= 5 and not any(c.isdigit() for c in w)}


def discover_locked(
    db,
    domain: str,
    allowed: set[str] | None = None,
    *,
    ref: str | None = None,
    query: str | None = None,
    limit: int = 10,
    max_fanout: int = 5,
) -> dict[str, Any]:
    """Build cross-document unverified candidates strictly inside visible docs (read-only)."""
    identity(domain)
    if type(limit) is not int or not 1 <= limit <= 25:
        raise SourceError("invalid_arguments")
    start_doc = _anchor_doc(db, domain, allowed, ref)
    if query is not None and (not isinstance(query, str) or len(query) > 256):
        raise SourceError("invalid_arguments")

    return _rank(db, domain, _visible_buckets(db, domain, allowed), start_doc, ref, query, limit, max_fanout)


def _anchor_doc(db, domain, allowed, ref):
    start_doc = None
    if ref is not None:
        parsed = Reference.parse(ref)
        if parsed.domain != domain or (allowed is not None and parsed.doc_id not in allowed):
            raise SourceError("denied")
        if retrieval._resolve(db, ref, domain, "candidates")["status"] != "ok":
            raise SourceError("stale")
        start_doc = parsed.doc_id
    return start_doc


def _visible_buckets(db, domain, allowed):
    """Build from one authorized snapshot. Reuse only inside its scoped connection generation."""
    live, signals = _load_visible_signals(db, domain, allowed)

    # Group signals by (kind, sig_key) -> per-doc first representative occurrence
    buckets: dict[tuple[str, str], dict[str, tuple[str, str, str, str]]] = {}
    for doc_id, sref, kind, key, display, quote, detail in signals:
        per_doc = buckets.setdefault((kind, key), {})
        # Prefer "self" anchor for citations or keep first occurrence
        if doc_id not in per_doc or (kind == "citation" and detail == "self" and per_doc[doc_id][3] != "self"):
            per_doc[doc_id] = (sref, display, quote, detail)

    # Also allow a document that *mentions* a defined term (via identifier or text match) to link to a doc that defines it!
    defined_terms = {key[4:]: per_doc for (kind, key), per_doc in buckets.items() if kind == "definition"}
    patterns = {t: (re.compile(r"\b" + re.escape(t) + r"s?\b", re.I) if t.isascii()
                    else re.compile(re.escape(t))) for t in defined_terms if len(t) >= (4 if t.isascii() else 2)}
    if defined_terms:
        for doc_id, (rev, sha) in live.items():
            # Check if doc_id mentions any defined term not yet in its definition bucket
            needed = [t for t, per_doc in defined_terms.items() if doc_id not in per_doc and len(t) >= (4 if t.isascii() else 2)]
            if not needed:
                continue
            rows = _chunks(db, domain, doc_id, rev)
            # Python re.I also matches these four non-ASCII letters against
            # [a-z]. Leave such passages to the regex, along with all word
            # boundaries. Other mixed-language text can use the literal guard.
            folded = [body.lower() if body.isascii() or not any(c in body for c in "İıſK") else None
                      for _, _, body in rows]
            for term in needed:
                pat = patterns[term]
                literal = term.lower() if term.isascii() else None
                for (_, chunk_id, body), lower in zip(rows, folded):
                    if literal is not None and lower is not None and literal not in lower:
                        continue
                    m = pat.search(body)
                    if m:
                        mref = str(Reference(domain, doc_id, rev, sha, chunk_id))
                        buckets[("definition", f"def:{term}")][doc_id] = (mref, m.group(0), _excerpt(body, m.group(0)), "")
                        break

    # Compute corroboration only from the authorized projection. Additional
    # unrelated documents cannot make a boilerplate co-citation substantive.
    support = {doc: set() for doc in live}
    for (kind, key), signals_by_doc in buckets.items():
        if kind not in ("identifier", "definition") or key.split(":", 1)[-1] in _GENERIC:
            continue
        for doc, (_, _, quote, _) in signals_by_doc.items():
            if not _ADMIN.search(quote):
                support[doc].add(key)
    return live, buckets, support


def _adjacency(db, domain, visible):
    """Index incident signals, retaining the original per-key populations for IDF and fanout."""
    live, buckets, support = _visible_buckets(db, domain, visible)
    incident = {}
    for key, signals in buckets.items():
        if len(signals) > 1:
            for doc in signals:
                incident.setdefault(doc, {})[key] = signals
    return live, incident, support


def _neighbors(db, domain, visible, work, doc):
    if "neighbors" not in work:
        work["neighbors"] = _adjacency(db, domain, visible)
    live, incident, support = work["neighbors"]
    return live, incident.get(doc, {}), support


def _rank(db, domain, prepared, start_doc, ref, query=None, limit=25, max_fanout=5):
    live, buckets, support = prepared
    n_docs = len(live)
    q_norm = _norm(query) if query else ""
    q_tokens = _content_tokens(query) if query else set()

    raw_candidates: list[dict[str, Any]] = []
    excluded_homonyms: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str, str]] = set()

    # A common acronym alone has little value. Use independent, longer
    # terms from the opening text to check whether two abstracts share a topic.
    from functools import lru_cache

    @lru_cache(maxsize=512)
    def topics(doc):
        rows = _chunks(db, domain, doc, live[doc][0])
        return _context(" ".join(r[2] for r in rows[:6])[:3500])

    # Priority order: citation > definition > llm_concept > identifier
    kind_rank = {"citation": 4, "definition": 3, "llm_concept": 2, "identifier": 1}
    max_df_id = min(8, max(2, n_docs // 2)) if n_docs >= 4 else n_docs
    max_df_llm = (n_docs - 1) if 3 <= n_docs <= 8 else (max(4, n_docs // 2) if n_docs > 8 else n_docs)

    for (kind, key), per_doc in sorted(buckets.items(), key=lambda kv: (-kind_rank[kv[0][0]], kv[0][1])):
        if start_doc is not None and start_doc not in per_doc:
            continue
        docs = sorted(per_doc)
        if len(docs) < 2:
            continue
        generic = kind == "identifier" and key[3:] in _GENERIC
        if kind == "identifier" and len(docs) > (max(8, max_df_id) if generic else max_df_id):
            continue
        if kind == "llm_concept" and len(docs) > max_df_llm:
            continue

        # Order anchor docs first (self-citations or explicit definitions first)
        if kind == "citation":
            docs.sort(key=lambda d: (0 if per_doc[d][3] == "self" else 1, d))
        elif kind == "definition":
            docs.sort(key=lambda d: (0 if per_doc[d][3] else 1, d))

        fanout: dict[str, int] = {}
        # Preserve pair order (and fanout decisions) without enumerating unrelated pairs.
        pivot = docs.index(start_doc) if start_doc is not None else len(docs) - 1
        for i, da in enumerate(docs[:pivot+1]):
            partners = (start_doc,) if start_doc is not None and i < pivot else docs[i+1:]
            for db_doc in partners:
                if fanout.get(da, 0) >= max_fanout or fanout.get(db_doc, 0) >= max_fanout:
                    continue
                a_doc, b_doc = (da, db_doc) if (start_doc is None or start_doc == da) else (db_doc, da)
                ref_a, disp_a, quote_a, det_a = per_doc[a_doc]
                ref_b, disp_b, quote_b, det_b = per_doc[b_doc]

                # Filter by ref if specified (prefer candidates anchored to start_doc; exact ref boost)
                if q_norm:
                    hay = _norm(" ".join((disp_a, disp_b, quote_a, quote_b, key, a_doc, b_doc)))
                    if q_norm not in hay and not (q_tokens and q_tokens.issubset(_content_tokens(hay))):
                        continue

                if kind in ("identifier", "citation") and det_a != "self" and det_b != "self":
                    if _ADMIN.search(quote_a) or _ADMIN.search(quote_b):
                        continue
                    if generic:
                        common = topics(a_doc) & topics(b_doc)
                        if len(common) < 5 or not any(len(w) >= 10 for w in common):
                            continue
                    if kind == "citation":
                        same_topic = bool(support[a_doc] & support[b_doc])
                        if not same_topic and len(_context(quote_a) & _context(quote_b)) < 3:
                            continue

                def_match = "none"
                if kind == "definition":
                    if det_a and det_b:
                        if _definitions_conflict(key[4:], det_a, det_b):
                            excluded_homonyms.append({
                                "bridge": disp_a,
                                "source_doc": a_doc,
                                "target_doc": b_doc,
                                "source_ref": ref_a,
                                "target_ref": ref_b,
                                "reason": "divergent_definitions",
                            })
                            continue
                        def_match = "matched"
                    elif det_a or det_b:
                        def_match = "defined_on_one_side"

                pair_sig = (min(a_doc, b_doc), max(a_doc, b_doc), key)
                if pair_sig in seen_pairs:
                    continue
                seen_pairs.add(pair_sig)
                fanout[da] = fanout.get(da, 0) + 1
                fanout[db_doc] = fanout.get(db_doc, 0) + 1

                cid_raw = f"{domain}|{kind}|{key}|{ref_a}|{ref_b}"
                cid = "cand-" + hashlib.sha256(cid_raw.encode("utf-8")).hexdigest()[:16]
                exact_ref_boost = 1 if (ref is not None and ref_a == ref) else 0
                direct_cite_boost = 1 if (kind == "citation" and (det_a == "self" or det_b == "self")) else 0
                score = kind_rank[kind] * 10 + direct_cite_boost * 5 + exact_ref_boost * 3 + (2 if def_match == "matched" else 0)

                raw_candidates.append({
                    "id": cid,
                    "status": "unverified_candidate",
                    "signal": kind,
                    "bridge": disp_a,
                    "bridge_key": key,
                    "score": score,
                    "direct_citation": bool(direct_cite_boost),
                    "definition_match": def_match,
                    "source_doc": a_doc,
                    "source_ref": ref_a,
                    "source_quote": quote_a,
                    "target_doc": b_doc,
                    "target_ref": ref_b,
                    "target_quote": quote_b,
                    "prefill": {
                        "ref": ref_b if ref_a == ref else ref_a,
                        "left": a_doc if kind == "citation" else disp_a,
                        "right": disp_a if kind == "citation" else b_doc,
                        "kind": "cites" if kind == "citation" else "mentions",
                        "quote": (quote_b if ref_a == ref else quote_a)[:200],
                        "definition": (det_a or det_b)[:200],
                    },
                })

    raw_candidates.sort(key=lambda r: (-r["score"], r["source_doc"], r["target_doc"], r["id"]))
    # A single target must not occupy every slot. Preserve the best bridge
    # for each pair and count other signals without calling them corroboration.
    grouped = {}
    for row in raw_candidates:
        pair = (row["source_doc"], row["target_doc"])
        if pair in grouped:
            grouped[pair]["other_bridges"] += 1
        else:
            grouped[pair] = dict(row, other_bridges=0)
    raw_candidates = list(grouped.values())
    truncated = len(raw_candidates) > limit
    return {
        "schema": "candidates/1",
        "visible_docs": n_docs,
        "candidates": raw_candidates[:limit],
        "excluded_homonyms": excluded_homonyms[:limit],
        "truncated": truncated,
    }


def discover(home, token: str, args: dict[str, Any]) -> dict[str, Any]:
    """Scoped, read-only candidate discovery for an authorized reader token."""
    if not isinstance(args, dict) or (args.keys() - SCHEMA["inputSchema"]["properties"].keys()):
        raise SourceError("invalid_arguments")
    limit = args.get("limit", 10)
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        if grant["role"] != "reader":
            raise SourceError("denied")
        allowed = set(grant["documents"]) if grant["documents"] is not None else None
        return discover_locked(
            db,
            grant["domain"],
            allowed,
            ref=args.get("ref"),
            query=args.get("query"),
            limit=limit,
        )
