# Support Policy

The [MCP preview](README.md) targets a single trusted workstation. Back up your library before upgrading.

## What CI checks

- Linux with CPython 3.11–3.13 and SQLite FTS5, with and without the optional `pypdf` dependency. Each configuration runs the installed suite and an isolated MCP startup probe.
- Windows with Python 3.12, the installed text core and desktop checks. macOS and individual agent applications are outside this matrix.

## Limits

Graph links require evidence and review. Scanned pages may need [OCR or external parsing](docs/guides/document-quality.md). CI makes no paid parsing requests. MCP permissions do not isolate a client with owner shell access. See [security](SECURITY.md) and [known limits](docs/reference/limitations.md).

## How to report a bug

Before opening an issue, please include:

1. Output of `warpbeam --version` and `warpbeam doctor`.
2. Minimal synthetic reproduction steps (never paste private documents, bearer tokens, or personal paths).
3. Expected behavior vs. actual JSON output and exit code.

Support is provided on a best-effort basis by the maintainer (**river233**).
