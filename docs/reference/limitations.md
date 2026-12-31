# Limitations

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

See [current MCP scope](../../SUPPORT.md) and [library management](../guides/library.md). Scope labels are heuristic. A path can suggest a question, never establish causal or scientific truth.

## 0.4.0 · 适用范围

The released text core targets one trusted workstation. The v0.3.0 inventory returns at most 50 documents per query without a continuation. Version 0.3.1 adds [pinned pagination](../capabilities.md#inventory-a-library). A report check covers up to 64 references and 64 claims per request. Separate batches can see different revisions. Reconcile withdrawals and review decisions after restoring a backup.

文本核心面向单台可信工作站。0.3.0 正式版单次最多列出 50 篇文档，0.3.1 可[分页盘点](../capabilities.zh-CN.md#分页盘点文档)。报告审计每批最多 64 条引用、64 个判断，跨批可能观察到不同版次。恢复后须核对快照之后的撤回和裁决。图谱和 OCR 需要相应授权或依赖。

## 1. Storage and concurrency

- **Single-writer SQLite:** All writes serialize via `BEGIN IMMEDIATE` on one local SQLite file (`sources.sqlite`). Suitable for single-user local corpora and modest concurrent agent traffic, not distributed multi-node write throughput.
- **Logical withdrawal, not forensic erasure:** `withdraw` clears the current payload and indexed passages and records a tombstone to block retrieval and late upserts. Unvacuumed SQLite pages, backups, and external `objects/` directories may still retain prior bytes.
- **Hard-link requirement for `demo`:** `warpbeam demo` publishes the staged SQLite file with `os.link()` to avoid clobbering a concurrent writer. Filesystems without hard-link support cannot run `warpbeam demo` directly (use `warpbeam demo --walkthrough` or `warpbeam ingest` instead).

## 2. Retrieval and indexing

- **Per-domain & restricted BM25 isolation:** Unrestricted domain reads query dedicated per-domain FTS5 tables (`fts_d_*`) with zero copy and zero cross-domain IDF bleed, while restricted document-allowlist grants build a connection-local `temp.scoped` FTS5 table (reused within a persistent session while `PRAGMA data_version` is unchanged). See [rc2-storage.json](../benchmarks/rc2-storage.json) and [acl-isolation.json](../benchmarks/acl-isolation.json).
- **Snapshot computation cost:** A cold connection computes `snapshot_id` by hashing ordered live metadata rows in the visible scope (`94.78 ms` measured at 100k synthetic docs in [mcp-wal-recall.json](../benchmarks/mcp-wal-recall.json)) to preserve byte-identical `agent/1` contracts; persistent `Service` connections cache the verified digest across unchanged `PRAGMA data_version`.
- **CJK & lexical boundaries:** Core `agent/1` `lexical` mode preserves exact contiguous Han character order (frozen contract). Higher-level document/passage retrieval (`search_documents`, `search_passages`, `investigate`) uses zero-dependency CJK 2-grams and SQLite `porter` stemming without external tokenizers.
- **Sliding-window passage splitting:** Long prose paragraphs (> 1,000 chars) split into `≤ 1,000`-char chunks with up to 128-character word-boundary overlap so boundary-crossing phrases remain searchable while short paragraphs (`≤ 1,000` chars) keep unchanged `chunk_id` digests.
- **References cutoff heuristic:** A standalone `References` or `参考文献` heading truncates the remainder of a document during extraction; appendices placed after references are omitted.
- **PDF limits:** Optional `pypdf==7.0.1` extracts embedded text layers only. Scanned PDFs (no OCR), complex multi-column reading order, tables, figures, and malformed glyph maps are unsupported or rejected by quality checks.
- **Canonical text & `anchor/1` boundaries (0.4.0):** Legacy libraries indexed before `text/1` remain readable via `wb1:` passages, while `read_continuous`, `locate_evidence`, and `resolve_anchor` report `unmapped` without backfill. An `anchor/1` covers up to 4,096 Unicode code points within a single normalized source block (never across block boundaries, synthetic separators, or missing PDF pages) and verifies literal text only—not table headers, units, or images. Storing normalized `text_blocks` and `window_spans` alongside `heads`, `passages`, and FTS5 increases database size and write work; pooled reader connections cache at most one verified normalized document per connection/grant. `report/2` transitive `depends_on` chains still share the 64-item and 64-claim limit per request.

## 3. Experimental ranking and benchmark scope

- **Synthetic vector fixture only:** Built-in `semantic` and `h0`–`h3` modes use a small hand-authored alias vocabulary and 512-dimension feature hashing (`fixture-concepts/1`). They verify ranking fusion, caching, and fallback semantics offline and do **not** represent real neural embedding quality.
- **Benchmark scope.** The [RFC replay](../benchmarks/0.3.0.md) measures candidate retrieval on English technical standards. The [historical edition test](../history/benchmark.md) used 13 documents. Neither measures human review accuracy, Chinese paper retrieval or multi-column PDF quality.

## 4. Interfaces, security, and deferred capabilities

- **Graph boundary.** The HTTP compatibility probe `explore` returns `501 unsupported` and is absent from MCP discovery. A graph-enabled reader can use `preview_relations` and `evidence_paths`. Review both passages before adopting a link.
- **Source identity.** Existing ingestion checks bytes and revisions. It cannot determine whether an attachment belongs to a catalog entry. [Owner import review (中文)](../research/import-owner.zh-CN.md) adds conservative header checks on copies. The [experimental journal](../research/hypotheses.zh-CN.md) tracks predictions and tests. [Report checks](../guides/reports.md) require a caller-supplied map of statements to citations. Neither validates the meaning of a claim automatically.
- **Single-user loopback only:** `warpbeam serve` binds to `127.0.0.1` without TLS, handles one request at a time, and assumes the owner shell and database directory remain outside any untrusted agent's access.
- **Platform verification:** Automated matrix verification currently covers Linux (`Python 3.11–3.13`). The [desktop checks](../guides/desktop.md) also cover Windows Python 3.12 basic. Native macOS and full client application coverage remain unverified.

## Edition selection

[Edition review](../guides/editions.md) assumes owner-provided dates and scopes,
uses the last selection and compares up to 2,048 passages per edition.
Segmentation, headings and wording can change independently. Inspect both
sources before acting. An old citation stays stale even when text matches.
