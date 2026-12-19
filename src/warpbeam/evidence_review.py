"""Local, opt-in evidence review. No model result changes an edge or a review."""
from collections import Counter, defaultdict
import math
import re

from .contracts import SourceError
from .contracts.evidence import Reference
from . import selection, projection as base, retrieval
from .store import SourceStore


def _keys(text):
    # Surface forms only. A name match is a reading lead, never identity.
    names = re.findall(r"\b[A-Z][\w-]{2,}(?:[ \t]+[A-Z][\w-]+){0,3}\b|[一-鿿]{2,8}", text)
    return {s.casefold() for s in names if len(s) <= 80 and
            (s.isupper() or " " in s or any(ch.isdigit() for ch in s) or not s.isascii())}


def _bridges(groups, bodies):
    sources = defaultdict(set)
    names = {}
    for slot, group in enumerate(groups):
        for i in group:
            names[i] = _keys(bodies[i])
            for name in names[i]:
                sources[name].add(slot)
    return {i: sorted(k for k in keys if 2 <= len(sources[k]) <= 4)[:4]
            for i, keys in names.items()}


def choose(question, groups, scores, lengths, bodies, logits=None, *, bridges=True):
    """Fuse subclause matches, shared names and optional local pair scores."""
    clauses = [set(base._tokens(s)) for s in selection._SPLIT.split(question)]
    clauses = [c for c in clauses if len(c) >= 3]
    shared = _bridges(groups, bodies) if bridges else {}
    values = {}
    covered = set()
    for group in groups:
        terms = {}
        for i in group:
            terms[i] = set(base._tokens(bodies[i]))
            focus = max((len((terms[i] & clause) - covered)/math.sqrt(len(clause))
                         for clause in clauses), default=0.)
            value = scores[i] + 2*focus + 1.5*min(len(shared.get(i, ())), 2)
            if logits is not None:
                value += 1.8*logits[i]
            values[i] = value
        covered.update(terms[max(group, key=values.__getitem__)])
    budget = sum(lengths[g[0]] for g in groups)
    selected = selection._fit(groups, values, lengths, budget)
    # Report only bridges that occur at both returned ends.
    confirmed = _bridges([[i] for i in selected], bodies) if bridges else {}
    return selected, confirmed


def refine(question, groups, tokens, lengths, cosine, baseline, stop, chunks, reranker, flexible):
    options, scores = selection.shortlist(question, groups, tokens, lengths, cosine, baseline, stop)
    ids = [i for g in options for i in g]
    bodies = {i:chunks[i][2] for i in ids}
    logits = None
    if reranker is not None and ids:
        try:
            pairs = [(question, bodies[i]) for i in ids]
            raw = list(reranker.encode(pairs, role="pairs"))
            if len(raw) != len(ids) or any(type(v) not in (int, float) or not math.isfinite(v)
                                           or abs(v) > 1e6 for v in raw):
                raise ValueError
            logits = dict(zip(ids, raw, strict=True))
        except Exception:
            raise SourceError("invalid_reranker") from None
    if flexible:
        cos_max = max((float(cosine[i]) for i in ids), default=0.) if cosine is not None and ids else 0.
        values = {}
        for i in ids:
            val = scores[i]
            if cosine is not None:
                val += 15.0 * (float(cosine[i]) - cos_max)
            if logits is not None:
                val += 1.8 * logits[i]
            values[i] = val
        selected = allocate(options, values, lengths, tokens=tokens, query=question, stop=stop)
        # Multiple excerpts in one document cannot corroborate each other.
        by_doc = defaultdict(list)
        for i in selected:
            by_doc[chunks[i][0]].append(i)
        return selected, _bridges(by_doc.values(), bodies)
    return choose(question, options, scores, lengths, bodies, logits)


