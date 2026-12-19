<div align="center">

# WarpBeam

**Discover what you missed. Know when it changes.**

*Local-first, zero-LLM evidence engine on SQLite — 2-hop provenance discovery, clause-level revision auditing, explicit abstention, and scoped reader grants.*

[![Version](https://img.shields.io/badge/release-v0.2.0rc1-00685d?style=flat-square)](CHANGELOG.md)
[![Zero Core Deps](https://img.shields.io/badge/core_deps-zero-15373a?style=flat-square)](pyproject.toml)
[![Python](https://img.shields.io/badge/python-3.11_%7C_3.12_%7C_3.13-00685d?style=flat-square)](pyproject.toml)
[![Tests](https://img.shields.io/badge/tests-253_passed_(6--cell_matrix)-00685d?style=flat-square)](docs/release-audit.md)
[![License](https://img.shields.io/badge/license-Apache--2.0-4a6668?style=flat-square)](LICENSE)

[**简体中文**](README.zh-CN.md) · [**Interactive Install & Live Demos**](https://river233.github.io/WarpBeam/) ([local HTML](docs/index.html)) · [**Python SDK**](docs/sdk.md) · [**SQLite Systems**](docs/systems.md) · [**Limits**](docs/limitations.md)

</div>

---

<div align="center">
  <img src="docs/assets/demo-workbench.gif" alt="WarpBeam 0.2.0rc1 Compact Mode Workbench: 2-hop provenance slots, homonym rejection, RFC 6750 revision update, and Case-Closed review meter" width="900">
  <br>
  <sub><b>Compact Mode Workbench (<code>warpbeam library --demo</code>)</b> — 4 real IETF RFCs: 2-hop provenance slots with inline bridge inspection, HTTP <code>token</code> homonym trap rejection, live RFC 6750 update, and exact affected-vs-unaffected review tracking. Zero LLM required.</sub>
</div>

---

**MCP preview** — Install from main and run `warpbeam agent guide` for setup instructions. Start with read-only access and keep credentials and library files outside the checkout.

## Why WarpBeam instead of LightRAG?

Standard vector RAG and LLM-built knowledge graphs compress source text into lossy summaries, cannot abstain on unrelated queries, mix homonyms into global nodes, leak unauthorized bridge documents, and break silently when a source document is revised or withdrawn.

We evaluated **WarpBeam `0.2.0rc1` (zero LLM calls)** head-to-head against **official LightRAG `v1.5.9rc2` (full LLM Knowledge Graph across all 5 modes: `naive` / `local` / `global` / `hybrid` / `mix`, using `deepseek-v4.1-flash-1214` non-thinking)** on real public IETF RFCs with **identical BGE-small embeddings** and **no cross-encoder reranker**:

| Dimension *(same BGE-small vectors, `limit=5` doc budget)* | **WarpBeam `0.2.0rc1` (0 LLM)** | LightRAG `v1.5.9rc2` (Full LLM KG) | Advantage |
| --- | ---: | ---: | --- |
| **Build time** *(16 real RFCs · 85.7 KB)* | **0.67 s** *(graph: 32.9 ms)* | 152.1 s *(parallel 4×8; 385 s single)* | **226× faster** |
| **Ingest LLM calls / tokens** | **0 calls / 0 tokens (\$0)** | 131 calls / 512,572 tokens *(19 parse warnings)* | **\$0 · 100% deterministic** |
| **Query latency P50** | **67.2 ms** | 2,192–2,543 ms *(local/global/hybrid/mix)* | **36× faster** |
| **36 unseen full RFCs recall** *(3.9 MB · 24 tasks)* | **33/37 (89.2%)** · 20/24 full | 24/37 (64.9%) · 9/24 full *(`naive`)* | **+24.3% recall** *(CI `[+7.4%, +28.7%]`)* |
| **16 RFCs all-10 task pass@5** *(incl. abstain + homonym)* | **9 / 10 (90%)** *(13/14 pos)* | 5–6 / 10 (50–60%) *(12–13/14 pos)* | **+30% to +40%** |
| **Zero-path distractor abstention** *(Coffee Pot / CSV)* | **100%** *(6/6 Track A · 2/2 Track B)* | **0%** *(0/6 · 0/2)* | Explicit `insufficient_evidence` |
| **HTTP `token` vs OAuth homonym leaks** | **0** | **3 / 3 leaked** *(all 5 modes)* | Definition-gated bridging |
| **Revise `RFC 6750` + Withdraw `RFC 7208`** | **< 50 ms · 0 residue · exact claim audit** | 19.9 s · post-delete `hybrid` still mentions `7208` · **no claim audit** | Native `wb1:` lifecycle |
| **Hidden bridge `RFC 6480` reader ACL** | **0 leaks** *(per-reader `TEMP VIEW`)* | **37 leaked items** *(2 chunks + 13 entities + 22 relations)* | Zero-leak isolation |

> **Honest boundary:** When uncapped (allowing LightRAG to return 10–12 documents + dozens of merged KG summaries per query out of 16), LightRAG `local`/`global`/`hybrid`/`mix` reach `14/14` uncapped recall and remain useful for loose, citation-free global corpus summarization. WarpBeam does not claim general open-domain RAG leaderboard SOTA; it is built to lead on **verifiable, version-aware, zero-leak knowledge bases** where citations, abstention, and source evolution matter.

### Three architectural bets that make it work

1. **Deterministic provenance before LLMs (`32.9 ms`, \$0)** — Technical specs, papers, and policies already contain explicit citations, definitions, and rare identifiers. Extracting them deterministically into SQLite gives 100% reproducible 1-hop and 2-hop bridges without lossy LLM compression; optional local vectors handle cross-vocabulary recall without a query-time cross-encoder reranker (`MAP@10 = 0.3454` on MultiHop-RAG paper chunks, beating the published `0.3423` no-reranker baseline).
2. **Immutable `wb1:` citations that never silently rebind** — Every passage anchor pins `domain + doc_id + revision + sha256 + chunk_id`. When a source is revised, withdrawn, or even restored byte-for-byte, affected claims are flagged (`exit 5`) while independent conclusions stay valid.
3. **Reader authorization enforced inside SQLite (`TEMP VIEW`)** — Hidden documents cannot leak through BM25 IDF, vector scores, snapshot hashes, or 2-hop bridge paths. Hiding a document is observationally identical to deleting it.

---

## 30-Second Quickstart

Requires **Python 3.11–3.13** with SQLite FTS5. Zero third-party dependencies for the text core (optional text-layer PDF support via `.[pdf]`).

```sh
python3 -m venv .venv && source .venv/bin/activate
python -m pip install git+https://github.com/RIVER233/WarpBeam-MCP.git@main

# 1. Launch Compact Mode workbench with 4 real public IETF RFCs (zero LLM)
warpbeam library --demo

# 2. Or index your own local folder (TXT / PDF)
warpbeam --home ./study library --folder ./papers
```

Need Windows PowerShell, offline `.whl`, or MCP stdio configuration? Use the [**Interactive Install & MCP Configurator**](https://river233.github.io/WarpBeam/#install) ([`docs/index.html`](docs/index.html)).

<div align="center">
  <img src="docs/assets/demo-cli.gif" alt="WarpBeam CLI and MCP --graph 2-hop provenance, withdrawal audit, and LightRAG head-to-head summary" width="840">
</div>

### Embed via zero-dependency Python SDK or MCP `--graph`

```python
from tempfile import TemporaryDirectory
from warpbeam import StaleEvidenceError, WarpBeam

with TemporaryDirectory() as tmp, WarpBeam(tmp) as wb:
    wb.ingest_text("net", "rfc4271", 1, "RFC 4271 defines BGP-4 autonomous system routing.")
    wb.ingest_text("net", "rfc6480", 1, "RFC 6480 defines RPKI origin validation extending RFC 4271.")
    wb.ingest_text("net", "rfc8205", 1, "RFC 8205 specifies BGPsec path validation built on RFC 6480.")

    reader = wb.reader(wb.grant("assistant", "net")["token"])
    start_ref = reader.search("routing")["results"][0]["ref"]

    # Zero-LLM 2-hop provenance expansion (returns rfc6480 [1-hop] + rfc8205 [2-hop] with verbatim bridge path)
    inv = reader.investigate(start_ref, hops=2, limit=5)
    print([(r["doc_id"], r["hops"], r["bridge"]) for r in inv["results"]])

    # Track a conclusion, then revise the source -> exact fail-closed audit
    wb.ingest_text("net", "rfc4271", 2, "RFC 4271 (rev 2) updates route selection criteria.")
    audit = reader.audit_report([start_ref], [{"id": "bgp_policy", "requires": [0]}])
    print("Needs review:", [c["id"] for c in audit["review"]])  # ['bgp_policy']
```

`ScopedReader.tool_specs(include_discovery=True, include_graph=True)` and `warpbeam mcp --graph` expose read-only JSON-Schema tools (`describe`, `search`, `read`, `resolve`, `evidence_paths`, `discover_candidates`, **`investigate_evidence`**) over MCP `2025-11-25` with zero auto-writes to `graph_links`.

---

## Choose Your Path

| Audience | What you get in 2 minutes | Direct Links |
| --- | --- | --- |
| **Users & Researchers** | Compact Mode local workbench (`J/K`, `/`, `M`, `Esc` focus return), 2-hop evidence slots, Case-Closed review meter, and zero-install RFC/BERT interactive demos. | [Interactive Portal](https://river233.github.io/WarpBeam/) · [RFC/BERT Showcase](docs/showcase.html) · [Library Guide](docs/library.md) |
| **AI & KB Developers** | Typed zero-dep Python SDK, scoped read-only MCP `--graph`, optional local BGE vectors & calibrated NLI counterevidence (`assess`), and full LightRAG/MultiHop-RAG/SciFact ablations. | [Python SDK](docs/sdk.md) · [Hybrid & Vectors](docs/projection.md) · [Benchmarks](docs/benchmark.md) · [Interfaces](docs/interfaces.md) |
| **Database & Systems Engineers** | Single-file SQLite WAL/`BEGIN IMMEDIATE` engine, `EXPLAIN QUERY PLAN`, `TEMP VIEW` ACL isolation, crash-injection recovery, `SourceBackend` contract tests, and 10k/100k timings. | [Systems & SQLite](docs/systems.md) · [Storage Contract](docs/storage.md) · [Architecture](docs/architecture.md) |

---

## Database Engineering, Concurrency & Recovery

WarpBeam keeps sources, monotonic revision watermarks, durable tombstones, `passage_ranges` offsets, FTS5 projections, and content-addressed passage vectors in one local SQLite database under `BEGIN IMMEDIATE` transactions:

| Workload *(synthetic short docs, 128-doc reader grant)* | `rc12` | `rc13+` measured | Notes |
| --- | ---: | ---: | --- |
| 10k bulk ingest throughput *(250-doc tx)* | 804 docs/s | **19,392 docs/s** | 24.1× faster; skips redundant full-index cleanup |
| 10k scoped search P50 / P99 | 12.16 / 19.82 ms | **1.57 / 2.54 ms** | Bounded key-range probe |
| 10k 64-citation batch audit P50 | 151.55 ms | **2.04 ms** | 74.2× faster via `passage_ranges` |
| 100k DB size / scoped search P50 / 64-cite audit | — | **94.2 MB / 1.85 ms / 2.28 ms** | Full-domain search at 100k remains **407 ms** *(linear)* |

Verified crash & concurrency invariants: competing writers on same revision (`1/2` succeeds), 125 concurrent reads (`0` mixed snapshots), abnormal exit after index clear / before commit / after commit before receipt (clean recovery or idempotent retry), `SQLITE_FULL` rollback, and SQLite rollback-journal + WAL `SourceBackend` contract suites (`python3 scripts/systems.py --sizes 1000 10000`).

<details>
<summary><b>More Benchmarks: MultiHop-RAG (no-reranker), SciFact NLI calibration & historical 0.1.0 69-case edition suite</b></summary>

- **MultiHop-RAG paper chunks (40,461 chunks, 2,255 queries, no reranker):** `Hits@10 = 89.58%`, `Hits@4 = 78.27%`, `MRR@10 = 65.53%`, **`MAP@10 = 0.3454`** (exceeding the published BGE-large no-reranker baseline `0.3423` with `8.76 ms` fusion P95).
- **MultiHop-RAG passage localization (50-cand paired ablation, `<= a6` char ceiling):** default reranker-free flexible allocation hits **20.49%** (`462/2255`, chars `-6.76%`, P95 `12.55 ms`), outperforming fixed-slot `bge-reranker-base` (`17.25%`) while avoiding `112,750` cross-encoder passes.
- **SciFact calibrated counterevidence (`nli-deberta-v3-small`, asymmetric calibration + 3-view sibling context):** proposal error rate cut from `45.74% → 17.79%` on `claims_train` and **`21.24%`** on single-shot unseen `claims_dev` (`90.1%` NEI abstention).
- **Disjoint 69-case `0.1.0` edition benchmark (13 public RFC/arXiv docs):** WarpBeam `0` substantive misses / `0` unnecessary high-priority reviews / `0` cross-doc misses / `0` identical-restore misses (vs Git per-file `9/16/9/0`, LightRAG `1.5.7` KV `18/14/9/9`, Jaccard auto-rebind `20/0/4/9`). See [docs/benchmark.md](docs/benchmark.md).

</details>

---

## Trust Boundaries & Release Status · `v0.2.0rc1`

- **What you control:** You supply source updates, edition relations, claim dependencies, and review decisions. Citations never auto-rebind, machine proposals never auto-enter `graph_links`, and the system does not adjudicate scientific truth. See [docs/limitations.md](docs/limitations.md) and [SECURITY.md](SECURITY.md).
- **Verified offline on `v0.2.0rc1`:** Linux Python `3.11.15 / 3.12.3 / 3.13.11` × `basic / pdf` 6-cell isolated matrix (**253/253 tests, 0 skipped**), byte-identical wheel sources across all 6 cells, Chromium E3 Compact Mode & focus-return audit, MCP SDK `2.0.0`, and bit-identical read-only `0.2.0a8 → 0.2.0rc1` SQLite upgrade.
- Run `./scripts/check.sh` locally. [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Support](SUPPORT.md) · [Third-party notices](THIRD_PARTY_NOTICES.md)

Maintained by **river233**, who makes architecture, merge, and release decisions. Development includes AI assistance from DeepSeek, OpenAI Codex, and Gemini. Copyright 2026 river233. [Apache-2.0](LICENSE).
