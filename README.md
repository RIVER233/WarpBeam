# WarpBeam MCP

[简体中文](README.zh-CN.md) · [Setup](docs/setup.md) · [Database experiments](docs/systems.md) · [Guides](docs/index.md) · [Apache-2.0](LICENSE) · [![CI](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml)

**A local evidence database for AI agents, researchers and the tools they already use.**

WarpBeam connects a claim to the exact source revision and passage behind it. When a paper changes, a file goes offline or an objection turns up, another agent can reopen the evidence, see which conclusions need review and keep competing interpretations intact.

Use it as a lightweight knowledge base, or keep your existing search engine, graph and file manager. WarpBeam can supply the citations, access checks, review history and dependency tracking. The text core runs on **Python 3.11–3.13 and SQLite FTS5** with no third-party runtime dependencies.

[Try the offline replay](#try-it-offline) · [Connect an agent](docs/setup.md) · [Python SDK](docs/sdk.md) · [Evidence notebooks](docs/agent-memory.md) · [Architecture](docs/architecture.md)

## What survives a new session?

An engineer records a **4 ms** measurement against a **5 ms** limit. Another reviewer notes that there was only one trial. Later the limit changes to **3 ms**. A new agent opens the saved record under its own grant.

| Saved evidence or judgment | What the agent can establish |
| --- | --- |
| The measurement | The original passage still resolves. Its citation can be reused. |
| The old limit | The pinned revision is stale. Its reference never redirects to the replacement text. |
| “Within the limit” | The conclusion depends on both sources. It needs review even though the measurement is unchanged. |
| “Only one trial” | The objection stays separate and retains its own evidence. |

[Run this example](examples/agent_memory.py) to save, find, revise and withdraw the record. A notebook stores only what an authorized writer explicitly submits. Nothing automatically captures a conversation, approves a graph edge or decides whether a claim is true.

## From a search result to a reviewed claim

| Task | What WarpBeam provides |
| --- | --- |
| **Find the right evidence** | [Batch search](docs/projection.md#batch-retrieval-over-mcp) over documents, passages and evidence blocks. Start with BM25. A host can add local English BGE vectors, reciprocal rank fusion, linear scoring and duplicate reduction. Inspect index gaps and encoding cost before syncing. |
| **Check a citation** | [Resolve evidence](docs/agent-records.md) against the authorized revision, verify literal spans and reopen surrounding text. [Paper tools](docs/mcp-paper-schema.md) expose sections, tables, figures and resource pins on demand. |
| **Keep disagreement visible** | [Portable records](examples/portable_asset.py) carry multiple sources, conditions, units, objections and dependencies. Share a sealed record and check it again under the receiving host's permissions. |
| **Review a proposed relationship** | [Quoted findings](docs/library.md) share a queue with discovery candidates. A usefulness rating and a publication decision are separate. An independent reviewer confirms one finding at a time. Readers need access to every input. |
| **Track change** | [Report audits](docs/reports.md), [edition comparisons](docs/editions.md) and reverse graph queries identify affected work. [Backup and restore](docs/library.md) preserve revision identity and require fresh grants. |

## Where it fits

| Existing system | Integration and boundary |
| --- | --- |
| Codex, Antigravity, DSH or another stdio MCP host | Use [client configuration](docs/desktop.md) or the returned launch command. Grant each client its own scope. Agents can draw an [evidence graph](docs/canvas.zh-CN.md) in chat. The client supplies the model and rendering. |
| Python applications and local automation | Use the [SDK](docs/sdk.md) for scoped readers, the CLI for owner operations and [loopback HTTP](docs/interfaces.md) for the core service. Tool coverage differs by interface. |
| Private folders, media libraries and version control | [Bind selected files in place](examples/local_evidence.py) on supported POSIX systems. Text is checked on read. Large objects can be fingerprinted and checked under a separate byte budget. The original application still owns moving, editing and versioning files. |
| Papers and multimodal pipelines | Optional local PDF text extraction, offline structured imports and [configured MinerU, Docling Serve or Mistral OCR](docs/document-quality.md). [Trace a table, image region or video segment](examples/derived_evidence.py) through supplied derivation records. A digest verifies bytes. The extraction and interpretation still need checking. |
| LightRAG, Microsoft GraphRAG, Neo4j and other indexes | [SourceMap](examples/external_hits.py) maps external IDs to scoped, revision-bound citations. The example uses a synthetic LightRAG `/query/data` response. Other stores require host-provided ID mappings. There is no built-in live synchronization. |

## Try it offline

With a checkout and Python, replay five sentences from the BERT abstract across [v1](https://arxiv.org/abs/1810.04805v1) and [v2](https://arxiv.org/abs/1810.04805v2). The reported GLUE score changes from **80.4% to 80.5%**. The replay also checks how different grants change the graph and which claims survive a withdrawal.

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python -B examples/evidence.py --check
```

The replay uses bundled excerpts and temporary libraries. [Inspect the expected results](docs/benchmarks/evidence.json). To try a notebook and connect a client, use a dedicated virtual environment and a private library outside the checkout.

```sh
python -m pip install .
python -B examples/agent_memory.py
warpbeam --home "$HOME/warpbeam-data" agent setup trial --role reader
```

Register the returned `stdio.command` and `stdio.args`, then ask the client to list tools and call `list_documents`. A new library is empty. Follow [first import](docs/setup.md) or [connect two notebook clients](docs/agent-memory.md).

**Access and data flow.** A default reader sees the entire domain including future documents. For narrower access, use `agent connect` with explicit `--doc` flags. Notebook writes, vector sync, review and library management require separate opt-ins. Local retrieval needs no cloud service. External parsing may send original files to the configured provider. New libraries start with zero MinerU quota. Protect the library, profile secrets and backups. Owner shell access bypasses MCP restrictions. [Security](SECURITY.md) · [Known limits](docs/limitations.md)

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
