# Third-Party Notices and Dependency Inventory

WarpBeam is licensed under the **Apache License, Version 2.0** ([LICENSE](LICENSE)).

## Runtime dependencies (Core)

**None.** The core text workflow uses only the Python standard library (`>=3.11`) and Python's bundled SQLite3 module with FTS5 enabled.

## Optional runtime dependencies

| Package | Pinned Version | Extra | License | Purpose |
| --- | --- | --- | --- | --- |
| [`pypdf`](https://github.com/py-pdf/pypdf) | `7.0.1` | `.[pdf]` | BSD-3-Clause | Optional text-layer PDF page extraction. Not installed or required for plain-text workflows. |

When redistributing wheels or bundles containing `pypdf`, preserve its BSD-3-Clause copyright notice, conditions, and disclaimer per its upstream `LICENSE`.

## Build and installation tools

| Package | Pinned Version | Scope | License | Purpose |
| --- | --- | --- | --- | --- |
| [`pip`](https://pypi.org/project/pip/26.3/) | `26.3` | `ci.lock` | MIT | Install and verify packages in CI. |
| [`setuptools`](https://github.com/pypa/setuptools) | `84.2.1` | `pyproject.toml` / `ci.lock` | MIT | PEP 517 build backend for sdist and wheel generation. Not required at runtime. |

The CI lock files pin the universal wheel digests for
[pip](https://pypi.org/pypi/pip/26.3/json),
[setuptools](https://pypi.org/pypi/setuptools/84.2.1/json) and
[pypdf](https://pypi.org/pypi/pypdf/7.0.1/json). The PDF lock applies to
verification only. The public extra pins the package version.

## External verification probes (not shipped or required)

| Package | Tested Version | Scope | License | Purpose |
| --- | --- | --- | --- | --- |
| [`mcp`](https://github.com/modelcontextprotocol/python-sdk) | `2.0.0` | Optional `scripts/verify_mcp.py` probe | MIT | Independent MCP client interoperability check only. WarpBeam's MCP stdio server uses Python stdlib only. |

## Public text excerpts used in offline showcase

| Source | Scope | License / Terms | Attribution |
| --- | --- | --- | --- |
| IETF RFC 9110, RFC 7231, RFC 7230, RFC 3864, RFC 6749, RFC 6750, RFC 9700 | Short verbatim clause excerpts in `examples/public_editions.py`, `docs/showcase.html` and `src/warpbeam/library.py` (`library --demo`) | IETF Trust Legal Provisions (BCP 78 / RFC 5378) verbatim excerpts with attribution | Copyright (c) IETF Trust / The Internet Society and the persons identified as the document authors. |
| arXiv `1810.04805` v1 & v2 abstract metadata (BERT) | Five-sentence abstract comparison in `examples/public_editions.py` and `docs/showcase.html` | CC0 1.0 Public Domain Dedication (arXiv metadata) | Jacob Devlin, Ming-Wei Chang, Kenton Lee, Kristina Toutanova (2018–2019), `arXiv:1810.04805`. |

## Explicitly excluded packages

Copyleft PDF engines, external vector databases, personal bibliography connectors, and hosted LLM SDKs are excluded from this repository and its distributions.
