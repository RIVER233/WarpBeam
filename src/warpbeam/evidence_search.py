"""Small lexical query expansions over authorized text, independent of document format."""
from collections import Counter
import math
import re

from .ingestion import terms

_WORD = re.compile(r"[一-鿿]+|[^\W_]+(?:[-._][^\W_]+)*", re.UNICODE)
_HAN = re.compile(r"[一-鿿]+")
_LINK = re.compile(r"[a-zA-Z0-9]+(?:[._-][a-zA-Z0-9]+)+|[a-z]+[A-Z][a-zA-Z0-9]+")
_STOP = frozenset("a an and the of to in by or with for from which that this is what are".split())


def facets(query):
    """Keep whole terms and add adjacent Chinese pairs for long unsegmented queries."""
    words = _WORD.findall(_HAN.sub(r" \g<0> ", query.casefold()))
    direct, parts = [], []
    for word in words:
        if word in _STOP or len(word) < 2:
            continue
        direct.append(word)
        if _HAN.fullmatch(word):
            parts.extend(word[i:i+2] for i in range(len(word)-1))
        else:
            parts.extend(w for w in re.split(r"[-._]", word) if len(w) >= 3 and w not in _STOP)
    return list(dict.fromkeys(direct + parts))[:32]


def _match(words):
    # Bind only encoded index terms. Neither user text nor a found phrase is FTS syntax.
    phrases = (" ".join(terms(w)) for w in words)
    return " OR ".join(dict.fromkeys(f'"{p}"' for p in phrases if p))


def _hints(text, words, *, explicit_only=False):
    """Rank compact shared identifiers, quoted labels, and local phrases near a hit."""
    text = text[:1800]
    near = []
    for line in text.splitlines():
        if any(w in line.casefold() for w in words):
            near.append(line)
    found = {}
    for line in (near or text.splitlines())[:4]:
        for s in _LINK.findall(line):
            if explicit_only and not any(c.isdigit() for c in s):
                continue
            if 4 <= len(s) <= 48 and s.casefold() not in words and any(c.isalpha() for c in s):
                found.setdefault(s.casefold(), 3 if any(c.isdigit() for c in s) else 2)
        for s in re.findall(r'[「“《"]([^」”》"\n]{2,32})[」”》"]', line):
            if s.casefold() not in words:
                found.setdefault(s.casefold(), 2)
        if explicit_only:
            continue
        for span in _HAN.findall(line):
            for i in range(len(span)-3):
                phrase = span[i:i+4]
                if not any(w in phrase or phrase in w for w in words):
                    found.setdefault(phrase, 1)
    return sorted(found, key=lambda w: -found[w])[:16]


def _focus(text, weights):
    """Return a code-point position in the original snippet, never an invented quote."""
    start, best, pos = 0, -1, 0
    for line in text.splitlines(keepends=True):
        folded = line.casefold()
        score = sum(weight for word, weight in weights.items() if word in folded)
        if score > best:
            best, pos = score, start
        start += len(line)
    return pos


