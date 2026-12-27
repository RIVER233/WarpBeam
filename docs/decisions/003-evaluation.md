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

## Planned counterexample: identical first pages

A top-three miss alone cannot establish that a source is absent, out of
scope or withdrawn. In a temporary SDK run on `83dee1b`, two short retellings
and an internal note filled all three slots in each case below. The test
owner knew the source state. A scoped reader must not learn hidden state
from counts, errors or explanations.

| Owner setup | Check under the reader's current grant |
| --- | --- |
| Original ranks below the cutoff | A targeted query with a known source term finds the original. Resolve its current passage. |
| Allowlist excludes the original | The same query returns no original. An independently authorized reader can still resolve it. |
| Original withdrawn | The query returns no original. The previously authorized reader's old reference is stale. An unrelated valid reference still resolves. |

Two unrelated short texts also displaced the original. Longer retellings
did not in this fixture. Keep both controls. Record ranks separately from
access and resolution checks. Do not require a fixed ranking, infer
independent support from hit counts or change the default ranking on
this evidence. The [discovery plan](008-discovery.md#进入下一阶段的条件)
covers the follow-up with held-out queries.
