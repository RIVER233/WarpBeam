# 004 · Keep lexical as the default

Run `warpbeam evaluate --mode all` to replay six treatments on a rebuilt
copy of the same fictional collection. Each treatment starts with a cold
vector cache. The comparison pairs questions by ID and checks dataset,
snapshot, gold, version, cutoff and vector space. Rows carry ranks, scores,
usage, policy and actual mode. Timings include local encoding on cache misses.

| Mode | Lexical share | Policy |
| --- | ---: | --- |
| lexical | 1 | FTS5 only |
| semantic | 0 | Fixture vectors only |
| h0 | 0.5 | Equal shares |
| h1 | 0.2 | Fixed shares |
| h2 | 0.2 | Skip lexical without an ASCII letter or digit |
| h3 | 0.2 | Same gate, raise share to 0.8 for DOI, standard and model patterns |

Each route contributes its share divided by 60 plus the one-based rank
(`share / (60 + rank)`). Missing ranks contribute zero. Candidate depth is
max(20, requested limit). The full revisioned reference identifies a hit.
Ties use reference order. Scores have no calibrated confidence interpretation.

```mermaid
flowchart TD
  Q[Query] --> S[One SQLite read snapshot]
  S --> G{Lexical enabled?}
  G -->|yes| L[FTS5]
  S --> P[Verify current scoped passages]
  P --> V[Local vectors and cosine]
  V -->|positive scores| F[Weighted reciprocal rank fusion]
  L --> F
  V -->|provider failure| D{Interactive hybrid?}
  D -->|yes| B[Lexical with warning]
  D -->|no| X[Abort]
  F --> R[Ranked references]
```

The built-in fixture-concepts/1 encoder maps a few explicit aliases to shared
terms, hashes to 512 dimensions and uses L2 normalization. Hash collisions can
produce unrelated matches. This full scan is intended for small experiments.
The in-memory cache holds up to 512 entries keyed by model version, dimension,
role and text digest. Every search selects live candidates again, so cache
reuse cannot restore a withdrawn reference. Calls count uncached batches
(up to 64 passages or one query). Token billing is inapplicable. Local cost is
zero. Optional call budgets are per cache instance. Timeouts, exhausted budgets
and invalid batches are distinct from successful empty results. Corrupt
passages always fail verification.

## What the fixture exposed

On dev3, 9 answerable cases and 3 negatives gave the following chunk scores.
All six runs returned zero hits on the three negatives.

| Mode | Recall@10 | nDCG@10 |
| --- | ---: | ---: |
| lexical | 0.778 | 0.778 |
| semantic | 1.000 | 0.959 |
| h0, h1 | 1.000 | 1.000 |
| h2, h3 | 1.000 | 0.959 |

The hand-authored aliases recover “moisture uptake” and “抗疲劳”.
For “混凝土”, skipping FTS5 lets an English concrete passage outrank the
Chinese specimen. Recall hides this change from first to second. The test
retains the counterexample. Identifier weighting made no difference here.
The aliases directly encode fixture knowledge. Real embedding quality,
remote costs, larger corpora and calibrated thresholds remain unmeasured.
