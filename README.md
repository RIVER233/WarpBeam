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

**The old limit and the verdict need review.** The measurement still resolves to its source. The reviewer's objection about running the test only once keeps its own citation. A current citation establishes that the source still resolves. Calculations and applicability still need a separate check.

[Run the full revision example](examples/agent_memory.py) · [Recheck on another host](examples/portable_asset.py) · [Compare paper editions](examples/evidence.py)

## Try the offline demo

[Import, cite and recheck a revision](docs/quickstart.md) · [Compare agent profiles](docs/capabilities.md) · [0.3.0 RFC results](docs/benchmarks/0.3.0.md)

The published wheel supports the demo below. Document pagination and `agent capabilities` are available from the current source checkout only.

Download the **0.3.0** text wheel from [GitHub Releases](https://github.com/RIVER233/WarpBeam/releases) and verify it against the matching `SHA256SUMS`. Use a fresh Python 3.11–3.13 environment with SQLite FTS5. The text core has no third-party runtime dependencies. The demo uses a temporary library.

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.3.0-py3-none-any.whl
warpbeam --version
warpbeam --pretty demo --report
```

Find `withdraw_south` in the result. The South Plaza survey and the comparison need review. The North Plaza observation remains current.

## Connect an agent

Run `warpbeam agent guide` for the owner commands. [Choose a reader profile](docs/setup.md#agent-deployment) and start its returned stdio command in the client. For an existing library, select documents with `agent connect ... --doc ...`. A default `agent setup` reader can see the entire domain, including future documents.

1. Inspect `tools/list`. Use `search` to find candidates, `resolve` to check a passage and `read` for context. Save the returned `wb1:` reference.
2. Keep the claim IDs and their required references with the draft. When `audit_report` is available, check its [structured status and review list](docs/guides/reports.md). Reopen the evidence for affected claims. Never silently substitute a newer revision.
3. Use a separate trusted [imports profile](docs/guides/library.md#organize-by-project) for one logical inbox per domain. Preview first and confirm moves separately. Approve each publication plan explicitly.

## Scope

- **One trusted workstation.** MCP grants scope the server's responses. Protect the owner shell and database files separately. Verify each target client with a real call. See [support](SUPPORT.md) and [security](SECURITY.md).
- **Indexed evidence.** Search can miss relevant passages. Scans, tables and bibliographies may require the original or [optional parsing](docs/guides/document-quality.md). Reviewed links and [graph views](skills/warpbeam-canvas/SKILL.md) help readers inspect sources.
- **Recovery.** Native backups capture one point in time. Check later withdrawals and decisions before reopening access. The optional management package 0.8.0 requires core 0.3.0. [Upgrade and rollback](docs/guides/upgrade-0.3.md)

[Organize files](skills/warpbeam-organize/SKILL.md) · [Historical measurements](docs/reference/systems.md) · [Retrieval experiments](docs/benchmarks/retrieval.md) · [Architecture](docs/reference/architecture.md) · [Contributing](CONTRIBUTING.md)

<!-- mcp-name: io.github.RIVER233/warpbeam -->