def expand(response, query, limit, fetch):
    """Fuse bounded searches and keep the most relevant distinct sources near the top."""
    if query.startswith("path:") or not query.strip():
        return
    words = facets(query)
    # Keep exact identifiers and explicit constraints intact.
    if not words or re.search(r"(?<!\w)(?:_[a-z]\w*|[A-Z_][A-Z0-9_]*_[A-Z0-9_]+)(?!\w)", query):
        return
    direct = response["results"]
    if direct:
        first = direct[0]
        stem = first["doc_id"].rsplit(".", 1)[0].casefold()
        if (stem in re.findall(r"\w+", query.casefold()) or
                any(re.search(r"\b" + re.escape(w) + r"\b", first["snippet"]) for w in query.split()
                    if w.startswith("_"))):
            return
    if not any(_HAN.search(w) for w in words) and len(words) < 4 and not direct:
        return
    if len(words) == 1 and words[0].isascii():
        return
    # Do not broaden an exact multi-word match into weaker standalone terms.
    if direct and not any(_HAN.search(w) for w in words) and len(words) <= 3:
        # Only follow explicit links from a short exact phrase.
        if "unmatched" in direct[0] or not _hints(direct[0]["snippet"], words):
            return
    pool = {x["ref"]: x for x in direct}
    def recall(keys, count):
        expr = _match(keys)
        if expr:
            for hit in fetch(expr, count):
                pool.setdefault(hit["ref"], hit)
    # A full direct hit needs no broader OR search. A shared label can
    # still lead to another document when only one source matched.
    complete = bool(direct) and all(w in direct[0]["snippet"].casefold() for w in words)
    crowded = len(direct) == limit and len({x["doc_id"] for x in direct}) == 1
    if complete and (limit == 1 or (not crowded and len(direct) == 1 and
                                   not _hints(direct[0]["snippet"], words))):
        return
    if not complete or crowded:
        recall(words, 64)
    # An OR page can be crowded by a single topic. Give unrepresented terms one pass.
    represented = " ".join(x["snippet"].casefold() for x in list(pool.values())[:8])
    absent = [w for w in words if w not in represented]
    if absent and len(absent) != len(words) and len(pool) >= 8:
        recall(absent[:8], 16)
    if not pool:
        return
    matched = {ref: {w for w in words if w in x["snippet"].casefold()} for ref, x in pool.items()}
    freq = Counter(w for found in matched.values() for w in found)
    weight = {w: (1 + math.log((len(pool)+1)/(freq[w]+1))) * min(3, len(w)/2)
              for w in words}
    scores = {}
    for ref, found in matched.items():
        hit = pool[ref]
        exact = query.casefold() in hit["snippet"].casefold()
        if found and (exact or len(found) >= 2 or any(
                (_HAN.fullmatch(w) and len(w) >= 3) or "_" in w or "-" in w for w in found)):
            # An exact identifier component (edition, locale, batch, etc.)
            # can break ties but cannot qualify an unrelated passage.
            labels = set(re.findall(r"[^\W_]+", hit["doc_id"].casefold()))
            bonus = sum(weight[w] for w in words if w in labels and w not in found)
            scores[ref] = sum(weight[w] for w in found) + min(6, bonus) + (100 if exact else 0)
    if not scores:
        return
    def key(ref):
        return -scores[ref], pool[ref]["doc_id"], ref
    ranked = sorted(scores, key=key)
    top = ranked[0]
    seed = pool[top]
    diverse = any(pool[r]["doc_id"] != seed["doc_id"] for r in ranked)
    # Multiple files need not cover an explicit reference. Follow an
    # identifier or quoted label only if no other ranked source contains it.
    hints = _hints(seed["snippet"], words, explicit_only=diverse) if limit > 1 else []
    if diverse and hints:
        others = "\n".join(pool[r]["snippet"] for r in ranked if pool[r]["doc_id"] != seed["doc_id"])
        other_text = others.casefold()
        hints = [h for h in hints if h not in other_text]
    links = {}
    if hints:
        recall(hints, 32)
        frequency = Counter()
        for ref, hit in pool.items():
            if hit["doc_id"] == seed["doc_id"]:
                continue
            body = hit["snippet"].casefold()
            shared = [h for h in hints if h in body]
            if shared:
                frequency.update(shared)
                links[ref] = shared
                scores.setdefault(ref, 0)
        links = {ref: next(h for h in shared if frequency[h] <= 6)
                 for ref, shared in links.items() if any(frequency[h] <= 6 for h in shared)}
    # Keep the top match. Reserve at most one early slot for a new linked source.
    ordered = [top]
    if links:
        linked = min(links, key=lambda ref: (hints.index(links[ref]), *key(ref)))
        ordered.append(linked)
    used = {pool[r]["doc_id"] for r in ordered}
    rest = []
    for ref in ranked:
        if ref in ordered:
            continue
        doc = pool[ref]["doc_id"]
        if doc not in used:
            ordered.append(ref)
            used.add(doc)
        else:
            rest.append(ref)
    result = []
    for ref in (ordered + rest)[:limit]:
        hit = pool[ref]
        focus = dict(weight)
        if ref in links and ref == ordered[1]:
            hit["related_by"] = links[ref]
            focus[links[ref]] = sum(weight.values()) + 1
        hit["focus_start"] = _focus(hit["snippet"], focus)
        result.append(hit)
    response["results"] = result
    response.pop("diagnostic", None)
    response["warnings"] = ["expanded_terms"]

def select_sources(rows, groups):
    """Promote one already-ranked passage per requested group. Never widen access."""
    wanted = {doc: i for i, group in enumerate(groups) for doc in group}
    chosen, rest = {}, []
    for hit in rows:
        group = wanted.get(hit["doc_id"])
        if group is not None and group not in chosen:
            chosen[group] = hit
        else:
            rest.append(hit)
    return list(chosen.values()) + rest


def coverage(query, rows, groups):
    """Signals about this page only. Never infer truth or document existence."""
    ids = {r["doc_id"] for r in rows}
    gaps = {}
    missing = [i for i, group in enumerate(groups, 1) if ids.isdisjoint(group)]
    if missing:
        gaps["missing_groups"] = missing
    if rows and not query.startswith("path:") and not rows[0].get("static_calls"):
        text = "\n".join(r["doc_id"] + "\n" + r["snippet"] for r in rows).casefold()
        terms = dict.fromkeys(_WORD.findall(query.casefold()))
        absent = [w for w in terms if 2 <= len(w) <= 24 and w not in _STOP and w not in text]
        if absent and len(terms) > 1:
            gaps["unseen_terms"] = absent[:3]
    return gaps
