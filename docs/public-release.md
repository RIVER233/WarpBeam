# Historical release plan · v0.1.0

For 0.2.0a1 see [the local library](library.md).

Current release candidate: `0.1.0` (integrated from `rc1–rc15`). Start with the [bilingual homepage](../README.md), [real public showcase](showcase.html), [Python SDK](sdk.md), [independent benchmark](benchmark.md) and [systems report](systems.md). This local build also includes [edition review](editions.md), [assisted discovery](assisted-discovery.zh-CN.md), [persistent projects](project.zh-CN.md), the owner discovery lab and the [desktop panel](desktop.md). P0–P5 local offline checks and redaction audits are repeated on the integrated `0.1.0` scope before P6. Public author identity is `river233` with no email address.

Historical status for `0.1.0rc2` on 2026-12-13 is preserved below alongside the [compatibility record](compatibility.md), [timed walkthrough](walkthrough.md), [limitations](limitations.md) and [P5 audit](release-audit.md). Publication to GitHub or any package index remains a separate P6 maintainer decision.
The first audience is developers who need to verify passages in changing
local documents and reproduce retrieval decisions on their own machines.

## One promise to demonstrate

Starting with a clean installation, find fictional specimen EF-204,
verify 42 MPa, replace the document with the 46 MPa revision and show that
the original reference returns stale without replacement text. Withdraw it,
check that search excludes it and verify that EF-2040 remains readable.
Repeat the read path through a client. A reviewer should be able to follow
this story without an external account, pre-existing credentials, a model download or private data.

| Release surface | Commitment for 0.1 |
| --- | --- |
| Core | Linux, Python 3.11–3.13 with FTS5 after matrix verification. UTF-8, source events, SQLite, lexical search, revisioned references and bounded reads |
| Opt-in | PDF text layers with pinned reader. State page and extraction limits clearly |
| Preview | Single-user loopback HTTP, MCP stdio tools, versioned response schemas. Document compatible clients actually tested |
| Experiments | Synthetic benchmark and fixture vectors. Keep lexical default. Publish raw paired failures alongside scores |
| Deferred | Real embedding quality, OCR, stable agent graph traversal, distributed queues, multi-user hosting, native desktop integration and performance guarantees |

The public project owns contracts and examples. External source adapters
produce documented events and content-addressed objects. Keep personal
connectors, user documents, local settings, secrets and machine-specific
paths outside all release trees and history. Preserve Apache-2.0, river233
maintainership and the AI assistance disclosure in the README.

## Work packages and exit criteria

| ID | Scope and artifact | Acceptance evidence |
| --- | --- | --- |
| P0 · dev5 | Scope [agent grants](access.md) before freezing interfaces | Verify domain isolation, revocation races, stale approvals, rejection and rollback. Check credential handling and deployment boundaries |
| P1 · dev6 | Freeze schemas, add JSON request/response fixtures and migration notes for existing homes | Upgrade a dev3 copy, replay search/read/resolve, stale, withdrawal and malformed requests. Confirm read operations leave data unchanged |
| P2 · dev6 | Exercise a separate MCP client and complete installation coverage | Record client and protocol versions, discovery, read, stale, shutdown and clean stdout. Run Python 3.11, 3.12, 3.13 with and without PDF. Preserve six results and distinguish local from hosted runs |
| P3 · dev8 | Remove demo friction | Supply a wheel-only way to replay replacement and withdrawal in a disposable home. Time a clean walkthrough and record exact commands, output excerpts and one ranking regression |
| P4 · rc1 | Prepare repository and release materials | Add contribution, security reporting and support policies, changelog, architecture overview, short English and Chinese walkthroughs, limitations, dependency and license inventory |
| P5 · rc1–rc2 | Audit the release candidate | Inspect the full proposed Git history, author metadata, tracked files, fixtures, workflow permissions, dependency provenance and both archives. Review secret-scan findings manually. Verify a clean clone and archive installation outside the checkout |
| P6 · 0.1.0 | Separate publication decision | Freeze commit and artifact hashes, attach test matrix and known issues, review project name availability and obtain maintainer approval before any remote action |

P1 and P2 share the same fixtures. P3 can proceed independently. P4 and P5
require the final scope from P1–P3. A failed matrix cell, leaked private data,
different client evidence, stale text disclosure or an unreproducible demo
blocks the release. Narrow the advertised support matrix only with documented
evidence and a maintainer decision.

## Local release decisions · dev7

[ADR 007](decisions/007-release-policy.md) records the implementation and limits.
Owner controls now include a bounded policy audit, optional document allowlists
and a shared queue with duplicate suppression and revision conflicts. These
changes preserve the dev6 agent contract.

## Release candidate materials · 0.1.0rc1

P4 is complete locally. Repository governance (`CONTRIBUTING.md`, `SECURITY.md`,
`SUPPORT.md`, `CHANGELOG.md`, `THIRD_PARTY_NOTICES.md`), bilingual READMEs
(`README.md` and `README.zh-CN.md`), explicit limitations (`docs/limitations.md`),
reproducible terminal demo script (`docs/assets/demo.tape`), and the `wb1:`
reference protocol are in place and verified offline.

## Candidate rehearsal

1. Use a fresh Linux checkout with the pinned build and test dependencies.
   Run `./scripts/check.sh` in both dependency profiles and
   `python scripts/verify_dist.py --out <fresh-directory>` from the build environment.
   Retain the commit, environment, test counts and archive SHA-256 values.
2. Follow the [walkthrough](../README.md) and [interface guide](interfaces.md)
   with external networking disabled and local loopback enabled. Capture only
   fictional output. Confirm the installed executable runs outside the checkout.
3. Save `warpbeam evaluate --mode all` output. Check snapshot equality, 9
   answerable and 3 negative cases, per-query ranks and the Chinese regression.
   Keep the [fixture limitations](decisions/004-ranking.md) adjacent to numbers.
4. Rehearse recovery using a disposable database copy. Keep the previous
   software and data copy available. On incompatibility stop the rollout,
   preserve the failing fixture and reproduce before issuing a new candidate.

## Publication order

Start with a reviewed GitHub repository and tagged source release after
approval. A package index upload is a separate decision after install feedback
and name checks. Avoid promising hosted access. Consider paid integration
or support only after real users identify a repeated deployment need.

For a later model experiment, use a separately licensed corpus with held-out
annotations and explicit provider consent. Measure cold and warm latency,
cost, false hits and identifier failures at fixed snapshot and K. Compare
against lexical search before deciding whether a provider belongs in core.
