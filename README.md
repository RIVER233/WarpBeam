![WarpBeam](docs/images/warpbeam.svg)

[简体中文](README.zh-CN.md) · [Setup](docs/setup.md) · [FAQ](docs/faq.md) · [Guides](docs/README.md) · [Apache-2.0](LICENSE) · [![CI](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml)

# Which claims need review when a source changes?

An engineer measures **4 ms** of latency. The limit is **5 ms**, so the report says the test passed. The next edition lowers the limit to **3 ms**. Which parts of the report can you still cite?

**WarpBeam is a local SQLite evidence database for agents and their reviewers.** It links claims to exact passages in a specific revision. After an update or withdrawal, submit your claim-to-citation map to see which claims need review.

[Try the offline demo](#try-the-offline-demo) · [Connect via MCP](docs/setup.md) · [Glama](https://glama.ai/mcp/servers/RIVER233/WarpBeam) · [Python SDK](docs/reference/sdk.md) · [Evidence notebooks](docs/guides/agent-memory.md) · [Feedback](https://github.com/RIVER233/WarpBeam/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/review.svg">
  <img alt="A changed limit affects the conclusion while the observation and objection retain their evidence" src="docs/images/review.svg">
</picture>

## Try the offline demo

[Import, cite and recheck a revision](docs/quickstart.md) · [Compare agent profiles](docs/capabilities.md) · [RFC replay](docs/benchmarks/rfc-refresh.zh-CN.md) · [Chinese papers and HNSW](docs/benchmarks/csl.zh-CN.md)

Download the **0.3.1** text wheel from [GitHub Releases](https://github.com/RIVER233/WarpBeam/releases) and verify it against the matching `SHA256SUMS`. Use a fresh Python 3.11–3.13 environment with SQLite FTS5. The text core has no third-party runtime dependencies. The demo uses a temporary library.

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.3.1-py3-none-any.whl
warpbeam --version
warpbeam --pretty demo --report
```

Find `withdraw_south` in the result. The South Plaza survey and the comparison need review. The North Plaza observation remains current.

## Connect an agent

[Short agent guide](docs/agent-start.md) · [Organize files](skills/warpbeam-organize/SKILL.md) · [Draw a graph](skills/warpbeam-canvas/SKILL.md) · [Check a report](docs/guides/reports.md)

Inspect `tools/list`, find passages with `search` and verify them with `resolve`. For selected documents use `agent connect ... --doc ...`. Default `agent setup` covers a whole domain including future documents.

## Scope

Use one trusted workstation. Protect the owner shell and database. A current citation cannot prove a claim. Scans and tables may need [additional parsing](docs/guides/document-quality.md). Reconcile later withdrawals and decisions after restoring a snapshot. Optional management 0.8.1 requires core 0.3.1.

[Upgrade](docs/guides/upgrade-0.3.md) · [Support](SUPPORT.md) · [Security](SECURITY.md) · [Architecture](docs/reference/architecture.md) · [Contributing](CONTRIBUTING.md)

<!-- mcp-name: io.github.RIVER233/warpbeam -->
