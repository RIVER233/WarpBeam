# WarpBeam in diagrams

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Storage contract](storage.md) · [Query plan and recovery](systems.md) · [数据库实验](systems.zh-CN.md)

## What persists across conversations

```mermaid
flowchart LR
    F[Source files] --> P[Stage and review]
    P --> D[(SQLite heads, text/1 and FTS5)]
    D --> S[Scoped evidence and range reads]
    S --> A[Agent in your client]
    A -->|Propose quoted links| R[Review]
    R --> G[Reviewed links]
    G --> S
    A -->|Claim graph and anchors| C[Report and asset audit]
    D --> C
    C --> A
    F -->|Explicit local bindings| S
    A -->|Save sealed record| M[(Scoped notebook)]
    M -->|Read and recheck inputs| S
```

The client owns the conversation, graph rendering and report. WarpBeam checks access, resolves revision-bound passage references (`wb1:`) and normalized text anchors (`anchor/1`), and returns structured evidence. An [audit](../guides/reports.md) expands direct and transitive claim dependencies (`depends_on` → `basis`) against the current reader scope. An [edition comparison](../guides/editions.md) uses a pinned report and an explicit replacement scope. Reviewed links require visible endpoints and visibility of every attached input. Matching a quote alone cannot validate an inference.

The trusted source interface can publish directly. For user files, see [staging and review](../guides/library.md). For an executable example, [follow OAuth citations through a backup and restore](../../examples/evidence.py).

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
    R --> P[Revision-bound passages]
    R --> T[Canonical text and anchor/1 ranges]
    L --> DB[(SQLite)]
    H --> DB
    P --> DB
    T --> DB
    V --> W[Manager change policy]
    W --> DB
    S -.-> O[Optional diagnostics on stderr]
```

The [reader contract](evidence.md) defines reference identity. The
[ranking experiment](../decisions/004-ranking.md) records why lexical search
remains the default. The [evaluation diagram](../decisions/003-evaluation.md)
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
[revision ordering](../decisions/001-source.md), [publication failures](../decisions/002-evidence.md)
and [read transactions](../decisions/005-interfaces.md).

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
[grant and approval diagram](../decisions/006-access.md) and the
[operator guide](access.md). The deployment must keep the owner shell
and database outside the agent's control.


## Canonical text and chunk-independent anchors

New indexed extractions store two separated layers inside the same SQLite transaction:

1. **Approved normalized text (`text/1`):** Ordered source blocks (`text_blocks`) and a deterministic `representation_id` (`representations`) derived from document key, source SHA-256, extraction recipe and block content.
2. **Replaceable retrieval projections (`chunk/1`):** Passage windows (`passages`, FTS5 tables, optional vectors) linked back to normalized coordinates through verified `window_spans` and a `mapping_digest`.

Opt-in range operations (`read_continuous`, `locate_evidence`, `resolve_anchor` via `ScopedReader` or `mcp --continuous`) operate on the normalized text layer using 0-based Unicode code-point offsets. A quote within one source block can span multiple retrieval windows and produce an `anchor/1` independent of chunk boundaries. `report/2` and `knowledge/3` pin those anchors and share transitive `depends_on` → `basis` dependency expansion, checking each referenced source at most once per transaction while reusing at most one verified document on a pooled reader connection. Rebuilding retrieval windows or changing search engines leaves `anchor/1` intact; a new revision or withdrawal fails closed with `stale`, and a re-extraction that alters normalized blocks fails closed with `representation_changed`. Legacy libraries without `representations` remain readable through `wb1:` passages and report `unmapped` on range calls.

## Shared evidence, independent decisions

The SDK and MCP share the same retrieval engines and asset audit. In-place texts are reopened into an ephemeral view. The host can reuse passage vectors within that MCP session. Neither vectors nor a saved claim can resolve a missing original. The owner may separately authorize a [notebook](../guides/agent-memory.md) to persist portable records in the library. Each revision names its predecessor. Vault verification checks record digests and continuity. Restore revokes grants and clears local file bindings.

Saving a record does not submit a proposal. A usefulness assessment does not publish a link. A reviewer can accept an independently submitted finding after its evidence is checked. An accepted edge pins the supplied record, so revising a notebook cannot rewrite an earlier decision. External search engines own their indexes. An explicit [source map](../../examples/external_hits.py) binds their result IDs to authorized evidence in one snapshot.
