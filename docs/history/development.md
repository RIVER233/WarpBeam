# Development history · dev1–0.1.0rc2

[Archive · 历史资料](../README.md#archive) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

Each milestone below records a design question, its implementation and the
local test count at the time. These are development checkpoints. Several
checkpoints share a Git commit. For current behavior see the
[architecture diagrams](../reference/architecture.md) and [operator guide](../reference/access.md).

| Milestone | Engineering question | Decision and diagrams | Tests |
| --- | --- | --- | ---: |
| dev1 | Can a quote survive unrelated changes without silently switching revisions? | [Source ordering](../decisions/001-source.md) and [atomic indexing and reference checks](../decisions/002-evidence.md) | 18 |
| dev2 | How can another developer reproduce a retrieval miss? | [Rebuild the fictional benchmark in isolation](../decisions/003-evaluation.md) | 21 |
| dev3 | What can recall hide? | [Compare six ranking policies](../decisions/004-ranking.md). The Chinese example lost first place while retaining recall. | 28 |
| dev4 | What happens when a document changes between pages? | [Bind pagination to the original reference](../decisions/005-interfaces.md) across CLI, HTTP and MCP. | 34 |
| dev5 | Which actions may an agent take on the owner's behalf? | [Grant a domain and review individual changes](../decisions/006-access.md). This superseded anonymous dev4 access. | 43 |
| dev6 | Will upgrades and independent clients preserve the contract? | [Freeze example exchanges and rehearse an upgrade](../reference/compatibility.md). | 46 |
| dev7 | What if two agents change the same revision? | [Limit document scope and serialize approval](../decisions/007-release-policy.md). | 52 |
| dev8 | Can a new user replay replacement, withdrawal and ranking from the wheel alone? | [Bundle examples, one-command walkthrough and readable UTF-8 CLI](walkthrough.md). | 55 |
| 0.1.0rc1 | Is the repository ready for public release review? | [Freeze `wb1:` references, bilingual READMEs, limitations and third-party notices](../../CHANGELOG.md). | 55 |
| 0.1.0rc2 | Did the old binary actually run? | [Verify upgrade provenance and installed contents](release-audit.md). | 57 |

## RC2 · Prove which version ran

The RC1 upgrade rehearsal reported success with the same version at both ends.
After the rename, Python could find the installed candidate while trying to
start the previous CLI. The [probe](../../scripts/verify_upgrade.py) now starts
an isolated interpreter without site packages, validates the wheel digest
and module origin, and checks both versions. [Regression tests](../../tests/test_upgrade.py)
cover a wrong archive and a misleading version. See the [release audit](release-audit.md).

## dev6 · Test the interface from outside the package

The first installation check always installed the basic wheel, even when
source tests exercised PDF support. The revised check carries the selected
profile into a clean environment and verifies dependency detection there.

```mermaid
flowchart LR
    F[20 fixed exchanges] --> H[HTTP replay]
    F --> S[SDK discovery schemas]
    D[dev3 wheel] --> C[Closed demo database copy]
    C --> U[Check references and read-only checksum]
    U --> V[Replace and withdraw]
    P[Python 3.11 / 3.12 / 3.13] --> B[Basic or PDF]
    B --> A[Build sdist then wheel]
    A --> I[Install in clean environment]
    I --> H
    I --> S
    I --> U
```

The [contract fixture](../../tests/contracts/agent-v1.json) stays fixed during
tests. The [upgrade probe](../../scripts/verify_upgrade.py) and
[SDK probe](../../scripts/verify_mcp.py) run separately from the six build
profiles. See the [compatibility record](../reference/compatibility.md) for exact versions.

## dev7 · Keep decisions consistent across agents

The first concurrent retry test produced two request IDs for one proposal.
The queue now reuses an identical pending request under the same grant.
A different grant keeps its own request, even for identical content.

```mermaid
flowchart TD
    G[Grant] --> D{Document list?}
    D -->|Yes| L[Exact IDs within domain]
    D -->|No| W[Whole domain]
    L --> R[Apply scope before ranking and hashing]
    W --> R
    L --> M[Check manager action and target]
    W --> M
    M -->|Review| Q[Reuse or stage pending request]
    M -->|Direct create or update| T[Writer transaction]
    Q -->|Owner approval| T
    T --> V{Grant and revision valid?}
    V -->|Yes| C[Commit head, index and decision]
    C --> X[Close competing requests as conflicts]
    V -->|No| N[Reject write]
```

The winning change, competing decisions and audit events commit together.
A failed index write rolls back the transaction. The audit retains the most
recent 1,000 policy events. Separate change history has its own retention.
See the [two-agent sequence](../decisions/007-release-policy.md) and
[regression tests](../../tests/integration/test_policy.py).

On Linux, all six dev7 source profiles passed 52 tests each. The matching
offline installation checks passed. The dev3 upgrade and independent Python
MCP SDK 2.0.0 probes passed against the dev7 basic wheel. A separate exercise
used two MCP processes and two owner CLI processes against one revision.
One decision committed, one conflicted, and the pending queue was empty.
These results cover local execution. Hosted CI remains unverified.

### Release check · intermittent HTTP 413

An oversized POST sometimes received a TCP reset before the client could
read the 413 response. The original test reproduced this in 3 of 25 runs.
A write-side shutdown alone still failed under repeated requests. The
handler now finishes the error response and drains in-flight bytes for at
most 100 ms and 128 KiB. The JSON input limit remains 64 KiB. The strengthened
test verified the status and body on 500 consecutive oversized requests.

## dev8 · Remove first-use and demo friction

Installing the wheel outside a source checkout previously broke halfway through
the README because `examples/2-upsert.json` only shipped in the sdist. CLI JSON
also escaped non-ASCII snippets as `\uXXXX`, lacked `--version`, and reported
missing manifest files as `storage_error`.

`warpbeam demo` now supports `--walkthrough` (disposable-home replay of init,
replacement, `409 stale`, withdrawal and the 6-mode ranking regression in ~0.2 s)
and `--export DIR` (idempotent wheel export matching `examples/` byte-for-byte).
CLI output now writes readable UTF-8 on UTF-8 terminals, adds `--version` and
`--pretty`, and maps missing manifests to `missing` (exit 4) without changing
the frozen HTTP/MCP `agent/1` contract or `fixture.json` digest. See the
[timed walkthrough](walkthrough.md).
