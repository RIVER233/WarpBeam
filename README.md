![WarpBeam](docs/images/warpbeam.svg)

[简体中文](README.zh-CN.md) · [Setup](docs/setup.md) · [FAQ](docs/faq.md) · [Guides](docs/README.md) · [Roadmap (中文)](ROADMAP.md) · [Apache-2.0](LICENSE) · [![CI](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml)

# Which claims need review when a source changes?

An engineer measures **4 ms** of latency. The limit is **5 ms**, so the report says the test passed. The next edition lowers the limit to **3 ms**. Which parts of the report can you still cite?

**WarpBeam is a local SQLite evidence database for agents and their reviewers.** It links claims to exact passages (`wb1:`) or chunk-independent normalized text anchors (`anchor/1`) in a specific revision. After an update, reparse or withdrawal, submit your claim-to-citation map (including transitive `depends_on` chains) to see which claims need review.

[Try the offline demo](#try-the-offline-demo) · [Connect via MCP](docs/setup.md) · [Glama](https://glama.ai/mcp/servers/RIVER233/WarpBeam) · [Python SDK](docs/reference/sdk.md) · [Evidence notebooks](docs/guides/agent-memory.md) · [Feedback](https://github.com/RIVER233/WarpBeam/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/review.svg">
  <img alt="A changed limit affects the conclusion while the observation and objection retain their evidence" src="docs/images/review.svg">
</picture>

## Try the offline demo

[Import, cite and recheck a revision](docs/quickstart.md) · [Compare agent profiles](docs/capabilities.md) · [Revision impact benchmark](docs/benchmarks/lifecycle.zh-CN.md) · [RFC replay](docs/benchmarks/rfc-refresh.zh-CN.md) · [Chinese papers and HNSW](docs/benchmarks/csl.zh-CN.md)

In a fresh Python 3.11–3.13 environment with SQLite FTS5, install the text core from PyPI. It has no third-party runtime dependencies.

```sh
python -m pip install warpbeam==0.4.1
```

**Offline installation** — Download the **0.4.1** text wheel from [GitHub Releases](https://github.com/RIVER233/WarpBeam/releases) and verify it against the matching `SHA256SUMS`.

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.4.1-py3-none-any.whl
```

After either installation, run the following commands.

```sh
warpbeam --version
warpbeam --pretty demo --report
```

Find `withdraw_south` in the result. The South Plaza survey and the comparison need review. The North Plaza observation remains current.

## Connect an agent

[Short agent guide](docs/agent-start.md) · [Organize files](skills/warpbeam-organize/SKILL.md) · [Draw a graph](skills/warpbeam-canvas/SKILL.md) · [Check a report](docs/guides/reports.md)

Inspect `tools/list`, find passages with `search` and verify them with `resolve`. Opt into `mcp --continuous` or `ScopedReader` for pinned continuous reading (`read_continuous`) and chunk-independent text anchors (`locate_evidence`, `resolve_anchor`) that survive retrieval-window rebuilds while failing closed on source changes or reparses. For selected documents use `agent connect ... --doc ...`. Default `agent setup` covers a whole domain including future documents.

## Scope

Use one trusted workstation. Protect the owner shell and database. A current citation cannot prove a claim. Scans and tables may need [additional parsing](docs/guides/document-quality.md). Reconcile later withdrawals and decisions after restoring a snapshot. Optional management 0.9.1 requires core 0.4.1.

[Upgrade](docs/guides/upgrade-0.3.md) · [Support](SUPPORT.md) · [Security](SECURITY.md) · [Architecture](docs/reference/architecture.md) · [Contributing](CONTRIBUTING.md)

<!-- mcp-name: io.github.RIVER233/warpbeam -->
