![WarpBeam](docs/images/warpbeam.svg)

[简体中文](README.zh-CN.md) · [Setup](docs/setup.md) · [FAQ](docs/faq.md) · [Guides](docs/README.md) · [Apache-2.0](LICENSE) · [![CI](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml)

# Which claims need review when a source changes?

An engineer measures **4 ms** of latency. The limit is **5 ms**, so the report says the test passed. The next edition lowers the limit to **3 ms**. Which parts of the report can you still cite?

**WarpBeam is a local SQLite evidence database for people and AI agents.** It links claims to exact passages in a specific revision. When a source changes or is withdrawn, WarpBeam follows the dependencies you recorded and shows each reader which claims need review.

[Try the offline demo](#try-the-offline-demo) · [Connect via MCP](docs/setup.md) · [Glama](https://glama.ai/mcp/servers/RIVER233/WarpBeam) · [Python SDK](docs/reference/sdk.md) · [Evidence notebooks](docs/guides/agent-memory.md) · [Feedback](https://github.com/RIVER233/WarpBeam/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/review.svg">
  <img alt="A changed limit affects the conclusion while the observation and objection retain their evidence" src="docs/images/review.svg">
</picture>

**The old limit and the verdict need review.** The measurement still resolves to its source. The reviewer's objection about running the test only once keeps its own citation. A current citation establishes that the source still resolves. Calculations and applicability still need a separate check.

[Run the full revision example](examples/agent_memory.py) · [Recheck on another host](examples/portable_asset.py) · [Compare paper editions](examples/evidence.py)

## Try the offline demo

**Release candidate 0.3.0rc2** · See [upgrade and rollback](docs/guides/upgrade-0.3.md) for the unpublished build and optional management 0.8.0rc2. The command below installs the published 0.2.0 demo.

Install the released text core in a fresh Python 3.11–3.13 virtual environment with SQLite FTS5. It has no third-party runtime dependencies. After the download, the demo runs offline with synthetic data in a temporary library. No model, account or personal documents are required.

```sh
python -m pip install "https://github.com/RIVER233/WarpBeam/releases/download/v0.2.0/warpbeam-0.2.0-py3-none-any.whl#sha256=880cf53c5622f1c91cf50b741f49b91dcd5a5bbb88d69de67b586976b3ea617e"
warpbeam --pretty demo --report
```

Look for `withdraw_south`. With the South Plaza survey withdrawn, `south` and the two-plaza comparison `both` appear in the review list. The North Plaza observation stays current. Restoring identical text leaves the old citations stale until you cite the new revision.

### Organize research files

Load [warpbeam-organize](skills/warpbeam-organize/SKILL.md) from this checkout in a compatible client. Try “Preview the bound inbox by project and flag missing files and duplicates. Keep the originals in place.” The skill grants no access. [See the import and follow-up example](docs/guides/library.md#organize-by-project) for staging scope and per-item approval.

### Optional graph skill

[Connect a WarpBeam MCP reader](docs/setup.md) with graph access first. In a project that supports Agent Skills, install the [graph skill](skills/warpbeam-canvas/SKILL.md) listed on [skills.sh](https://www.skills.sh/river233/warpbeam/warpbeam-canvas).

```sh
npx skills add RIVER233/WarpBeam --skill warpbeam-canvas
```

The skill grants no document access. Try asking your agent to draw a graph from a citation, use dotted lines for unreviewed leads and quote both ends of the second link.

---

## Core engineering guarantees

| Guarantee | Mechanism |
| --- | --- |
| **Revision-pinned citations (`wb1:`)** | Every reference binds `domain + doc_id + revision + sha256 + chunk_id`. Revising, withdrawing, or restoring a document byte-for-byte never silently rebinds an old claim. |
| **Zero-leak reader isolation** | Full-domain reads query verified per-domain FTS5 tables (`fts_d_*`) with zero cross-domain IDF bleed; restricted allowlists run on connection-local `temp.permitted` and private `temp.scoped` FTS5 corpora (purged on grant switch or revocation). |
| **Atomic WAL commits & crash recovery** | Revision watermarks (`heads`), durable tombstones, FTS5 tables, `domain_meta`, and `passage_ranges` commit inside one `BEGIN IMMEDIATE` transaction (`WAL` + `synchronous=FULL` on every write connection), verified under crash injection and `SQLITE_FULL` rollback. |
| **Fail-closed discovery & review gate** | Candidate links never auto-enter approved graphs; separate `reader` and `reviewer` roles govern proposals; queries without structural bridge evidence return explicit `insufficient_evidence`. |

---

## Ecosystem & stack positioning

WarpBeam runs standalone with zero external services, or attaches as an **evidence, permission, and revision layer** between your document sources, existing search/graph indexes, and AI clients:

```text
  UPSTREAM SOURCES & PARSERS                    WARPBEAM CORE (SQLite)                   DOWNSTREAM CONSUMERS
  ──────────────────────────                    ──────────────────────                   ────────────────────
  • Plain text / Markdown (0 deps)         ┌──────────────────────────────┐         • MCP stdio (2025-11-25)
  • Optional PDF text layer (.[pdf])  ───▶ │  heads · tombstones · WAL    │ ───▶      Codex · Antigravity · Claude
  • MinerU · Docling Serve · Mistral OCR   │  per-domain FTS5 · scoped ACL│           & any standard stdio host
  • POSIX in-place files & media digests   │  wb1: refs · editions · graph│         • Zero-dep Python SDK & CLI
                                           └──────────────▲───────────────┘         • Loopback HTTP (127.0.0.1)
  PARALLEL INDEXES (via SourceMap)                        │                         • Portable sealed assets
  • LightRAG · GraphRAG · Neo4j · Vector DBs ─────────────┘ (scoped recheck, no hidden sync)
```

| Layer | Supported integrations & explicit boundaries |
| --- | --- |
| **MCP hosts** | Ready-made setup for **Codex** (`agent setup codex`), **Antigravity**, **Claude Code / Desktop**, and any stdio MCP client. Least-privilege roles (`reader`, `reviewer`, `imports`, `library`) expire by default; persistent stdio sessions serve queries in **0.20 ms P50**. [Client guide](docs/guides/desktop.md) |
| **Python & automation** | Typed, zero-dep [Python SDK](docs/reference/sdk.md) (`WarpBeam`, `ScopedReader`, `tool_specs()`), owner CLI, and single-user [loopback HTTP](docs/reference/interfaces.md). |
| **Upstream intake** | Use `pypdf` for text layers, [optional PaddleOCR-VL-1.8](docs/guides/document-quality.md#paddleocr-vl-18) for local PDF exports with [opt-in vLLM acceleration](docs/guides/document-quality.md#可选的-vllm-加速), or import structured results offline. **MinerU / Docling Serve / Mistral OCR** support local quota ceilings. [Parser comparison](docs/research/paddleocr-vl.md). [Bind POSIX files in place](examples/local_evidence.py) without taking over Git or media ownership; [trace tables, image regions, or video segments](examples/derived_evidence.py) by digest. |
| **External indexes** | [SourceMap](examples/external_hits.py) maps external chunk IDs (example uses LightRAG `/query/data` shape; works with GraphRAG, Neo4j, or vector stores) back to scoped, revision-verified `wb1:` quotes. Host supplies ID mappings; no built-in live sync. |

### Where WarpBeam sits relative to adjacent tools

| Category | What it optimizes for | How WarpBeam complements or differs |
| --- | --- | --- |
| **Vector DBs** *(Chroma, Qdrant, pgvector)* | High-recall semantic similarity search over embeddings | Adds immutable revision anchors, zero-leak per-reader FTS isolation, and claim impact auditing; optional local BGE vectors fuse with BM25 when needed. |
| **LLM Knowledge Graphs** *(LightRAG, GraphRAG)* | Corpus-wide summarization and LLM-extracted entity graphs | Uses **$0 / 0 LLM calls** at ingest, keeps verbatim passages instead of lossy summaries, gates graph edges behind reviewer approval, and can verify external LightRAG hits via `SourceMap`. |
| **Agent Memory** *(Mem0, Zep, MemPalace)* | Cross-session personal preferences and episodic recall | Targets verifiable technical/document corpora with strict multi-reader ACLs, clause-level edition diffing, and explicit objections rather than conversational memory compression. |
| **File VCS** *(Git)* | Line-level history of mutable source trees | Tracks cross-document `supersedes` / `updates` / `partial` edition relations and flags only affected claims instead of invalidating an entire modified file. |

**When NOT to use WarpBeam:**
- Multi-node distributed write throughput or cloud multi-tenant SaaS (WarpBeam is a single-host, single-writer SQLite engine).
- 10M+ vector ANN retrieval or unverified open-domain corpus summarization (use a dedicated vector DB or LLM KG upstream and attach WarpBeam via `SourceMap` where verifiable citations matter).
- Forensic byte erasure (logical `withdraw` blocks retrieval and late resurrection via tombstones, but unvacuumed SQLite pages or backups may retain old bytes; see [SECURITY.md](SECURITY.md)).

---

## Reproducible benchmarks (`v0.2.0`)

All numbers below come from committed, zero-network scripts and raw JSON under [`docs/benchmarks/`](docs/README.md).

### 1. SQLite scale, WAL concurrency & persistent MCP latency

Three independent rounds on Ubuntu (WSL, i7-14700F, Python `3.13.11`, SQLite `3.51.0`, `WAL` + `synchronous=FULL`, per-domain FTS5 + `PRAGMA data_version`-verified connection pool, [`rc2-storage.json`](docs/benchmarks/rc2-storage.json)):

| Synthetic corpus | Bulk load | Full-domain P50 *(warm)* | Scoped 128-doc *(P50 / P99)* | Single update P50 | Audit 64 citations P50 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| **1,000 docs** | 14,302 docs/s | **0.11 ms** | **0.32 / 0.59 ms** | 4.68 ms | **1.98 ms** |
| **10,000 docs** | 15,037 docs/s | **0.09 ms** | **0.31 / 0.46 ms** | 3.67 ms | **1.92 ms** |
| **100,000 docs** *(116 MB)* | 13,392 docs/s | **0.10 ms** *(was 412.7 ms)* | **0.33 / 0.58 ms** *(was 1.97 / 4.71 ms)* | 3.76 ms | **2.05 ms** |

- **Cold vs. warm 100k trade-off** ([`mcp-wal-recall.json`](docs/benchmarks/mcp-wal-recall.json), single run): maintaining per-domain FTS5 adds **+23% disk** (`94.2 → 116.2 MB`) and slight update overhead (`3.27 → 3.76 ms`); a cold first read on a fresh 100k connection takes **`94.78 ms`** (computing the exact sequential SHA-256 `snapshot_id` once to preserve frozen `agent/1`), after which warm queries run at **`0.08–0.10 ms` P50**.
- **Multi-process WAL vs. DELETE under sustained batch writes** *(4 OS reader processes racing 12 × 80-doc batches, `synchronous=FULL`, single run)*: `WAL` delivers **`34,747 reads/s`** vs. `16,628 reads/s` (**2.09×** rate), cuts reader **P99 by 24.7×** (`9.62 ms → 0.39 ms`), speeds write batches (`8.49 → 7.46 ms`), with **0 busy errors / 0 bad reads**.
- **Persistent MCP stdio latency** *(1,000 docs, JSON-RPC `2025-11-25`, single run)*: **`0.20 ms` P50 / `0.35 ms` P95** over a persistent stdio session, avoiding `~261 ms` cold Python process startup per call.
- **Crash & concurrency verification**: **9/9** crash-injection & vault recovery probes passed (`os._exit` pre/post commit, `SQLITE_FULL` rollback, damaged `passage_ranges` fallback); **375** concurrent racing reads observed **0** mixed snapshots *(note: in this run all 375 reads landed before commit due to thread scheduling, plus 150 verified post-commit reads; see [systems.md](docs/reference/systems.md))*.

### 2. Multi-tenant ACL & BM25 IDF side-channel probes

Probes 1–3 compare WarpBeam against live SQLite post-filter baselines on identical corpora; Probe 4 verifies WarpBeam's own full vs. restricted graph isolation ([`bench_acl_isolation.py`](scripts/bench_acl_isolation.py) · [`acl-isolation.json`](docs/benchmarks/acl-isolation.json)):

| Adversarial probe | Baseline / Control | **WarpBeam** |
| --- | --- | --- |
| **Cross-domain IDF flood** *(200 hidden docs)* | Global FTS5 post-filter BM25 drifts **`2.920`** *(side-channel leak)* | **`0.0` drift** · identical snapshot · `0` leaks |
| **Same-domain allowlist IDF flood** *(200 unauth docs)* | Global FTS5 post-filter BM25 drifts **`1.581`** *(side-channel leak)* | **`0.0` drift** · identical snapshot · `0` leaks |
| **Top-K budget starvation** *(50 high-TF unauth + 5 auth)* | Top-20 & Top-50 post-filter collapse to **`0/5` recall** | **`5/5` (100%) recall** · `0` leaks |
| **Hidden bridge graph** *(`RFC 4271 → [6480 hidden] → 8205`)* | Full reader discovers `["rfc6480", "rfc8205"]` | Restricted reader: **`0` leaks** · `insufficient_evidence` |

### 3. Revision-audit scenario suite (32 cases vs. conceptual baseline models)

WarpBeam executes live SQLite/`editions` APIs (using explicit reviewer-registered edition links for cross-document `supersedes`/`partial` cases) across **API specs, compliance policies, RFCs, and papers** (16 substantive edits/withdrawals/restorations + 16 controls), contrasted against deterministic rule-based models of four common approaches ([`bench_living_corpus.py`](scripts/bench_living_corpus.py) · [`living-corpus.json`](docs/benchmarks/living-corpus.json)):

| Paradigm *(models vs. live WarpBeam)* | Substantive misses *(out of 16)* | Unnecessary high-priority *(out of 16)* | Cross-doc misses *(out of 5)* | Identical-restore misses *(out of 3)* |
| --- | ---: | ---: | ---: | ---: |
| Whole-repo snapshot hash *(Git HEAD model)* | 0 | **16** | 0 | 0 |
| Per-file revision tracking *(file-level Git model)* | **5** | **6** | **5** | 0 |
| Chunk content-hash KV *(naive RAG model)* | **8** | 0 | **5** | **3** |
| Similarity auto-rebind *(Jaccard ≥ 0.60 model)* | **14** | 0 | **5** | **3** |
| **WarpBeam (`v0.2.0`, live execution)** | **0** | **0** | **0** | **0** *(audit P50 `5.16 ms`)* |

### 4. Cross-document discovery & abstention (36 IETF RFCs)

Starting from a verified passage across 36 SHA-256-pinned RFCs (2,281 passages, identical local BGE-small embeddings, `limit=5` distinct docs, **0 LLM calls**, [`retrieval.md`](docs/benchmarks/retrieval.md)):

| Retrieval method | Target hits *(18 tasks)* | Complete tasks | Control abstention *(6 no-path tasks)* | Single-run P50\* |
| --- | ---: | ---: | ---: | ---: |
| LightRAG `1.5.9rc2` *(naive vector)* | 24/37 | 9/18 | — *(ranked list only)* | 29.8 ms |
| WarpBeam linear | 25/37 | 11/18 | — | 174.2 ms |
| WarpBeam 1-hop | 31/37 | 13/18 | **6/6** `insufficient_evidence` | 264.4 ms |
| **WarpBeam 2-hop** | **33/37** | **14/18** | **6/6** `insufficient_evidence` | 230.1 ms\* |

> \*Recorded on `rfc-optimized.json` (single CPU run per task; `±35 ms` scheduling jitter explains 2-hop < 1-hop; `scripts/rfc_retrieval.py` now supports `--rounds 5` with separate `encode_ms` / `engine_ms` breakdown for multi-round reruns). LightRAG exercised its in-memory naive vector path only; WarpBeam includes scoped authorization and bridge verification.

<details>
<summary><b>Executed bilingual recall & chunk-boundary ablation (<code>mcp-wal-recall.json</code>)</b></summary>

- **1,000-char boundary overlap** *(128-char word-aligned sliding window)*: boundary-crossing phrases recovered **`6/6`** vs. **`0/6`** under the executed legacy hard splitter, keeping chunks `≤ 1,000` chars and frozen `chunk_id` hashes for all `≤ 1,000`-char paragraphs.
- **Zero-dep CJK 2-grams (`projection.search_documents`)**: **`4/4`** Top-1 hits on Chinese multi-term queries against single-character distractors.
- **Chinese cross-document definition bridges**: fixed greedy `_ZH_DEF_RE` + CJK bigram content tokens — discovered **`3` valid definition pairs** vs. **`0`** under the executed legacy regex.

</details>

---

## Verify a source checkout

Requires **Python 3.11–3.13** with SQLite FTS5 and zero third-party packages:

```sh
git clone https://github.com/RIVER233/WarpBeam.git
cd WarpBeam
python -B examples/evidence.py --check
```

[Expected JSON](docs/benchmarks/evidence.json) · [Delegate setup to an agent](docs/setup.md#agent-deployment) · [Connect a client](docs/guides/desktop.md) · [FAQ](docs/faq.md)

---

## Built to outlast any single model

Models rotate, search stacks evolve, and teams hand off work. Living evidence keeps every AI-assisted conclusion anchored to its exact source, preserves assumptions and dissent, and updates with confidence across sessions, clients, and model generations.

[Architecture](docs/reference/architecture.md) · [SQLite Systems & Recovery](docs/reference/systems.md) · [Security](SECURITY.md) · [Known Limits](docs/reference/limitations.md) · [Contributing](CONTRIBUTING.md)

<!-- mcp-name: io.github.RIVER233/warpbeam -->
