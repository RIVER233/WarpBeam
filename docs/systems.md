# How WarpBeam keeps citations consistent

[Source contract](source.md) · [Access](access.md) · [Recovery tests](../tests/integration/test_systems.py) · [Run the benchmark](../scripts/systems.py)

Consider a team that revises a procedure from quarterly to monthly checks.
An imported revision must replace the search results, retire the old quote
and preserve independent citations in one change. A reader racing that
change should see one consistent version.

## What commits together

```mermaid
flowchart LR
    E["Trusted source event"] --> L["BEGIN IMMEDIATE"]
    L --> V{"Compare revision"}
    V -->|older| S["Reject stale"]
    V -->|same| D["Check identity and replay"]
    V -->|newer| X["Remove prior projection"]
    X --> H["Replace head or keep tombstone"]
    H -->|indexed upsert| F["FTS5 passages and ordered digest"]
    F --> R["Optional rowid range"]
    R --> C["Commit"]
    H -->|withdraw or raw apply| C
    C --> Q["Next reader snapshot"]
```

SQLite supplies locking, journaling, primary keys and FTS5. WarpBeam
defines the event order, replay rules, text extraction, visibility,
passage identity and which report statements must be reviewed.

| Structure | Purpose |
| --- | --- |
| `heads(source_id, doc_id)` | Current event, revision watermark and live payload. A withdrawal keeps the watermark. |
| `indexed(domain, doc_id)` | Indexed revision and SHA-256 of the ordered passage identifiers. Raw-only heads have no entry. |
| `passages` | FTS5 tokens and unindexed metadata, ordinal and body. A passage digest binds its page, ordinal and text. |
| `passage_ranges(domain, doc_id)` | Optional revision and inclusive physical rowid bounds. Stored only when insertion assigned consecutive IDs. |
| `temp.permitted`, scoped `heads` and `temp.scoped` | Per-connection allowlist, visible heads and a private FTS5 corpus for authorized BM25. |

An identical replay can promote an existing raw head into the index. A
conflicting event at the same revision is rejected. A higher revision with
identical text still invalidates the former reference. The caller keeps
the report dependency mapping. A check computes impact on demand within
one read transaction. It does not update every dependent report at write time.

## Why rc13 changes the access path

The previous insert removed any matching old FTS rows even for a brand
new document. The document ID column in FTS5 is unindexed. Scanning the
growing projection for each new key caused quadratic work during initial
load. The writer already holds the lock and has looked up the head by
primary key. With no previous head it can skip that delete.

For replacements and restricted lexical searches, the new range gives a
short list of rows to check. Verify domain, document and revision, then
recompute the ordered chunk identifier digest before using the range to
delete or rank. A missing, partial or mismatched range falls back to the
original scan. Rebuilding a scoped corpus discards any partially copied
tokens before fallback. Resolving a single quote still checks its logical
key and text digest. Physical IDs never enter `wb1` references.

