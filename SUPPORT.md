# Support Policy

0.2.0a1 is a local alpha. Back up your library and read the [SDK migration](docs/sdk.md) before upgrading. The [library](docs/library.md) is a trusted single-owner interface.

## Supported scope for `0.1`

- **Operating system:** Linux (verified locally; macOS and native Windows are not yet verified in CI).
- **Python & SQLite:** CPython `3.11`, `3.12`, and `3.13` built with SQLite FTS5 enabled (`warpbeam doctor` must report `"ok": true`).
- **Core features:** UTF-8 text ingestion, `source/1` events, revision-bound `wb1:` references, SQLite FTS5 lexical search, edition comparison and review tracking, typed zero-dependency Python SDK (`warpbeam.sdk`), wheel-bundled demos, single-user loopback HTTP, MCP stdio (`2025-11-25`), and scoped agent grants.
- **Opt-in features:** Text-layer PDF extraction via `pypdf==7.0.1` (`pip install '.[pdf]'`).

## Out of scope for `0.1`

OCR for scanned PDFs, bundled embedding providers, stable agent graph traversal (`explore` intentionally returns `501 unsupported`), multi-user hosting, distributed job queues, and performance guarantees on large corpora are intentionally deferred. See [docs/limitations.md](docs/limitations.md).

## How to report a bug

Before opening an issue, please include:

1. Output of `warpbeam --version` and `warpbeam doctor`.
2. Minimal synthetic reproduction steps (never paste private documents, bearer tokens, or personal paths).
3. Expected behavior vs. actual JSON output and exit code.

Support is provided on a best-effort basis by the maintainer (**river233**).
