![WarpBeam MCP](docs/images/warpbeam.svg)

[简体中文](README.zh-CN.md) · [Setup](docs/setup.md) · [FAQ](docs/faq.md) · [Guides](docs/README.md) · [Apache-2.0](LICENSE) · [![CI](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml)

# Give the next researcher a way to check your work

A paper is corrected. A standard changes. Another lab disagrees. Six months and two models later, can someone still find the passage that led to your decision?

**WarpBeam is a local evidence database for people and AI agents.** It connects claims to exact passages in specific revisions, keeps conditions and objections alongside them, and shows what needs review when evidence changes.

Run it as a lightweight knowledge base or add citations, permissions, version tracking and review to the search engine, graph or file library you already use. Agents choose how to search, when to build a graph and which decisions to keep.

[Install and import](docs/setup.md) · [Agent deployment guide](docs/setup.md#agent-deployment) · [Python SDK](docs/reference/sdk.md) · [Evidence notebooks](docs/guides/agent-memory.md)

## One number changed. Which conclusions need review?

An engineer records **4 ms** of latency against a **5 ms** limit. A reviewer points out that the test ran only once. The next edition of the standard lowers the limit to **3 ms**.

![A changed limit affects the conclusion while the observation and objection retain their evidence](docs/images/review.svg)

**A new session gets a focused review list.** The old limit and the conclusion that relies on it need checking. The measurement still resolves to its original passage. The objection retains its own evidence. The researcher and agent decide whether the new standard applies and whether to run the test again.

[Run this example](examples/agent_memory.py) · [Recheck a record on another host](examples/portable_asset.py) · [Compare editions of a paper](examples/evidence.py)

## From a search result to a reviewed claim

| Task | What WarpBeam provides |
| --- | --- |
| **Find the right evidence** | [Batch search](docs/guides/projection.md#batch-retrieval-over-mcp) over documents, passages and evidence blocks. Start with BM25. A host can add local English BGE vectors, reciprocal rank fusion, linear scoring and duplicate reduction. Inspect index gaps and encoding cost before syncing. |
| **Check a citation** | [Resolve evidence](docs/guides/agent-records.md) against the authorized revision, verify literal spans and reopen surrounding text. [Paper tools](docs/guides/library.md#paper-tools-and-permissions) expose sections, tables, figures and resource pins on demand. |
| **Keep disagreement visible** | [Portable records](examples/portable_asset.py) carry multiple sources, conditions, units, objections and dependencies. Share a sealed record and check it again under the receiving host's permissions. |
| **Review a proposed relationship** | [Quoted findings](docs/guides/library.md) share a queue with discovery candidates. A usefulness rating and a publication decision are separate. An independent reviewer confirms one finding at a time. Readers need access to every input. |
| **Track change** | [Report audits](docs/guides/reports.md), [edition comparisons](docs/guides/editions.md) and reverse graph queries identify affected work. [Backup and restore](docs/guides/library.md) preserve revision identity and require fresh grants. |
| **Revisit a delivery** | [Pin evidence and review versions](docs/guides/history.md), compare them with today’s sources and replay managed publications into an isolated library. |

## Where it fits

| Existing system | Integration and boundary |
| --- | --- |
| Codex, Antigravity, DSH or another stdio MCP host | Use [client configuration](docs/guides/desktop.md) or the returned launch command. Grant each client its own scope. Agents can draw an [evidence graph](docs/guides/canvas.zh-CN.md) in chat. The client supplies the model and rendering. |
| Python applications and local automation | Use the [SDK](docs/reference/sdk.md) for scoped readers, the CLI for owner operations and [loopback HTTP](docs/reference/interfaces.md) for the core service. Tool coverage differs by interface. |
| Private folders, media libraries and version control | [Bind selected files in place](examples/local_evidence.py) on supported POSIX systems. Text is checked on read. Large objects can be fingerprinted and checked under a separate byte budget. The original application still owns moving, editing and versioning files. |
| Papers and multimodal pipelines | Optional local PDF text extraction, offline structured imports and [configured MinerU, Docling Serve or Mistral OCR](docs/guides/document-quality.md). [Trace a table, image region or video segment](examples/derived_evidence.py) through supplied derivation records. A digest verifies bytes. The extraction and interpretation still need checking. |
| LightRAG, Microsoft GraphRAG, Neo4j and other indexes | [SourceMap](examples/external_hits.py) maps external IDs to scoped, revision-bound citations. The example uses a synthetic LightRAG `/query/data` response. Other stores require host-provided ID mappings. There is no built-in live synchronization. |

## When does a second hop help?

On 36 RFCs, each method started from the same passage and returned up to five other documents. LightRAG’s vector search had the lowest median latency. WarpBeam found six more targets with one hop than with its own linear search, then two more with a second hop.

| Retrieval method | Target documents found | All targets found | Median time |
| --- | ---: | ---: | ---: |
| LightRAG naive vector search | 24/37 | 9/18 tasks | 18 ms |
| WarpBeam linear search | 25/37 | 11/18 tasks | 161 ms |
| WarpBeam with one hop | 31/37 | 13/18 tasks | 395 ms |
| WarpBeam with two hops | 33/37 | 14/18 tasks | 506 ms |

One local CPU run, with no LLM calls. Counts measure document discovery. Timing covers retrieval from a known anchor and excludes answer generation. The LightRAG comparison covers its vector path only. [Methods, misses and raw results](docs/benchmarks/retrieval.md) · [Check a draft before sharing](docs/guides/reports.md)

## Try it offline

The text core uses Python 3.11–3.13 and SQLite FTS5 with no third-party runtime dependencies. After checkout, replay paper citations, changes in reader access and the impact of a withdrawal using temporary libraries.

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python -B examples/evidence.py --check
```

[Expected results](docs/benchmarks/evidence.json) · [Delegate setup to an agent](docs/setup.md#agent-deployment) · [Connect a client](docs/guides/desktop.md) · [Permissions and FAQ](docs/faq.md)

## What we want to preserve

Models and search engines will keep changing. A researcher picking up your work should be able to follow a conclusion back to the source, see what you assumed, understand why someone disagreed and revise it in light of new evidence. That work should survive a change of session, client or model.

[Architecture](docs/reference/architecture.md) · [Database experiments and recovery](docs/reference/systems.md) · [Security](SECURITY.md) · [Known limits](docs/reference/limitations.md) · [Contribute](CONTRIBUTING.md)
