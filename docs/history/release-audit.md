# P5 · WarpBeam 0.1.0 local release audit

[Archive · 历史资料](../README.md#archive) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

This historical record describes an earlier distribution. The browser demos have been retired. See [current checks](../../SUPPORT.md).

## Integrated 0.1.0 audit scope (2026-12-16)

Reviewed locally on Linux under WSL after integrating `rc1–rc15` into `0.1.0`.
This audit covers the expanded public surface: the zero-dependency SQLite core,
`agent/1` frozen transports (CLI, loopback HTTP, MCP stdio `2025-11-25`),
`discovery/1` and edition comparison (`edition pin/select/compare/review`),
typed Python SDK (`warpbeam.sdk`), bilingual offline HTML demos (`showcase.html`,
`editions.html`, `playground.html`), systems benchmark & crash-recovery harness
(`docs/systems.md`), and the independent 69-case benchmark report (`docs/benchmark.md`).

- **Offline installation matrix:** 6 isolated Linux cells (`CPython 3.11.15 / 3.12.3 / 3.13.11` × `basic / pdf` with pinned `pypdf==7.0.1`), loopback-only network namespace, **208/208** source tests and **208/208** installed tests with zero skips, plus `scripts/verify_dist.py` archive byte-equality, license, metadata and CLI/HTTP checks.
- **Upgrade & interoperability:** Read-only SHA-256 preservation and write-lifecycle upgrade rehearsal from `0.1.0rc15` to `0.1.0`, independent Python MCP SDK `2.0.0` (`2025-11-25`) verification (`scripts/verify_mcp.py`), installed `examples/sdk_quickstart.py`, and offline Chromium verification of all 5 local UI pages at 1200 / 768 / 375 px with zero network requests.
- **History & supply chain:** Redacted single-identity export (`river233`, no email address) scanned across all commits and reachable blobs for personal paths, private connectors, emails, and credentials; exact commit IDs and archive SHA-256 digests are recorded externally in the release bundle checksums (`SHA256SUMS`) prior to the separate P6 maintainer publication decision.
- **Explicitly unverified in local P5:** Hosted GitHub Actions execution, macOS, native Windows CI (optional local Windows Python 3.13 check documented for PowerShell), third-party desktop MCP hosts, human blind-review studies and remote LLM discovery gain.

---

# Historical P5 · WarpBeam 0.1.0rc2 local release audit

Reviewed on 2026-12-13, Linux under WSL. This record covers a local candidate.
Publication, tags, package name availability, hosted CI and third-party
desktop clients remain outside the decision. The [release plan](public-release.md)
requires maintainer approval at P6.

## Findings and disposition

| Finding | Evidence | Disposition |
| --- | --- | --- |
| RC1 could report a dev3 upgrade while running RC1 twice | The supplied wheel hash was correct but both reported versions were RC1. Without the installed package, the previous CLI failed to import. | Verify the known archive before execution, isolate Python, check the module loader and both versions. The [probe](../../scripts/verify_upgrade.py) and [tests](../../tests/test_upgrade.py) cover this failure. |
| Changed reference syntax | An old database opens, but its pre-release references fail with 422. | Keep the public `wb1:` format. [Migration procedure](../reference/compatibility.md#upgrading-a-local-home) requires rechecking identity. Replacement or withdrawal of a valid public reference still gives 409 without passage text. |
| Local author metadata | The original development history includes a personal contact address. | Only a separately reviewed, redacted export is eligible for publication. Compare every commit tree, message and date with the original. Keep the original history private. |
| Overstated reproduction claims | A single suite executes ten oversized requests. The SDK probe exercises one reader client. | Report the repeated test and the twenty HTTP fixtures separately. The [walkthrough timing](walkthrough.md) is a historical RC1 observation. |

## Verification matrix

Each cell ran source tests and then a second suite from an sdist with the
wheel installed into a new environment. External networking was disabled
during execution, with loopback enabled. Each cell passed 57 source and 57
installed tests with zero skips.

| CPython | SQLite | Basic | PDF with pypdf 7.0.1 |
| --- | --- | --- | --- |
| 3.11.15 | 3.50.4 | pass | pass |
| 3.12.3 | 3.45.1 | pass | pass |
| 3.13.11 | 3.51.0 | pass | pass |

Use a clean Linux clone and fresh environments. Stage the matching wheels
before disconnecting. Run the following per interpreter and profile with
`WHEELS` pointing to the local wheel directory. Set `PROFILE` to `basic`
or `pdf` and `OUT` to a new directory outside the checkout.

```sh
set -eu
python -m pip install --no-index --find-links "$WHEELS" --require-hashes -r ci.lock
set --
if [ "$PROFILE" = pdf ]; then
  python -m pip install --no-index --find-links "$WHEELS" --require-hashes -r ci-pdf.lock
  set -- --pdf-wheel "$WHEELS"/pypdf-7.0.1-*.whl
fi
PYTHON="$(command -v python)" ./scripts/check.sh
python -B scripts/verify_dist.py --out "$OUT" "$@"
sha256sum "$OUT"/*
```

The verifier compares extracted source, examples, documentation, scripts
and tests with the checkout, then checks wheel runtime files against source.
It checks license bytes and metadata and exercises CLI and loopback HTTP
outside the checkout. Hashes identify a specific build. Archives may differ
between builds due to timestamps.

## Independent checks

- The [contract suite](../../tests/integration/test_contract_v1.py) replays
  20 HTTP cases and checks eight tool schemas. The separate
  [MCP SDK probe](../reference/compatibility.md#independent-mcp-client) used SDK 2.0.0,
  protocol 2025-11-25 and a CPython 3.12 basic wheel. Discovery, five reader
  tools, replacement, revocation and clean shutdown passed.
- The [dev3 rehearsal](../reference/compatibility.md#upgrading-a-local-home) used the
  archived wheel locally. Read-only checks preserved the database hash.
  Only the copy received updates and withdrawal. The old wheel is excluded
  from the release and is required to reproduce this historical exercise.
- The [policy](../../tests/integration/test_policy.py) and
  [access](../../tests/integration/test_access.py) tests exercise competing
  approvals, document and domain isolation, revocation while waiting for
  a writer, rollback and bounded audit retention.
- Run `warpbeam evaluate --mode all` outside the clone. The six modes shared
  one snapshot, with nine answerable and three negative cases and zero
  negative hits per mode. For `han`, lexical ranked the target first and
  h2 ranked it second. This is a [synthetic fixture](../decisions/004-ranking.md).

## HTTP repetition

From a Linux checkout with Python 3.12, the following repeats the boundary
test 50 times in one process. Each run sends ten oversized requests and
checks the 413 status and JSON error. All 500 passed locally.

```bash
(
  cd tests
  export PYTHONPATH="$PWD/../src"
  python3 -B -m unittest $(printf 'integration.test_interfaces.Interfaces.test_transport_boundaries %.0s' {1..50})
)
```

## History and supply chain

Review the exact publication history, including paths, commit messages,
author and committer metadata, removed files, and all reachable blobs.
The local scan combined credential patterns, private path and connector
markers, high-entropy strings, email and URL checks with manual triage.
The original six commits contained 141 distinct file blobs. Flagged
content included scanner rules, ignored filenames, host links, synthetic
object names, test labels and variable names. No credential or private
document was identified in the reviewed content. This is a bounded review
and cannot prove absence of secrets.

The Git workflow (`.github/workflows/check.yml`) grants read-only contents,
disables checkout credential persistence and pins action revisions.
The three CI wheel hashes matched the [dependency inventory](../../THIRD_PARTY_NOTICES.md)
and upstream release records. The build and test stages use local wheels
after dependency preparation. The project license matched the
[Apache 2.0 text](https://www.apache.org/licenses/LICENSE-2.0.txt)
after whitespace normalization. Hosted workflow execution remains unverified.
