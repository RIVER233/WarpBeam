# 007 · Release policy for local agents

The dev6 agent contract stays in place. The owner CLI now supports narrower
grants, a shared review queue and a bounded record of policy transitions.

## Document grants

A domain can contain both work in progress and a document approved for review.
Use repeated --doc arguments to name the exact logical IDs a credential may
reach. The filter follows new revisions. It also constrains future creates,
so a delegated importer can reserve a small set of names. Existing grants
retain their original scope. Issue a replacement and revoke the old grant
when narrowing access.

The grant digest has a distinct prefix for restricted credentials. Older
authenticated servers looking for plain digests cannot accept these tokens.
A missing allowlist denies use. Never run old binaries on a live upgraded home.
Each scoped read builds a connection-local view over permitted heads.
Candidate selection, BM25 statistics and snapshot hashing use that view.
Read and resolve reject unlisted IDs before distinguishing missing from stale.
Submission and approval independently check the target. No separate
document policy service or inherited permissions are required.

## Several agents, one decision per base revision

```mermaid
sequenceDiagram
    participant A as Manager A
    participant B as Manager B
    participant Q as Local queue
    participant O as Owner
    A->>Q: Update revision 1
    B->>Q: Withdraw revision 1
    A->>Q: Retry identical update
    Q-->>A: Same pending ID
    O->>Q: Approve B
    Q->>Q: Lock, recheck, publish revision 2
    Q->>Q: Mark A conflict and clear staged text
    Q-->>O: Commit decision and audit events
    O->>Q: Approve A
    Q-->>O: Conflict
```

Separate MCP processes can submit concurrently to one home. The loopback
listener still handles requests serially. SQLite serializes writes across
processes. The first successful decision wins, irrespective of submission
order. Compare proposals manually. There is no automatic merge, distributed
scheduler or guarantee that a retried direct write will succeed. After a
conflict, read the current revision and submit a fresh proposal if appropriate.

## Diagnostics and retention

Keep optional stderr request diagnostics for failed requests and latency.
Use transactional SQLite triggers for committed grant, revocation and change
transitions. The audit ring stores the newest 1000 sequence numbers with
Unix time, event kind and grant/change IDs. It deliberately omits bodies,
query strings, credentials, document IDs and agent labels. Authorized owners
can correlate IDs with access list and history. These existing tables have
separate retention and may contain sensitive metadata. No audit backfill,
tamper-proof guarantee, external logging service or secure erasure is implied.

Pending text is cleared on terminal transitions. Expiry and unrelated CLI
source changes are reconciled lazily on queue/history inspection, proposal
submission and successful decisions. There is no background sweeper.
After restoring a backup, review grants and pending changes before serving.

See [operator commands](../reference/access.md) and [policy regression tests](../../tests/integration/test_policy.py).
