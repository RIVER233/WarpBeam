# How WarpBeam keeps citations consistent

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[简体中文](systems.zh-CN.md) · [Source contract](source.md) · [Access](access.md) · [Recovery tests](../../tests/integration/test_systems.py) · [Runner](../../scripts/reproduce.py) · [Raw samples](../benchmarks/mcp1.json)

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

## Why a physical hint can speed up a logical read

The previous insert removed any matching old FTS rows even for a brand
new document. The document ID column in FTS5 is unindexed. Scanning the
growing projection for each new key caused quadratic work during initial
load. The writer already holds the lock and has looked up the head by
primary key. With no previous head it can skip that delete.

For replacements and restricted lexical searches, the range gives a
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

Use a trusted checkout with Python 3.11–3.13 and SQLite FTS5. No network, parser account or existing library is required. The commands below use temporary homes. The first checks the public examples. The second runs a quick 1,000-document trial. The last reproduces the full workload. Redirect stdout to keep the JSON separate from progress on stderr.

```sh
python -B examples/evidence.py --check
python -B scripts/reproduce.py
python -B scripts/reproduce.py --full > results.json
```

The [recorded run](../benchmarks/mcp1.json) used `0.2.0rc1+s2.mcp1`, [runtime baseline 377a42a](https://github.com/RIVER233/WarpBeam-MCP/tree/377a42a4516b07c8910b9563a50a1822ff210ba4/src/warpbeam), on Ubuntu under WSL, Linux temporary storage, Core i7-14700F, CPython 3.12.3 and SQLite 3.45.1. The writer reported `journal_mode=delete`, `synchronous=2` and 4,096-byte pages. Use the checkout containing the runner and JSON together. The runtime stayed unchanged.

Compare `version` and `source_sha256` first. The [runner](../../scripts/reproduce.py) hashes normalized Python sources under `src/warpbeam` in path order. Check `passed` and compare `read_sha256` at each size. That digest covers one full search response for each grant width, including rank, text, reference and snapshot. All three runs agreed per size. `explain` contains the SQL and full plan. `runs` and `races` hold individual samples. Expect timer values, plans and thread schedules to vary.

## When the visible corpus grows

Each cell is the median of three independent per-run statistics, without pooling samples. All latencies are milliseconds. Only the scoped search column reports p50 / p95 / p99. The other latencies are p50.

| Documents | Load docs/s | DB bytes | Search 128 | Domain | Replace | Audit 64 | 64 affected claims |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 15,955.6 | 987,136 | 1.7416 / 2.2156 / 2.9264 | 3.6538 | 3.3035 | 2.5290 | 1.0381 |
| 10,000 | 13,432.6 | 9,379,840 | 1.8541 / 2.0204 / 2.6605 | 40.3497 | 3.9397 | 2.3990 | 0.9053 |
| 100,000 | 15,468.2 | 94,171,136 | 1.8238 / 2.2567 / 3.2047 | 400.8553 | 2.6301 | 2.2451 | 0.9877 |

The strongest signal is the cost of a wider grant. Between 1,000 and 100,000 documents the full-domain median rose from 3.65 to 400.86 ms while the 128-document median stayed under 2 ms. Check scoped-copy work and snapshot hashing before tuning the final match. These measurements do not isolate either cost. Size grants for the data a reader needs. Benchmark domain readers separately.

### What the timer includes

- **Load.** [Workload source](../../scripts/systems.py) creates one fictional paragraph per document, 250 events per transaction through `apply_locked`. One load per size includes construction, hashing, extraction, indexing and commit. It excludes reading files. File size is measured before grants and updates.
- **Search.** Use `Service.agent_call` and a unique ID near the end of the corpus. Each timed call checks the expected reference. Each round samples 100 searches with 128 permitted documents, 10 with eight and five across the whole domain. The 128 refers to accessible documents, with one hit per query.
- **Update and review.** Eleven replacements read pre-staged files and commit individually. Each audit checks 1, 8, 32 or 64 distinct references under the 128 grant. The report check fixes two references and 64 claims, varying direct dependents of a stale reference from 1 to 8, 32 and 64. Ten samples per condition.
- **Sampling.** One warm-up per timed operation after load, then nearest-rank percentiles. Timings include connection setup and in-call checks. Tail estimates have only 100 observations per round. The page cache is uncontrolled. This single-host test excludes MCP startup, parsing services, long PDFs and inference. It provides no estimate of relevance or discovery quality.

## Concurrent reads and recovery

Each of three rounds races 25 updates against one reader and 25 against four readers on independent connections in a 128-document library. A barrier starts each race. Every read checks old, proposed and control references in one audit. Exactly one of the changing references must be stale and the control must remain current.

**Observed** across 375 racing reads, 374 saw the old state and one saw the new state. All 150 additional post-commit checks saw the new state. Scheduling strongly favored the old state. This covers the observed interleavings only.

Run the [six systems tests](../../tests/integration/test_systems.py) and [three vault tests](../../tests/test_vault.py) separately on Linux to inspect failures. The runner includes both groups and records successful test names.

```sh
PYTHONPATH=src python -B -m unittest discover -s tests/integration -p test_systems.py -v
PYTHONPATH=src python -B -m unittest discover -s tests -p test_vault.py -v
```

| Injection | Observed after reopening or retry |
| --- | --- |
| `os._exit(81)` after clearing FTS, or `82` after staging the replacement and extra dirty pages before commit | Revision 1 remained searchable by `quarterly`. The prior reference resolved. No `monthly` or spill hits. |
| `os._exit(83)` after commit before acknowledgement | Only `monthly` matched the rule. The earlier reference was stale. Replaying revision 2 returned `duplicate` and revision 1 was rejected. |
| Cap `max_page_count` at the current size, then grow the document | `SQLITE_FULL` rolled back the write. The old index and head survived. A fresh revision 2 write succeeded. |
| Two managers race on `expected_revision=1` | One 200, one 409. The indexed text belonged to the winner. |
| Missing, partial or wrong ranges, reused rowids | Scoped ranks and references matched the scan. A damaged hint could not erase a neighbor. |
| Alter a snapshot, restore over an existing home, or restore into a fresh home | Digest mismatch left no destination. Overwrite was refused. A fresh restore revoked grants and left the original grant intact. The test parser secret was absent from the exported settings. |
| Rename, rescan, edit, rescan and delete the source | The move preserved identity. The edit reused a pending item until approval. The missing file left revision 2 in place. |

The exit and page-budget tests check `PRAGMA integrity_check`, the FTS5 `integrity-check` command, search results and the old citation. A worker exit and a database page limit leave power loss, storage hardware faults and actual filesystem exhaustion untested.

## Public material and comparison boundaries

[Case results](../benchmarks/evidence.json) come from [public edition excerpts](../../examples/public_editions.py), [reviewed OAuth links](../../tests/rfc_fixture.py) and a [simulated withdrawal](../../src/warpbeam/report_demo.py). The [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html) example compares eight old passages. Four changed, POST moved verbatim, the request line was outside the registered scope and two registry passages had no match in the selected excerpts. An unmatched excerpt leaves the question open. Section numbers can also trigger the numeric flag.

[rc12](../benchmarks/rc12.json) and [rc13](../benchmarks/rc13.json) are historical single-run samples. The [0.1 evaluation](../history/benchmark.md) used a separate harness. None enter this table.
