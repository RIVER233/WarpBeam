# Storage contract

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Query plans and recovery](systems.md) · [中文](storage.zh-CN.md) · [Protocol](../../src/warpbeam/storage.py) · [Conformance tests](../../tests/test_storage_contract.py)

SQLite is the only production backend. The protocol covers owner operations on source revisions. The SDK writes bytes and withdrawals through this boundary. Readers still require grants. The service, graph, review and vector projection use SQLite transactions directly. There is no generic DSN or remote switch.

| Operation | Required behavior |
|---|---|
| apply_bytes | Accept a validated event and immutable bytes, or None for withdrawal. Verify length and digest. Atomically publish the new head, passages, search projection and invalidation of obsolete vectors. Roll back everything on failure. |
| status | Resolve a domain and document to the last committed event. A tombstone retains its revision. |
| search | Use one consistent snapshot. Return only current sources with bound references. Keep stable order for ties. |
| resolve / read | Bind domain, document, revision, source digest and ordinal-sensitive passage digest. Reject foreign scope and stale versions. Never silently rebind. |

For competing writes, serialize each domain and document including absent keys. Reject older revisions as stale, identical replays as duplicate and conflicting same-revision writes as conflict. Perform inference outside the writer transaction. Before publication compare expected heads, model identity and prior projection generation. A reader must still hold its grant when a model returns. Every graph endpoint must remain visible.

## Adapter acceptance

Run `PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_storage_contract.py`. Implement the factories in SourceContract and ReaderContract for each adapter. Allocate a fresh namespace per test and return independent handles to that same namespace. Run the suite unmodified, plus the scope, graph, evidence and vector regression suites. Check binary references, status codes and idempotence exactly. Benchmark rank quality separately when tokenizers differ.

The two SQLite profiles exercise rollback journaling and WAL. They are not independent database products. PostgreSQL is the next candidate. Require a working integration with real transactions and restart checks before adding it to supported deployments. Keep vector indexes replaceable projections. Do not persist a second source of truth.
