# 003 · Rebuild the benchmark independently

A user can ingest revisions while running the demo. Scoring the current home
would make a withdrawn passage look like a retrieval miss. The wheel therefore
ships fictional inputs and explicit quotes in fixture.json. Every evaluation
builds a temporary lab, including a withdrawal. An invalid or ambiguous quote
aborts with its case ID. An empty gold array explicitly marks an unanswerable.
Each hit must resolve on the measured snapshot.

```mermaid
flowchart LR
  F[Fixture] --> D[Staged demo] -->|exclusive link| H[User home]
  F --> T[Temporary store] --> A[Validate anchors]
  A --> Q[Search top 20] --> R[Resolve each hit] --> M[Score ranks]
  A -->|invalid| X[Abort]
  R -->|stale| X
```

Within the single lab domain a chunk key is a document and chunk digest.
Documents retain first occurrence order within the retrieved 20 chunks.
Macro averages use answerable questions only. Recall divides distinct hits
by gold count, MRR uses the first relevant rank through 20, nDCG uses binary
gain with log2(rank + 1) discount. Any result on an unanswerable counts as
a false hit. No answer confidence is calibrated.

Timing covers one local search per query including opening the database.
Percentiles use nearest rank. Build time includes object staging. Index bytes
count SQLite dbstat pages for passages and indexed, excluding source storage.
Timings on this tiny development set are diagnostics only. No held-out set,
real model quality, scale measurements or external review are claimed.
