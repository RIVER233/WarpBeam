# Agent contract and compatibility record

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

## Current support · 当前支持

| Environment · 环境 | Tested profile · 验证范围 |
| --- | --- |
| Linux CPython 3.11–3.13 | Installed text and PDF wheels, CLI and MCP |
| Windows CPython 3.12 | Installed text core, desktop and isolated MCP launch |

For [v0.3.0 CI](https://github.com/RIVER233/WarpBeam/actions/runs/52765221506) the plain token reader lists four tools. New fixed reader profiles list six. Check the [capability matrix](../capabilities.md) for opt-ins. The frozen `agent/1` fixture remains unchanged.

正式版的工具数量取决于授权与启动方式。0.3.1 新增的列表分页和能力检查见[中文说明](../capabilities.zh-CN.md)。实际宿主需单独验证。

The matrix below is the historical dev6 run on Linux, starting from dev5.
See the historical [RC2 audit](../history/release-audit.md) and [archived release plan](../history/public-release.md). For current checks see [GitHub Actions](https://github.com/RIVER233/WarpBeam/actions).

## P1 · Contract baseline

[agent-v1.json](../../tests/contracts/agent-v1.json) records the eight
tool input schemas and twenty ordered HTTP exchanges against the fictional
demo. The [replay test](../../tests/integration/test_contract_v1.py) serves
a real loopback endpoint. It uses fresh reader and manager grants for
the lab domain. The anonymous case omits credentials. The manager has
no direct actions. The updated and withdrawn states apply the second
and third example events respectively.

The boundary covers the closed input keys and types, required arguments,
HTTP status, successful and failed response fields, reference identity,
document revision, page information, ranking order and null semantics.
The body schema names remain describe/1, search/1, read/1, resolve/1 and
change/1. Error objects and the unsupported explore probe also have fixtures.
For the same arguments and grant, MCP carries the application body in
structuredContent and serialized text. MCP uses isError for application
failure. A pending change is a successful submission awaiting a decision.

The fixture normalizes build version and generated request IDs after checking
them. It allows rounding differences at 12 decimal places for the single
lexical score. Snapshot and reference values apply to these exact inputs.
Do not treat arbitrary scores, latency, experimental vector traces or
the internal database layout as stable API promises.

For a breaking change, introduce a new contract revision and route or tool
version, provide an explicit upgrade path and retain the old replay while
it is supported. Review additive fields against the examples deliberately.
Tests never overwrite the checked-in baseline.

## Upgrading a local home

1. Stop all old servers and writers. In particular, stop any dev4 listener
   before exposing the replacement. Previous unauthenticated clients need
   [new grants](access.md).
2. Make a private backup of the entire stopped home including any SQLite
   sidecars. Work on a copy. Keep the prior executable for recovery.
3. Install the candidate in a separate environment. Specify the copied home
   explicitly with `--home`. The dev3 source and index tables are readable
   directly. The public reference format changed at RC1. A pre-release
   `ef1:` reference returns `422 unresolved` (exit 2) on both read and resolve.
   Search the copy, then verify the domain, document, revision, object and
   passage digests before accepting a new `wb1:` citation. If any field changed,
   retain the old citation as unresolved. Never silently relink a quotation.
   For current `wb1:` references, check read and resolve directly. The first
   owner access command creates the grant and change tables if absent. Existing grants in a copied home remain
   sensitive. Review or revoke them before restarting.
4. For rollback, stop the candidate, preserve the failing copy and use the
   previous executable with its matching backup. Reconcile any subsequent
   writes separately. Never run two versions against a live home.

The automated rehearsal executes a trusted archived wheel only in a
disposable directory. It verifies the archive digest, module origin and both
versions, creates a dev3 demo, copies the closed database, checks unchanged hashes after reads, initializes grants, updates and
withdraws the copy and verifies that stale references disclose no text.
It also rejects a malformed reference. The original database remains intact.

```sh
python -B scripts/verify_upgrade.py "$DEV3_WHEEL" "$CANDIDATE_CLI"
```

The local dev3 wheel used here had SHA-256
`be6d325ff5087ecd7450b6493ec73e1ac9bf37f9f59cae623f5bf200444f4cd0`.
The archive is a local prerequisite and is excluded from distributions.

## P2 · Installation matrix

Each row used a separate environment with pip 26.3 and setuptools 84.2.1.
External networking was disabled during the runs, with only loopback
enabled. Each profile ran the source suite, built an sdist and a wheel
from that archive, installed it offline in a new environment with its
matching PDF profile and replayed the installed tests and CLI/HTTP checks.

| CPython | SQLite | PDF package | Source tests | Installed suite and smoke |
| --- | --- | --- | ---: | --- |
| 3.11.15 | 3.50.4 | absent | 46 passed | passed |
| 3.11.15 | 3.50.4 | pypdf 7.0.1 | 46 passed | passed |
| 3.12.3 | 3.45.1 | absent | 46 passed | passed |
| 3.12.3 | 3.45.1 | pypdf 7.0.1 | 46 passed | passed |
| 3.13.11 | 3.51.0 | absent | 46 passed | passed |
| 3.13.11 | 3.51.0 | pypdf 7.0.1 | 46 passed | passed |

Run the appropriate pair in an environment with the matching profile.
Use a fresh output directory when retaining the candidate artifacts.

```sh
PYTHON="$(command -v python)" ./scripts/check.sh
python -B scripts/verify_dist.py --out "$NEW_ARTIFACT_DIR"
# In the PDF environment, run the source suite again and pass the local wheel.
python -B scripts/verify_dist.py --pdf-wheel "$PYPDF_WHEEL"
```

## Independent MCP client

Python MCP SDK 2.0.0 in a separate Python 3.12 environment negotiated
2025-11-25 with the installed dev6 basic executable on CPython 3.12.3.
Discovery returned the five reader tools and matching input schemas.
Search, bounded read, resolution, live replacement, stale rejection,
in-session revocation and shutdown passed. The SDK logged no framing
warnings and the server emitted no stderr diagnostics. The raw stdio tests
also check response counts and parse each stdout frame. The SDK is only
needed for this probe. No SDK dependency ships in the server.

```sh
# Run from the source tree with mcp==2.0.0 installed in the client environment.
python -B scripts/verify_mcp.py "$CANDIDATE_CLI"
```

This checks one SDK and a reader workflow. Management operations are covered
by local protocol tests. Desktop applications, hosted CI, other SDK versions
and macOS deployments remain unverified in this historical run. See [RC3 desktop checks](../guides/desktop.md).
