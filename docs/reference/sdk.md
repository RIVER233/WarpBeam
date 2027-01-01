# Python SDK · `warpbeam.sdk`

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Evidence notebooks · 跨会话记忆](../guides/agent-memory.md) · [Python example](../../examples/agent_memory.py)

[Choosing a tool](../guides/projection.md#choosing-a-tool) · [Read a physical page](read-page.md)

The `warpbeam` package exposes a typed, zero-dependency Python SDK backed by the same SQLite evidence core and permission checks as the CLI, loopback HTTP server and MCP stdio transport.

## Continuous text and exact quotes

Use a context-managed reader or opt into `warpbeam mcp --continuous` with a reader grant.
The default tools and the passage offsets of `read` are unchanged. Earlier 0.3.x wheels do not
include these methods; existing documents without an origin map report `unmapped`. See the [example](sdk.zh-CN.md).

1. Open `read_continuous(ref, start=0)` for the beginning, or omit start for the hit.
   Continue using the returned next_start, representation_id and snapshot_id together.
   Check blocks, gaps and incomplete. Limits count Unicode code points (default 2,000,
   maximum 8,000). A page may be shorter. Restart after snapshot_changed.
2. Call `locate_evidence(ref, quote=...)` for a literal in that passage or pass start,
   exclusive end and sha256 of UTF-8 text. Use scope="document" with representation_id
   for document coordinates. Supply start to distinguish repeated occurrences.
   A quote may span windows within one source block. The optional legacy citation
   is null if no single window covers it. Maximum quote length is 4,096 code points.
3. Recheck `resolve_anchor(result["anchor"])` under current authorization. Text anchors
   pin the source revision, representation and quote. Check image and table resources
   separately. Keep a reader open for paging to reuse the last verified document.

## Design boundary

For 0.3.1 see [page a document inventory](../capabilities.md#inventory-a-library). Use `reader.list_documents(offset=..., listing_id=...)` with an unchanged query. The v0.3.0 wheel supports only `query` and `limit`.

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

## Experimental mixed retrieval in Python

```python
result = reader.retrieve("Which experiments support this finding?", ref=ref, hops=2)
for lead in result["leads"]:
    print(lead["origin"], lead["root"], lead["steps"])
```

Supply a query, a live passage reference, or both. The default
`expand=("content", "signal")` searches from each passage using BM25
(linear hybrid with a synced passage vector provider) and follows direct
citations or matching definitions. Add `"graph"` only with graph access.
It follows accepted outgoing links and checks consecutive concept joins.

`matches` ranks the original query independently. All `leads` need review.
Inspect each step's `from_ref` and `to_ref` since a document can have
different entry and exit passages. With both inputs, up to three top query
matches can start independent leads. A query root has no implied edge from
the supplied seed. Use `restart=False` for a trusted seed. With only a ref,
the passage provides the query and only that ref starts expansion.

With an explicit query and an uncertain seed, try `restart="adaptive"`.
Each round prioritizes newly reached documents against the original query
and protects a structural continuation from the seed when space permits.
Only this option returns `centers`. Each entry identifies the highest
ranked non-root document on the leading route so far. Its arrival `ref`,
independent `match_ref` and document `match_rank` are null if none qualify.
`frontier_ref` is the current layer's leading endpoint and may differ.
Origins and roots can change between rounds. Never concatenate centers
into an evidence path. The list is empty with a single input, no query
hits or no expansion. This strategy uses the same grant and no LLM.

Use `hops=0` for matches alone (default 2, maximum 3). The beam width defaults
to 5 (1–10). The output limit applies separately to matches and leads
(default 5, range 1–20). Inspect `bounds` for truncation. Retry on
`ConflictError` as even unrelated database writes may invalidate a run.

## 0.2.0a1–0.2.0a7 migration

Reader calls to `review_edition` return 403. Use `wb.review_edition(token, project, as_of=..., reviewer=..., ticket=..., claim=..., decision=...)` in trusted owner code with a scoped reader token and fresh ticket. Text ingestion writes directly in the SQLite transaction without an additional objects copy.

To opt in to graph reads, call `wb.enable_graph(grant["id"])` on a reader grant, then `reader.evidence_paths(start="Authorization Grant")`. For zero-model cross-document candidate discovery strictly within the reader's allowlist, call `wb.sync_candidates(domain)` (optional owner pre-index) and `reader.discover_candidates(ref=..., query=..., limit=10)` (always read-only, never auto-enters the approved graph). Include both graph schemas with `reader.tool_specs(include_graph=True)`. For optional cheap-LLM proposal drafting with fail-closed verbatim verification, see `warpbeam.llm_extract.propose_from_reader(...)`. See the [library guide](../guides/library.md).
