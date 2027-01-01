"""Opt-in code search. Never consult the owner's filesystem or private path bindings."""
import hashlib
import heapq
import re

from .contracts import SourceError
from .ingestion import terms


def path_ids(path):
    # Inbox uses this exact case-sensitive relative-name digest as its public ID.
    path = path.replace("\\", "/")
    if not path or ":" in path or any(p in ("", ".", "..") for p in path.split("/")):
        raise SourceError("invalid_query")
    return {path, "file-" + hashlib.sha256(path.encode()).hexdigest()[:24]}


def _rows(db, domain, scope, projection=None, match=None, depth=None):
    """Use the same authorized heads for FTS candidates and substring fallback."""
    source, rank = projection or ("passages p", None)
    sql = f"""SELECT p.domain,p.doc_id,h.event,p.chunk_id,p.page,p.body,p.ordinal,NULL
              FROM {source} JOIN heads h ON p.domain=h.source_id
                AND p.doc_id=h.doc_id AND p.revision=h.revision
              WHERE h.payload IS NOT NULL AND (? IS NULL OR p.domain=?)"""
    args = [domain, domain]
    if scope:
        sql += " AND p.doc_id IN (?,?)"
        args.extend(sorted(scope))
    if rank:
        sql += f""" AND {rank} MATCH ?
                   ORDER BY bm25({rank}),p.domain,p.doc_id,p.ordinal LIMIT ?"""
        args.extend([match, depth])
    return db.execute(sql, args)


_PY_DEF = re.compile(r"(?m)^(?:async[ \t]+)?def[ \t]+([^\W\d]\w*)[ \t]*\(")


def _module_definition(db, domain, names, symbols, scope):
    """A file and a function are independent terms. FTS cannot see filenames."""
    identifiers = [s for s in names if s.isidentifier() and s.isascii()]
    if not identifiers:
        return None
    if scope:
        docs = [p for p in scope if p.endswith(".py")]
    else:
        docs = [p if p.endswith(".py") else p + ".py" for p in names
                if p.endswith(".py") or p in identifiers]
    if not docs:
        return None
    # Stay inside authorized heads, including explicit path filters.
    marks = ",".join("?" for _ in docs)
    found = db.execute(f"""SELECT doc_id FROM heads WHERE source_id=? AND payload IS NOT NULL
                        AND doc_id IN ({marks}) ORDER BY doc_id LIMIT 2""", (domain, *docs)).fetchall()
    if len(found) != 1:
        return None
    doc = found[0][0]
    wanted = [s for s in identifiers if s not in (doc[:-3], "def", "async")]
    if not wanted:
        return None
    best = None
    for row in _rows(db, domain, path_ids(doc)):
        if row[1] != doc:
            continue
        body = row[5]
        for match in _PY_DEF.finditer(body):
            symbol = match[1]
            if symbol not in wanted:
                continue
            missing = [p.casefold() for p in names if p not in (doc, doc[:-3])
                       and p.casefold() not in body.casefold()]
            if symbols.intersection(missing):
                continue
            score = (wanted.index(symbol), len(missing), row[6])
            if best is None or score < best[0]:
                best = (score, row[0], doc, row[6], row[2:], missing)
    return best


def _rank(rows, needle, parts, symbols, limit, literal):
    boundary = re.compile(r"(?<!\w)" + re.escape(needle) + r"(?!\w)")
    definitions = {p: re.compile(r"(?m)^\s*(?:(?:async\s+)?(?:def|class)\s+"
                                 + re.escape(p) + r"\b|" + re.escape(p) + r"\s*(?:=(?!=)|:))")
                   for p in parts if p.isidentifier()}
    found = set()
    visible = False

    def candidates():
        nonlocal visible
        for row in rows:
            domain, doc, _, _, _, text, ordinal, _ = row
            visible = True
            body = text.casefold()
            exact = bool(needle and needle in body)
            if literal and not exact:
                continue
            names = {doc.casefold(), doc.rsplit(".", 1)[0].casefold()}
            filename = names.intersection(parts)
            content = {p for p in parts if p in body}
            matched = filename | content
            found.update(matched)
            missing = [] if exact else [p for p in parts if p not in matched]
            definition = any(pattern.search(body) for p, pattern in definitions.items() if p in content)
            if missing:
                # Never drop an explicit symbol. A lone generic term is too weak.
                if symbols:
                    if not symbols <= content:
                        continue
                elif not (
                    len(matched) >= 2 and content and (filename or definition or len(parts) >= 3)
                    or (doc.endswith(".py") and definition and any(
                        p.isascii() and len(p) > 2 and p in content for p in parts)
                        and all(not p.isascii() for p in missing))
                ):
                    continue
            score = (exact, exact and bool(boundary.search(body)), not missing,
                     bool(filename), len(matched), definition)
            yield tuple(-v for v in score), domain, doc, ordinal, row[2:], missing

    ranked = heapq.nsmallest(limit, candidates(), key=lambda r: r[:4])
    return ranked, found, visible


