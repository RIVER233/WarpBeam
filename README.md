# WarpBeam MCP

[简体中文](README.zh-CN.md) · [Setup](docs/setup.md) · [Database experiments](docs/systems.md) · [Guides](docs/index.md) · [Apache-2.0](LICENSE) · [![CI](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml)

**Anchor evidence first. Weave links second.**

A paper you cited just changed. **Which claims in last month’s report need another look?**

WarpBeam is a local-first, version-aware evidence database for AI agents. It stores sources and revision metadata in SQLite and binds each citation to a passage in a specific revision. Multiple clients use one MCP server to trace links and check reports, each with its own permissions. You keep working in the chat you already use.

## Start with one changed number

Suppose your report cites the GLUE score in the BERT abstract. Replay the five sentences from [v1](https://arxiv.org/abs/1810.04805v1) against [v2](https://arxiv.org/abs/1810.04805v2). Here’s the review list.

| Original citation | What changed | Review |
| --- | --- | --- |
| Sentence 5, results | GLUE went from **80.4%** to **80.5%**. The numeric flag fires. | Check the new figures first |
| Sentences 2 and 3, training and fine-tuning | Wording changed | High priority |
| Sentences 1 and 4 | Exact text match | Verify the new anchors |

Old citations never silently switch to the latest text. Your agent supplies the mapping from claims to citations. WarpBeam identifies affected claims. You decide whether the conclusions still hold.

**Replay offline** with Python 3.11–3.13 and SQLite FTS5. The checkout has everything you need. No package install, model or API key required.

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python -B examples/evidence.py
```

[Inspect the output](docs/benchmarks/evidence.json) · [Read the example](examples/evidence.py) · Add `--check` to compare your results with the published JSON. The replay uses temporary libraries, public excerpts and explicitly registered edition relationships and scope.

## Discover what you missed. Know when it changes.

> “Draw two hops from Authorization Grant. Expand Access Token. Why do the two links disagree about proof of possession? Show me the passage behind each one.”

```mermaid
flowchart LR
    A["Authorization Grant"] -->|"RFC 6749"| B["Access Token"]
    B -->|"RFC 6750 · Bearer requires no proof"| C["Proof-of-Possession"]
    B -->|"RFC 9700 · DPoP uses proof"| C
```

The conditions differ. Follow [OAuth 2.0](https://www.rfc-editor.org/rfc/rfc6749.html) to the passages about [Bearer](https://www.rfc-editor.org/rfc/rfc6750.html) and [DPoP](https://www.rfc-editor.org/rfc/rfc9700.html). The example seeds reviewed links. The unrelated [HTTP syntax token](https://www.rfc-editor.org/rfc/rfc9110.html) stays out of the graph.

- **Switch readers.** Each call starts a fresh stdio MCP process. `evidence_paths` returns two routes. A reader without RFC 6750 sees one. The agent requests nodes and links with `canvas: true`, draws them in chat and checks each quote with `resolve`.
- **Move the library.** Restoring a snapshot into a new directory carries over **zero active grants**. With a fresh grant, `audit_evidence` confirms **all three original citations** are current.
- **Withdraw and republish.** In a separate simulation, three citations support four claims. Withdrawing the south plaza observation flags two claims, the southern result and the comparison. Republishing identical bytes still requires citing the new revision. Restoring the original snapshot preserves revision identity.

[Graph calls](docs/canvas.zh-CN.md) · [Partial replacements in standards](docs/editions.md) · [Report dependencies](docs/reports.md)

## What can you connect?

| Starting point | How to use WarpBeam |
| --- | --- |
| An agent in your existing chat | [Set up a reader, reviewer or maintainer](docs/setup.md). Use the MCP tools to inspect references and [draw an evidence graph](docs/canvas.zh-CN.md) in the client. |
| Files already managed elsewhere | [Bind selected local text or large originals](docs/agent-records.md) on a supported POSIX host. Keep the files in place and verify them on demand. |
| A collection of papers | Use [document quality checks](docs/document-quality.md), parser quotas and an authorized extraction service. Inspect tables, figures and source passages through Paper Schema. |
| A search or graph index | [Map external hit IDs](examples/external_hits.py) to exact evidence under the current reader grant. The offline example uses a LightRAG-shaped response. Other stores supply their own mapping. |
| A claim that outlives a conversation | [Save a record](examples/agent_memory.py) with multiple sources, conditions, objections and dependencies. Recheck it after a revision or [on another host](examples/portable_asset.py). |

The [optional retrieval tools](docs/projection.md#batch-retrieval-over-mcp) batch questions over documents and passages. BM25 needs no model. A host can add local BGE vectors, reciprocal rank fusion and evidence block selection. Only an explicit sync budget enables updates. An exact quote establishes what a source says. Review records an interpretation. The agent and its users decide what the evidence supports.

## When to deploy

For a handful of static documents, attaching them to a chat may be enough. A persistent shared library earns its keep when sources change, several agents reuse the same work, or someone asks which edition supported a decision.

> Install https://github.com/RIVER233/WarpBeam-MCP in a dedicated Python environment. Create a private library outside the checkout. Give this client read-only access, list its tools and verify the connection with list_documents. Leave uploads and paid parsing disabled.

First setup requires a trusted agent with local command access. A default reader can see the whole domain, including future documents. Use a document allowlist for narrower access. New libraries default to zero MinerU quota. Matching domain, file content and parser configuration can reuse cached results. Owner shell or direct database access can bypass MCP grants.

[Codex, DSH and first import](docs/setup.md) · [Settings and permissions](docs/desktop.md) · [Backups and administration](docs/library.md) · [Parser cache and quota](docs/document-quality.md) · [Security](SECURITY.md)

## For database developers

One `BEGIN IMMEDIATE` transaction updates the head, FTS5 passages and index digest. Citations bind logical identity and content hashes. Physical rowid ranges are acceleration hints. The grant determines the corpus for BM25 statistics, which directly affects latency.

| 0.2.0rc1+s2.mcp1 · synthetic short documents | Batch load, docs/s | Search 128 allowed, p50 | Search entire domain, p50 | Audit 64 citations, p50 |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 15,956 | 1.74 ms | 3.65 ms | 2.53 ms |
| 10,000 | 13,433 | 1.85 ms | 40.35 ms | 2.40 ms |
| 100,000 | 15,468 | 1.82 ms | 400.86 ms | 2.25 ms |

Each cell is the median of three fresh runs. Searches use unique IDs through the in-process service. Domain-wide queries hash the visible snapshot and build a temporary search corpus across the whole domain. Timings exclude long PDFs, OCR, MCP startup and model calls.

**Fault results.** Exiting before commit left the old revision searchable on reopen. Exiting after commit but before acknowledgement preserved the new revision. An identical retry returned `duplicate`. We observed no mixed snapshots in 375 racing reads. All 150 post-commit checks saw the new revision.

```sh
python -B scripts/reproduce.py --full > results.json
```

[Query plan, percentiles and nine tests](docs/systems.md) · [Raw timings](docs/benchmarks/mcp1.json) · [Architecture](docs/architecture.md) · [Python SDK](docs/sdk.md) · [Hybrid retrieval](docs/projection.md) · [Known limits](docs/limitations.md) · [Contribute](CONTRIBUTING.md)
