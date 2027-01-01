# WarpBeam

Which claims need review when a source changes? WarpBeam links claims to exact passages in a local SQLite database. When a document changes or disappears, you can check which citations still resolve and which claims depend on stale evidence.

[简体中文](https://github.com/RIVER233/WarpBeam/blob/v0.4.1/README.zh-CN.md) · [Python SDK](https://github.com/RIVER233/WarpBeam/blob/v0.4.1/docs/reference/sdk.md) · [MCP setup](https://github.com/RIVER233/WarpBeam/blob/v0.4.1/docs/setup.md)

## Try a revision in a temporary library

Use a fresh Python 3.11–3.13 environment with SQLite FTS5. The text core has no third-party runtime dependencies.

```sh
python -m pip install warpbeam==0.4.1
warpbeam --version
warpbeam --pretty demo --report
```

Find `withdraw_south` in the report. With the South Plaza survey withdrawn, the southern observation and the comparison need review. The northern observation still has a valid citation.

## Use your own documents

- [Follow a revision in Python](https://github.com/RIVER233/WarpBeam/blob/v0.4.1/docs/quickstart.md) to see how a passage reference becomes stale.
- [Connect a scoped reader](https://github.com/RIVER233/WarpBeam/blob/v0.4.1/docs/agent-start.md) to an agent over MCP. Grant access only to the documents it needs.
- Install `warpbeam[pdf]==0.4.1` to read PDF text layers or `warpbeam[desktop]==0.4.1` for Windows desktop integration.

Use a trusted workstation and protect the owner shell and database. A valid citation confirms the source text. You still need to judge whether it supports the claim.

[Offline downloads](https://github.com/RIVER233/WarpBeam/releases/tag/v0.4.1) · [Upgrade and rollback](https://github.com/RIVER233/WarpBeam/blob/v0.4.1/docs/guides/upgrade-0.3.md) · [Apache-2.0 license](https://github.com/RIVER233/WarpBeam/blob/v0.4.1/LICENSE)

<!-- mcp-name: io.github.RIVER233/warpbeam -->