def search(db, query, domain, mode, limit, ready, projection):
    literal = mode == "literal"
    scope = None
    if not literal and query.startswith("path:"):
        path, _, query = query[5:].partition(" ")
        scope = path_ids(path)
        query = query.strip()
    if not query.strip() and not scope:
        raise SourceError("invalid_query")
    raw = [] if literal else list(dict.fromkeys(query.split()))
    if len(raw) > 64:
        raise SourceError("invalid_query")
    # A qualified function can be declared in its module or called elsewhere.
    names = []
    dotted = [p for p in raw if re.fullmatch(r"[a-zA-Z_]\w*\.[a-zA-Z_]\w*", p)]
    documents = set()
    if dotted and ready:
        placeholders = ",".join("?" for _ in dotted)
        docs = db.execute(f"""SELECT lower(doc_id) FROM heads WHERE payload IS NOT NULL
                           AND (? IS NULL OR source_id=?) AND lower(doc_id) IN ({placeholders})""",
                          (domain, domain, *(p.casefold() for p in dotted)))
        documents = {row[0] for row in docs}
    for p in raw:
        if p in dotted and p.casefold() not in documents:
            names.extend(p.split("."))
        else:
            names.append(p)
    parts = list(dict.fromkeys(p.casefold() for p in names))
    spelling = {p.casefold(): p for p in names}
    symbols = {p.casefold() for p in names if re.fullmatch(r"[A-Z_][A-Z0-9_]*_[A-Z0-9_]+|_[a-z]\w*", p)}
    needle = query.casefold()
    tokens = list(dict.fromkeys(terms(query))) if projection else []
    ranked = []
    if 0 < len(tokens) <= 64:
        # Encoded terms only. Limit reranking work independently of corpus size.
        # Keep explicit identifiers together before limiting candidates. Common
        # individual words otherwise crowd their definitions out of the pool.
        phrases = [" ".join(terms(symbol)) for symbol in sorted(symbols)]
        if phrases and all(phrases):
            match = " AND ".join(f'"{phrase}"' for phrase in phrases)
        else:
            match = " OR ".join(f'"{word}"' for word in tokens)
        rows = _rows(db, domain, scope, projection, match, max(64, 4 * limit))
        ranked, _, _ = _rank(rows, needle, parts, symbols, limit, literal)
    if not ranked:
        # Preserve punctuation, within-token substrings and complete miss diagnostics.
        rows = _rows(db, domain, scope) if ready else ()
        ranked, found, visible = _rank(rows, needle, parts, symbols, limit, literal)
    if ready and not literal and domain is not None and (not ranked or ranked[0][5] or len(parts) <= 2 or dotted):
        preferred = _module_definition(db, domain, names, symbols, scope)
        if preferred and (not preferred[5] or not ranked or ranked[0][5]):
            ranked = [preferred] + [r for r in ranked if r[1:4] != preferred[1:4]][:limit-1]
    if ranked:
        # Return partial leads only when there is no complete indexed candidate.
        if not ranked[0][5]:
            ranked = [r for r in ranked if not r[5]]
        omissions = [[spelling[p] for p in r[5]] for r in ranked]
        warning = None
        if any(omissions):
            warning = "partial_symbol_match" if symbols else "partial_term_match"
        return [r[4] for r in ranked], None, warning, omissions
    if not visible:
        diagnostic = {"reason": "path_not_found" if scope else "no_visible_passages"}
    elif literal:
        diagnostic = {"reason": "literal_not_found"}
    else:
        missing = [spelling[p] for p in parts if p not in found]
        remaining = [p for p in parts if p in found]
        diagnostic = dict(reason="terms_missing" if missing else "terms_not_together",
                          unmatched=missing, retry="Try a visible term alone or a shorter literal.")
        if remaining:
            diagnostic["matched"] = remaining
    return [], diagnostic, None, []
