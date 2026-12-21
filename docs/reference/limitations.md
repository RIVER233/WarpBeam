# Limitations

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

See [current MCP scope](../../SUPPORT.md) and [library management](../guides/library.md). Scope labels are heuristic. A path can suggest a question, never establish causal or scientific truth.

## Historical 0.1 scope

WarpBeam `0.1` prioritizes **verifiable correctness, zero runtime dependencies, and fail-closed provenance** over scale or broad feature coverage. Keep these boundaries in mind before deploying it:

## 1. Storage and concurrency

- **Single-writer SQLite:** All writes serialize via `BEGIN IMMEDIATE` on one local SQLite file (`sources.sqlite`). Suitable for single-user local corpora and modest concurrent agent traffic, not distributed multi-node write throughput.
- **Logical withdrawal, not forensic erasure:** `withdraw` clears the current payload and indexed passages and records a tombstone to block retrieval and late upserts. Unvacuumed SQLite pages, backups, and external `objects/` directories may still retain prior bytes.
- **Hard-link requirement for `demo`:** `warpbeam demo` publishes the staged SQLite file with `os.link()` to avoid clobbering a concurrent writer. Filesystems without hard-link support cannot run `warpbeam demo` directly (use `warpbeam demo --walkthrough` or `warpbeam ingest` instead).

## 2. Retrieval and indexing

- **Per-domain BM25 isolation cost ($O(N_{\text{domain}})$):** Domain-scoped lexical searches build a connection-local `temp.scoped` FTS5 table over live permitted rows so unauthorized domains never affect BM25 IDF statistics. The [systems benchmark](systems.md) measures up to 100,000 short documents. Full-domain queries still rebuild the visible corpus.
- **Snapshot computation cost:** Each read computes `snapshot_id` by hashing ordered live metadata rows in the visible scope.
- **CJK tokenization:** Contiguous Han character runs are indexed as exact-order FTS5 character phrases (zero third-party tokenizer dependency). Queries require exact adjacency within a contiguous Han run (space-separate multi-word concepts when needed). No stemming or synonym expansion is enabled in default lexical mode.
- **Fixed passage splitting:** Paragraphs split into page-local passages up to 1,000 characters without overlap; queries spanning a passage boundary may miss.
- **References cutoff heuristic:** A standalone `References` or `参考文献` heading truncates the remainder of a document during extraction; appendices placed after references are omitted.
- **PDF limits:** Optional `pypdf==7.0.1` extracts embedded text layers only. Scanned PDFs (no OCR), complex multi-column reading order, tables, figures, and malformed glyph maps are unsupported or rejected by quality checks.

## 3. Experimental ranking and benchmark scope

- **Synthetic vector fixture only:** Built-in `semantic` and `h0`–`h3` modes use a small hand-authored alias vocabulary and 512-dimension feature hashing (`fixture-concepts/1`). They verify ranking fusion, caching, and fallback semantics offline and do **not** represent real neural embedding quality.
- **Small synthetic retrieval fixture:** `warpbeam evaluate` runs 9 answerable and 3 unanswerable fictional cases for lexical/hybrid retrieval regression checks. Deterministic cross-edition tracking is evaluated separately on 13 disjoint public RFCs and arXiv preprints in [docs/benchmark.md](../history/benchmark.md); human blind-review studies and multi-column PDF retrieval benchmarks remain for `0.2`.

## 4. Interfaces, security, and deferred capabilities

- **Graph boundary.** The `agent/1` probe `explore` returns `501 unsupported`. The [graph/1 experiment (中文)](../research/graph-v1.zh-CN.md) runs separately in local Python.
- **Source identity.** Existing ingestion checks bytes and revisions. It cannot determine whether an attachment belongs to a catalog entry. [Owner import review (中文)](../research/import-owner.zh-CN.md) adds conservative header checks on copies. The [experimental journal](../research/hypotheses.zh-CN.md) tracks predictions and tests. [Report checks](../guides/reports.md) require a caller-supplied map of statements to citations. Neither validates the meaning of a claim automatically.
- **Single-user loopback only:** `warpbeam serve` binds to `127.0.0.1` without TLS, handles one request at a time, and assumes the owner shell and database directory remain outside any untrusted agent's access.
- **Platform verification:** Automated matrix verification currently covers Linux (`Python 3.11–3.13`). The [desktop checks](../guides/desktop.md) also cover Windows Python 3.12 basic. Native macOS and full client application coverage remain unverified.

## Edition selection

[Edition review](../guides/editions.md) assumes owner-provided dates and scopes,
uses the last selection and compares up to 2,048 passages per edition.
Segmentation, headings and wording can change independently. Inspect both
sources before acting. An old citation stays stale even when text matches.