def verdict(rows, *, support_threshold=.8, counter_threshold=.8, margin=0., calibrated=False):
    """Each row contains probabilities of contradiction, entailment and neutrality."""
    if calibrated:
        support_threshold, counter_threshold, margin = .28, .92, .15
    candidates = {}
    for i, row in enumerate(rows):
        if (not isinstance(row, (list, tuple)) or len(row) != 3 or
                any(type(p) not in (int, float) or not 0 <= p <= 1 for p in row)
                or abs(sum(row)-1.) > .0001):
            raise SourceError("invalid_verifier")
        p_con, p_sup = row[0], row[1]
        if p_con >= counter_threshold and p_con >= p_sup + margin:
            if "counterevidence" not in candidates or p_con > candidates["counterevidence"][0]:
                candidates["counterevidence"] = (p_con, i)
        if p_sup >= support_threshold and p_sup >= p_con + (margin if calibrated else 0.):
            if "support" not in candidates or p_sup > candidates["support"][0]:
                candidates["support"] = (p_sup, i)
    if len(candidates) != 1:
        return "insufficient_evidence", None, "conflicting" if candidates else "weak"
    label, (_, i) = next(iter(candidates.items()))
    return label, i, "needs_review"


def assess(home, token, claim, refs, verifier, *, context_window=False,
           support_threshold=.8, counter_threshold=.8, margin=0., calibrated=False):
    """Authorize the whole batch before exposing a single passage to trusted code."""
    if (not isinstance(claim, str) or not claim.strip() or len(claim) > 4096 or
            not isinstance(refs, (tuple, list)) or not 1 <= len(refs) <= 3 or
            any(not isinstance(r, str) for r in refs) or len(set(refs)) != len(refs) or
            type(context_window) is not bool or type(calibrated) is not bool):
        raise SourceError("invalid_arguments")
    store = SourceStore(home, readonly=True)
    refs = tuple(refs)

    def snapshot():
        with store.connect() as db:
            domain = base._authorize(db, token)
            bodies = []
            windows = []
            for ref in refs:
                parsed = Reference.parse(ref)
                if parsed.domain != domain or not db.execute(
                        "SELECT 1 FROM heads WHERE source_id=? AND doc_id=?", (domain, parsed.doc_id)).fetchone():
                    raise SourceError("denied")
                item = retrieval._resolve(db, ref, domain, "assess")
                if item["status"] != "ok":
                    raise SourceError("stale")
                text = item["text"]
                bodies.append(text)
                if context_window:
                    siblings = db.execute(
                        "SELECT ordinal, chunk_id, body FROM passages WHERE domain=? AND doc_id=? AND revision=? ORDER BY ordinal",
                        (domain, parsed.doc_id, parsed.revision),
                    ).fetchall()
                    pos = next((k for k, (_, cid, _) in enumerate(siblings) if cid == parsed.chunk_id), None)
                    prev_t = siblings[pos - 1][2] + " " + text if (pos is not None and pos > 0) else text
                    next_t = text + " " + siblings[pos + 1][2] if (pos is not None and pos + 1 < len(siblings)) else text
                    windows.append((text, prev_t, next_t))
            return bodies, windows

    texts, windows = snapshot()
    try:
        if context_window:
            flat_pairs = [(variant, claim) for triple in windows for variant in triple]
            flat_rows = list(verifier(flat_pairs))
            if len(flat_rows) != len(flat_pairs):
                raise ValueError
            rows = []
            for k in range(len(refs)):
                b0, p0, n0 = flat_rows[3*k], flat_rows[3*k + 1], flat_rows[3*k + 2]
                for r in (b0, p0, n0):
                    if (not isinstance(r, (list, tuple)) or len(r) != 3 or
                            any(type(v) not in (int, float) or not 0 <= v <= 1 for v in r)
                            or abs(sum(r)-1.) > .0001):
                        raise ValueError
                avg = [round((b0[m] + p0[m] + n0[m]) / 3., 6) for m in range(3)]
                avg[2] = max(0., min(1., 1. - avg[0] - avg[1]))
                rows.append(avg)
        else:
            rows = list(verifier([(s, claim) for s in texts]))
            if len(rows) != len(refs):
                raise ValueError
        label, index, reason = verdict(
            rows,
            support_threshold=support_threshold,
            counter_threshold=counter_threshold,
            margin=margin,
            calibrated=calibrated,
        )
    except Exception:
        raise SourceError("invalid_verifier") from None
    if snapshot()[0] != texts:
        raise SourceError("conflict")
    return dict(schema="assessment/1", status="unverified_candidate", signal=label, reason=reason,
                ref=refs[index] if index is not None else None)