Old homes remain readable. Opening them for reads writes no migration.
Only newly indexed documents acquire ranges, so mixed collections may
still take the scan path. Stop old writers and back up your entire home
before upgrading. See [upgrade and rollback](compatibility.md#upgrading-a-local-home).

For a restricted reader the engine uses the permitted IDs to probe both
primary keys before hashing the snapshot and collecting tokens. A domain
filter alone would still let invisible text change global BM25 statistics.
The temporary FTS table costs time and memory proportional to the visible
corpus. The ordered join may use temporary sort space. Full-domain searches
and snapshot hashing remain expensive. Hybrid candidate enumeration and
multi-passage pagination can still scan broadly.

A local `EXPLAIN QUERY PLAN` sample (SQLite 3.45.1, one permitted document
out of 1,000) showed these operations on the scoped copy query, abbreviated
to omit the view and allowlist lookups. Plans may vary by SQLite version.

```text
SEARCH i USING INDEX sqlite_autoindex_indexed_1 (domain=? AND doc_id=?)
SEARCH h USING INDEX sqlite_autoindex_heads_1 (source_id=? AND doc_id=?)
SEARCH r USING PRIMARY KEY (domain=? AND doc_id=?) LEFT-JOIN
SCAN p VIRTUAL TABLE INDEX 0:>< LEFT-JOIN
USE TEMP B-TREE FOR ORDER BY
```

## Reproduce the measurements

From a trusted checkout with Python 3.11–3.13 and SQLite FTS5, run

```sh
python3 -B scripts/systems.py --sizes 1000 10000 100000 > candidate.json
```

The default run uses 1,000 documents. For comparison, use the same script
against a separate rc12 environment or a verified rc12 wheel.

```sh
PYTHONPATH="$RC12_WHEEL" python3 -B scripts/systems.py --installed --sizes 1000 10000 > baseline.json
```

Check the recorded version and compare `read_sha256` at each shared size.
It covers a representative full response in each scope including snapshot,
score, reference and text. Every timed search also checks its expected
reference. The [rc12 samples](benchmarks/rc12.json) and
[rc13 samples](benchmarks/rc13.json) were collected locally under Linux
on WSL, Core i7-14700F, CPython 3.12.3, SQLite 3.45.1, default journaling.
Shared sizes matched. Each corpus has one short fictional procedure per
document. Queries use unique identifiers near the end of the corpus.

| Documents | Version | Load docs/s | Database bytes | Search 128 p50 / p95 / p99 ms | Domain p50 ms | Replace p50 ms |
| ---: | --- | ---: | ---: | --- | ---: | ---: |
| 1,000 | rc12 | 6,444 | 954,368 | 1.86 / 2.17 / 2.64 | 3.15 | 2.44 |
| 1,000 | rc13 | 17,290 | 987,136 | 1.68 / 2.71 / 3.02 | 3.24 | 2.33 |
| 10,000 | rc12 | 804 | 9,043,968 | 12.16 / 16.93 / 19.82 | 35.85 | 4.97 |
| 10,000 | rc13 | 19,392 | 9,379,840 | 1.57 / 2.39 / 2.54 | 33.50 | 2.59 |
| 100,000 | rc13 | 17,406 | 94,171,136 | 1.85 / 4.46 / 5.40 | 407.15 | 3.14 |

The 1,000-document tail latency and domain median increased in this run.
The 10,000-document file grew by about 3.7%. The previous version was
only measured through 10,000 because of its initial load cost.

| Documents | Version | Search 8 | Audit 1 | Audit 8 | Audit 32 | Audit 64 | Recheck 64 affected claims |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | rc12 | 1.63 | 1.16 | 2.51 | 7.09 | 13.05 | 1.29 |
| 1,000 | rc13 | 0.78 | 0.70 | 0.85 | 1.38 | 2.08 | 0.86 |
| 10,000 | rc12 | 14.58 | 7.41 | 23.76 | 79.18 | 151.55 | 8.48 |
| 10,000 | rc13 | 0.75 | 0.66 | 0.84 | 1.30 | 2.04 | 0.86 |
| 100,000 | rc13 | 0.76 | 0.81 | 1.01 | 1.54 | 2.28 | 1.01 |

All entries in the second table are median milliseconds. Search 8 and
Search 128 name document allowlist sizes. Audits check distinct citations
within the 128 grant. Claim tests hold two references and 64 statements
fixed, varying the affected subset across 1, 8, 32 and 64. They test direct
dependencies only. The raw samples include every case.

- Loading uses the internal writer with 250 events per transaction,
  including event construction, hashing, extraction, indexing and commit.
  It excludes external file reads and process startup. Replacement uses
  the single-document ingest API with on-disk input and a separate commit.
- Each operation gets one warm-up. Timed samples include connection setup
  and correctness checks. Nearest-rank percentiles use 100 search samples
  at width 128. Other medians use five domain searches, eleven replacements
  or ten samples per condition. One load per size. No cold-cache guarantee.
- These are single-machine observations. Different hardware, long PDFs,
  frequent terms and shared workloads can change the results substantially.
  The benchmark measures storage and retrieval mechanics. Discovery quality
  requires an independent labeled workload.

## Concurrency and failure probes

The script also runs 25 updates with one reader and 25 with four readers,
using independent connections and a barrier before each update. Each read
checks old, proposed and unaffected references together. Exactly one of
the first two must be stale. The control must remain current. On rc13,
124 reads observed the before state and one the after state. All 50
post-commit checks observed the new revision. This schedule validates
observed outcomes only. It cannot cover every thread interleaving.

Run the focused recovery suite on Linux with

```sh
PYTHONPATH=src python3 -B -m unittest discover -s tests/integration -p test_systems.py -v
```

| Fault or race | Expected observable result |
| --- | --- |
| Two managers update the same base revision | One winner and one conflict. The winning text resolves. |
| Worker exits after clearing FTS or after indexing before commit | Reopen into the old state. The extra dirty rows are absent. |
| Worker exits after commit before acknowledgement | New state survives. An identical retry is a duplicate. |
| Page limit forces SQLite FULL during replacement | Old index and head survive. A fresh retry can commit. |
| Missing or incorrect physical hints | Same scoped ranking and references. Unrelated passages survive replacement. |

The recovery checks include database integrity and FTS integrity commands.
These tests terminate a worker process and impose a database page budget.
They do not simulate a power failure, damaged media or a full host filesystem.
