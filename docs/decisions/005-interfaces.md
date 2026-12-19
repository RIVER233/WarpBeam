# 005 · Revision-bound pages across three transports

A search result can outlive the revision that produced it. A client fetching
the second page by document ID alone could silently cross into a replacement.
A global snapshot cursor would also reject pages after unrelated changes.
The existing reference already identifies the source, document, revision,
object and anchor. Reuse it with a document-relative offset.

```mermaid
flowchart TD
  C[CLI] --> S[Shared read service]
  H[Loopback HTTP] --> S
  M[MCP stdio] --> S
  S --> V[Validate operation and arguments]
  V --> T[SQLite read transaction]
  T --> R{Anchor still current?}
  R -->|yes| P[Verify each page passage]
  R -->|no| X[Status only]
  P --> O[Return page and next offset]
  S -.-> L[Optional counters on stderr]
```

The following records the dev4 decision. [ADR 006](006-access.md) supersedes
the owner-only change path for delegated operations in dev5.

A single transaction covers verification and fetching. The service opens
the database in read-only mode. An absent home uses an empty in-memory
schema. Search, read and resolve never accept a filesystem path. Only
the operator's CLI can modify the corpus.

A second issue appeared in validation. A new Linux network namespace
also disables loopback. Mocking HTTP would hide framing and disconnect
bugs. CI enables only its own loopback before running tests as the runner
user. Integration tests compare actual CLI and MCP processes against an
ephemeral HTTP listener, including errors and updates during service uptime.

One process handles requests sequentially. This keeps the bounded vector
cache local and avoids sharing an unsynchronized budget across workers.
Usage and timings can differ between clients while references, scores and
ordering agree. A multi-user service would need an authorization model,
concurrency limits and isolation tests before changing this boundary.
