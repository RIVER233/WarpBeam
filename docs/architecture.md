# WarpBeam in diagrams

## Product direction and implementation boundary

Researchers should be able to trace a prediction through its assumptions to the documents that motivated it. The local journal implements this workflow experimentally. [Report checks](reports.md) can also use a caller-supplied mapping independently. The request and transaction diagrams below describe the existing core.

```mermaid
flowchart LR
    A[Files and records] --> B[Private staging and owner review]
    B --> C[Revisioned evidence]
    C --> D[Scoped links and claims]
    D --> E[Hypothesis and test plan]
    R[Versioned rules] --> E
    E --> F[Independent observations]
    F --> B
```

The trusted source interface currently publishes directly. The [local graph experiment (中文)](graph-v1.zh-CN.md) adds reviewed links and two-hop reads. [User ETL (中文)](import-quality.zh-CN.md) includes an [owner CLI prototype (中文)](import-owner.zh-CN.md) for preflight, review and guarded publication. [Decision 008 (中文)](decisions/008-discovery.md) separates observations, researcher-supplied assumptions and predictions. External tools supply tests and candidate interpretations. A hypothesis cannot serve as its own evidence.

## How a request reaches evidence

```mermaid
flowchart TB
    CLI[Owner CLI reads] --> S
    HTTP[Loopback HTTP] --> A[Authenticate grant]
    MCP[MCP stdio] --> A
    A --> S[Shared service]
    S --> V[Validate arguments and scope]
    V --> R[Retrieval and verification]
    R --> L[SQLite FTS5]
    R --> H[Experimental hybrid ranking]
    R --> P[Revision-bound pages]
    L --> DB[(SQLite)]
    H --> DB
    P --> DB
    V --> W[Manager change policy]
    W --> DB
    S -.-> O[Optional diagnostics on stderr]
```

The [reader contract](evidence.md) defines reference identity. The
[ranking experiment](decisions/004-ranking.md) records why lexical search
remains the default. The [evaluation diagram](decisions/003-evaluation.md)
shows how the test corpus stays independent of user changes.

## A document changes between pages

```mermaid
sequenceDiagram
    participant A as Agent
    participant S as WarpBeam
    participant D as SQLite
    A->>S: read(ref V1, offset=0, limit=1)
    S->>D: Verify V1 and fetch page in one transaction
    S-->>A: Passage and next_offset 1
    D->>D: Commit document revision V2
    A->>S: read(ref V1, offset=1, limit=1)
    S->>D: Verify the same anchor
    D-->>S: Revision differs
    S-->>A: 409 stale, no passage
```

An update to another document leaves the anchor valid. See
[revision ordering](decisions/001-source.md), [publication failures](decisions/002-evidence.md)
and [read transactions](decisions/005-interfaces.md).

## Who can change the corpus

```mermaid
flowchart LR
    subgraph Agents
        A[Research assistant]
        B[Curator]
    end
    subgraph TrustedHost[Trusted host]
        C[Grant enforcement]
        R[Scoped reads]
        D[Owner review]
        W[Revalidate under writer lock]
        E[(Evidence and decisions)]
    end
    A -->|Reader| C
    B -->|Manager| C
    C --> R --> E
    C -->|Proposed change| D
    C -->|Delegated create or update| W
    U[Owner CLI] --> D
    D -->|Approve| W --> E
```

Withdrawal always requires approval. Follow a request through the
[grant and approval diagram](decisions/006-access.md) and the
[operator guide](access.md). The deployment must keep the owner shell
and database outside the agent's control.
