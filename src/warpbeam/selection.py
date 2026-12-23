"""Choose one intact passage per ranked document under an exact character ceiling."""
from collections import Counter
from math import log, sqrt
import re

from .projection import _tokens

_SPLIT = re.compile(r"[,;:?!。；，！？]|\b(?:and|whereas|while|but|versus|then)\b", re.I)


def _fit(groups, scores, lengths, budget):
    """Replace low-value stretches first. Every swap strictly shortens a row."""
    chosen = [max(group, key=scores.__getitem__) for group in groups]
    excess = sum(lengths[i] for i in chosen) - budget
    while excess > 0:
        best = None
        for slot, (old, group) in enumerate(zip(chosen, groups)):
            for new in group:
                cut = lengths[old] - lengths[new]
                if cut > 0:
                    loss = scores[old] - scores[new]
                    key = (loss/min(cut, excess), loss, slot, new)
                    if best is None or key < best:
                        best = key
        if best is None:
            raise ValueError("unreachable reading budget")
        _, _, slot, new = best
        excess -= lengths[chosen[slot]] - lengths[new]
        chosen[slot] = new
    return chosen


def select(query, groups, tokens, lengths, cosine, baseline, stop, *, bounded=True):
    """All positions refer to the caller's scoped snapshot. Never change document order."""
    scores = _values(query, groups, tokens, cosine, stop)
    if not scores:
        return list(baseline)
    if not bounded:
        return [max(group, key=scores.__getitem__) for group in groups]
    return _fit(groups, scores, lengths, sum(lengths[i] for i in baseline))


def _norm_tok(word):
    """Lightweight, zero-dep English morphological stem for passage overlap scoring."""
    if len(word) <= 3 or not word.isascii() or not word.isalpha():
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    if len(word) > 5 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 4 and word.endswith("ed"):
        return word[:-2]
    return word


def _values(query, groups, tokens, cosine, stop):
    words = [_norm_tok(w) for w in _tokens(query) if w not in stop]
    if not words or not groups:
        return {}
    keys = set(words)
    pairs = set(zip(words, words[1:]))
    clauses = [{_norm_tok(w) for w in _tokens(part)} & keys for part in _SPLIT.split(query)]
    clauses = [c for c in clauses if len(c) >= 2] or [keys]
    df = Counter()
    matches, phrases = {}, {}
    for group in groups:
        for i in group:
            seq = [_norm_tok(w) for w in tokens[i]]
            matches[i] = keys.intersection(seq)
            df.update(matches[i])
            phrases[i] = pairs.intersection(zip(seq, seq[1:]))
    weights = {w: log((len(matches)+1)/(df[w]+1)) + .25 for w in keys}
    # Iterate in query order for reproducible floating-point sums.
    ordered = list(dict.fromkeys(words))
    covered, scores = set(), {}
    for group in groups:
        if cosine is not None:
            high = max(float(cosine[i]) for i in group)
        for i in group:
            matched = matches[i]
            lexical = sum(weights[w] * (.72 if w in covered else 1)
                          for w in ordered if w in matched)
            focus = max(len(c & matched)/sqrt(len(c)) for c in clauses)
            # Reward adjacent query terms, without rewarding repeated boilerplate.
            value = lexical + 2.0*len(phrases[i]) + 1.5*focus
            value /= 1 + .18*len(tokens[i])/50
            if cosine is not None:
                value += 48*(float(cosine[i])-high)
            scores[i] = value
        covered.update(matches[max(group, key=scores.__getitem__)])
    return scores


def shortlist(query, groups, tokens, lengths, cosine, baseline, stop):
    """Keep the existing feasible answer and up to four alternatives per source."""
    if not groups:
        return [], {}
    scores = _values(query, groups, tokens, cosine, stop)
    if not scores:
        scores = {i: 0. for group in groups for i in group}
    first = _fit(groups, scores, lengths, sum(lengths[i] for i in baseline))
    # Float64 kernels may differ at the last bit for identical passages.
    scores = {i: round(score, 9) for i, score in scores.items()}
    clauses = [{_norm_tok(w) for w in _tokens(part)} - stop for part in _SPLIT.split(query)]
    clauses = [c for c in clauses if len(c) >= 2]
    output = []
    for old, group in zip(first, groups, strict=True):
        def priority(i):
            normed = {_norm_tok(w) for w in tokens[i]}
            focus = max((len(clause.intersection(normed))/sqrt(len(clause))
                         for clause in clauses), default=0.)
            return scores[i] + 3*focus
        candidates = sorted((i for i in group if i != old), key=priority, reverse=True)
        output.append([old, *candidates[:4]])
    return output, scores
