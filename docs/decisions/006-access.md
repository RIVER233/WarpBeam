# 006 · Scoped delegation before schema freeze

A read-only loopback listener allowed any local client to query every
domain. Adding an admin switch to that listener would also share mutation
rights. A client-supplied role or domain cannot establish identity. The
owner therefore grants a single domain to a short-lived random credential.
Reader and manager are templates. Direct actions require explicit selection.
Approval and policy administration remain outside both agent transports.

```mermaid
flowchart TD
  U[Owner CLI] --> G[Grant with domain and expiry]
  G --> T[Trusted client launcher]
  T --> S[HTTP or MCP]
  S --> A{Live grant?}
  A -->|no| D[Deny]
  A -->|yes| R[Domain-bound reads]
  A -->|manager| W{Direct create or update?}
  W -->|yes| C[Recheck grant and revision under lock]
  W -->|no| P[Stage immutable request]
  P --> I[Owner inspects exact request]
  I -->|approve| C
  I -->|reject| X[Clear staged text]
  C -->|valid| B[Commit head, index and decision together]
  C -->|expired or stale| D
```

A self-contained signed token would need revocation state for immediate
invalidation. Local SQLite already serializes writes. Keeping grants and
changes there makes authorization, source mutation and decision recording
one transaction. No external cache or identity service is required.
Manager requests cannot select a filesystem path. A destructive withdrawal
always passes through the owner. The server validates the original payload
digest and expected revision again at approval.

Filtering after retrieval can disclose changes outside a grant. Even SQL
filtering alone leaves global FTS5 ranking statistics. The preview rebuilds
a temporary FTS projection from permitted tokens for each scoped lexical
search. Document fingerprints, candidate selection and vector cache reuse
are scoped as well. This trades latency for isolation on small collections.
For larger deployments measure per-domain persistent indexes. Timing and
resource contention remain observable on a shared host.

The tests retain a false-positive vector collision as a counterexample.
A query present only in another domain can match unrelated local text.
The isolation assertion compares actual ranked evidence and snapshot
before and after the foreign write. Other tests interleave revocation
before the writer lock, inject an indexing failure during approval and
check stale, duplicate and denied requests.

Design references include the OWASP [authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html),
[transaction authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Transaction_Authorization_Cheat_Sheet.html)
and [MCP stdio credential guidance](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization).
See the [operator guide](../reference/access.md) for limits and deployment assumptions.
