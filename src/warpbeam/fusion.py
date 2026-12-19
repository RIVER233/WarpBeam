"""Diversify already authorized chunk candidates. No database access or model calls."""
from collections import Counter, defaultdict
import math


def fuse_blocks(lexical, dense, documents, shingles, *, limit=10, diversify=True,
                query_terms=None, block_tokens=None, raw_tokens=None, raw_seqs=None, clauses=None):
    """Both inputs are descending (row index, score) pairs for the same visible snapshot."""
    scores = defaultdict(float)
    for stream, weight in ((lexical, .36), (dense, .64)):
        if not stream:
            continue
        high, low = stream[0][1], stream[-1][1]
        for i, score in stream:
            scores[i] += weight * ((score-low)/(high-low) if high > low else 1.)

    use_cov = bool(diversify and query_terms and block_tokens is not None)
    qset = set(query_terms) if use_cov else set()
    idf, idf_sum = {}, 1.0
    if use_cov and qset and scores:
        df = Counter()
        for i in scores:
            df.update(qset & block_tokens[i])
        n_pool = len(scores) + 1
        idf = {w: math.log(n_pool / (df[w] + 1)) + .25 for w in qset}
        idf_sum = sum(idf.values()) or 1.0
        q_pairs = set(zip(query_terms, query_terms[1:]))
        active_clauses = [c for c in (clauses or ()) if len(c) >= 2] or ([qset] if qset else [])
        for i in scores:
            rtoks = raw_tokens[i] if raw_tokens is not None else block_tokens[i]
            if q_pairs and raw_seqs is not None:
                seq = raw_seqs[i]
                scores[i] += .25 * (len(q_pairs & set(zip(seq, seq[1:]))) / len(q_pairs))
            rm = qset & rtoks
            if rm:
                scores[i] += .30 * (sum(idf[w] for w in rm) / idf_sum)
            if active_clauses:
                cf = max(len(c & rtoks) / math.sqrt(len(c)) for c in active_clauses)
                scores[i] += .12 * cf

    chosen = []
    used = Counter()
    overlap = defaultdict(float)
    covered = set()
    doc_pen = .12 if use_cov else .16
    while scores and len(chosen) < limit:
        def priority(i):
            penalty = doc_pen*used[documents[i]] + .65*overlap[i] if diversify else 0.
            cov = 0.
            if use_cov and qset:
                uncov = (qset & block_tokens[i]) - covered
                if uncov:
                    cov = .40 * (sum(idf[w] for w in uncov) / idf_sum)
            return scores[i] + cov - penalty, -i

        pick = max(scores, key=priority)
        chosen.append(pick)
        del scores[pick]
        used[documents[pick]] += 1
        if use_cov:
            covered.update(qset & block_tokens[pick])
        if diversify:
            for i in scores:
                if documents[i] == documents[pick]:
                    size = min(len(shingles[i]), len(shingles[pick]))
                    if size:
                        overlap[i] = max(overlap[i], len(shingles[i] & shingles[pick])/size)
    return chosen
