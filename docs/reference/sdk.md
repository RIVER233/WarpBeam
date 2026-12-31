# Python SDK · `warpbeam.sdk`

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Evidence notebooks · 跨会话记忆](../guides/agent-memory.md) · [Python example](../../examples/agent_memory.py)

[Choosing a tool](../guides/projection.md#choosing-a-tool) · [Read a physical page](read-page.md)

The `warpbeam` package exposes a typed, zero-dependency Python SDK backed by the same SQLite evidence core and permission checks as the CLI, loopback HTTP server and MCP stdio transport.

## Design boundary

For current main see [page a document inventory](../capabilities.md#inventory-a-library). Use `reader.list_documents(offset=..., listing_id=...)` with an unchanged query. The v0.3.0 wheel supports only `query` and `limit`.

- **`WarpBeam(home)`** is the **trusted owner handle** for ingesting revisions, recording withdrawals, issuing/revoking grants and pinning edition selections. Keep it outside untrusted agent code.
- **`ScopedReader`** (`wb.reader(token)`) is the **scoped handle with read access by default** bound to one bearer grant. It enforces domain and document allowlists, hides unauthorized BM25 statistics, never leaks tokens in `repr()` and raises typed fail-closed errors.

## Quickstart

```python
from pathlib import Path
from warpbeam import ConflictError, StaleEvidenceError, UnauthorizedError, WarpBeam

from tempfile import TemporaryDirectory

with TemporaryDirectory() as tmp, WarpBeam(tmp) as wb:
    wb.ingest_text("std", "doc-a", 1, "Check every quarter.\n\nKeep local backup.")
    grant = wb.grant("assistant", "std", documents=["doc-a"])
    reader = wb.reader(grant["token"])

    hit = reader.search("quarter")["results"][0]
    passages = reader.read(hit["ref"], limit=10)["passages"]
    refs = [p["ref"] for p in passages]

    pinned = wb.pin_edition(
        "ops",
        refs,
        [{"id": "cadence", "requires": [0]}, {"id": "backup", "requires": [1]}],
        reviewer="owner",
        published="2025-01-01",
    )

    wb.ingest_text("std", "doc-a", 2, "Check every month.\n\nKeep local backup.")
    # Old revision fails closed without leaking replacement text:
    # reader.resolve(refs[0]) -> raises StaleEvidenceError (HTTP 409)

    v2_ref = reader.search("month")["results"][0]["ref"]
    wb.select_edition(
        pinned["project"],
        expected=1,
        reviewer="owner",
        relation="revision",
        target=v2_ref,
        scope=[0, 1],
        published="2026-01-01",
        effective_from="2026-02-01",
    )
    diff = reader.compare_edition(pinned["project"], as_of="2026-02-01")
    # cadence -> "first", backup -> "verify"
```

Run the full self-contained example with `python3 examples/sdk_quickstart.py`.

## Exceptions

| Exception | Typical status | Trigger |
| --- | ---: | --- |
| `StaleEvidenceError` | `409` | Cited revision was superseded, withdrawn or restored at a newer revision (never returns replacement text). |
| `UnauthorizedError` | `401` / `403` | Invalid, expired, revoked token, wrong role or document outside allowlist. |
| `ConflictError` | `409` | Stale `ticket` on `review_edition` or out-of-date `expected` sequence on `select_edition`. |
| `ValidationError` | `422` / `404` | Closed-schema argument/identifier violation or missing grant ID on `revoke`. |
| `WarpBeamError` | any | Base class carrying `.code`, `.status` and `.payload`. |

## Agent framework tool wiring

`ScopedReader.tool_specs()` returns static schemas for `describe`, `search`, `read`,
`resolve`, `audit_evidence`, `audit_report` and `compare_edition`. Add
`include_graph=True` for graph and paper tools. Always check MCP `tools/list`
for the active session, including optional `search_passages` and `resolve_evidence`.

The tool schema for `investigate_evidence` uses MCP defaults of two hops and five
results. The Python method `reader.investigate` defaults to one hop and three
results. When mapping the tool to Python, pass both arguments explicitly, for
example `reader.investigate(ref, hops=1, limit=3)`. Each result has its own
`hops` and `path`. Use `reader.evidence_paths` to inspect stored links, including
direct `neighbors` when the two-hop status is `no_path`.

## 0.2.0a1–0.2.0a7 migration

Reader calls to `review_edition` return 403. Use `wb.review_edition(token, project, as_of=..., reviewer=..., ticket=..., claim=..., decision=...)` in trusted owner code with a scoped reader token and fresh ticket. Text ingestion writes directly in the SQLite transaction without an additional objects copy.

To opt in to graph reads, call `wb.enable_graph(grant["id"])` on a reader grant, then `reader.evidence_paths(start="Authorization Grant")`. For zero-model cross-document candidate discovery strictly within the reader's allowlist, call `wb.sync_candidates(domain)` (optional owner pre-index) and `reader.discover_candidates(ref=..., query=..., limit=10)` (always read-only, never auto-enters the approved graph). Include both graph schemas with `reader.tool_specs(include_graph=True)`. For optional cheap-LLM proposal drafting with fail-closed verbatim verification, see `warpbeam.llm_extract.propose_from_reader(...)`. See the [library guide](../guides/library.md).