def allocate(groups, values, lengths, *, tokens=None, query=None, stop=None,
             second_penalty=2.0, rank_penalty=.25, overlap_penalty=2.0, coverage_weight=3.0):
    """Explore a second passage from one source in exchange for a lower-ranked source."""
    budget = sum(lengths[g[0]] for g in groups)
    slots = len(groups)
    if tokens is None or query is None:
        def solve_basic(price):
            options = []
            for j, group in enumerate(groups):
                points = sorted(((values[i]-price*lengths[i], i) for i in group), reverse=True)
                for n, (score, i) in enumerate(points[:2]):
                    options.append((score-5*n-.4*j, -j, i))
            return [i for _, _, i in sorted(options, reverse=True)[:slots]]
        solve = solve_basic
    else:
        stop_set = stop or set()
        qset = {w for w in base._tokens(query) if w not in stop_set}
        all_ids = [i for g in groups for i in g]
        doc_of = {i: j for j, g in enumerate(groups) for i in g}
        tok_sets = {i: set(tokens[i]) for i in all_ids}
        shingles = {i: set(zip(tokens[i], tokens[i][1:], tokens[i][2:])) for i in all_ids}
        df = Counter()
        for i in all_ids:
            df.update(qset & tok_sets[i])
        n_c = len(all_ids) + 1
        idf = {w: math.log(n_c / (df[w] + 1)) + .25 for w in qset}
        idf_sum = sum(idf.values()) or 1.0

        def solve_cov(price):
            chosen = []
            used = Counter()
            covered = set()
            chosen_sh = defaultdict(list)
            rem = list(all_ids)
            while rem and len(chosen) < slots:
                best_k = None
                best_i = None
                for i in rem:
                    j = doc_of[i]
                    if used[j] >= 2:
                        continue
                    uncov = (qset & tok_sets[i]) - covered
                    cov = coverage_weight * (sum(idf[w] for w in uncov) / idf_sum) if uncov else 0.
                    ov = 0.
                    if overlap_penalty and chosen_sh[j]:
                        si = shingles[i]
                        for prev_s in chosen_sh[j]:
                            sz = min(len(si), len(prev_s))
                            if sz:
                                ov = max(ov, len(si & prev_s) / sz)
                    sc = values[i] + cov - rank_penalty*j - second_penalty*used[j] - overlap_penalty*ov - price*lengths[i]
                    key = (sc, -j, -i)
                    if best_k is None or key > best_k:
                        best_k, best_i = key, i
                if best_i is None:
                    break
                chosen.append(best_i)
                rem.remove(best_i)
                used[doc_of[best_i]] += 1
                covered.update(qset & tok_sets[best_i])
                chosen_sh[doc_of[best_i]].append(shingles[best_i])
            return chosen
        solve = solve_cov

    low, high = 0., 1.
    capped = lambda rows: sum(lengths[i] for i in rows) <= budget
    answer = solve(0.)
    if capped(answer):
        return answer
    while not capped(solve(high)):
        high *= 2.
        if high > 1e10:
            return [g[0] for g in groups]
    answer = solve(high)
    for _ in range(16):
        price = (low+high)/2
        proposal = solve(price)
        if capped(proposal):
            high, answer = price, proposal
        else:
            low = price
    return answer
