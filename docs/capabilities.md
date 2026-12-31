# Which tools can this agent use?

[中文](capabilities.zh-CN.md) · [Setup](setup.md) · [Example](quickstart.md)

Start with `tools/list` in the target session. Compare the advertised inputs as well as the names. A tool can be available while a specific document is outside the grant. Ask the owner before changing access.

## Check a fixed profile

The published 0.3.0 wheel supports `warpbeam --home LIB agent check PROFILE`. Keep the returned launch settings private. Only the current source checkout adds the following command. In a fresh environment at the repository root, run `python -m pip install .` and confirm that `warpbeam agent --help` lists `capabilities`.

```sh
warpbeam --home LIB agent capabilities PROFILE
```

Replace LIB and PROFILE with the home and profile ID from setup or connect. The command probes a local stdio server. It reports the live tool names, scope type, expiry and workflows without printing credentials, paths or document IDs. If `workflows.page.available` is false, inspect `missing` and `ask_owner`. The probe grants nothing. A client using a different launch may see different tools.

## Choose the smallest grant

| Goal | Owner configuration | Tools to look for |
| --- | --- | --- |
| Find and verify passages | Plain token reader or fixed reader | `describe`, `search`, `resolve`, `read` |
| List documents and audit a report | New reader via `agent setup` or `agent connect` | The four above plus `list_documents`, `audit_report` |
| Read PDF pages or investigate links | Add `--graph` to the reader profile | `read_page`, `get_resource`, `evidence_paths`, `investigate_evidence`, `audit_evidence` |
| Seal and check portable evidence | Trusted reader launch with `mcp --discovery` | `pack_asset`, `audit_asset` |
| Search in batches | `mcp --retrieval` | `search_documents`, `search_passages` |
| Share notes | `agent connect` with `--memory NAME`, optionally `--memory-write` | `search_memory`, `read_memory`, optionally `save_memory`, `withdraw_memory` |
| Submit a finding | `setup --suggest` or `connect --graph --suggest` | `propose_finding` |
| Review independently | Separate `setup --role reviewer` | `library_findings`, `library_review` |
| Import reviewed files | Separate `setup --role imports` | `library_scan`, `library_sync`, `library_publish` |
| Back up all domains | Trusted `setup --role library` | `library_backup`, `library_verify`, `library_restore` |

Setup covers current and future documents in a domain. For a selection use `agent connect NAME --domain DOMAIN --doc ID`. A [notebook profile](guides/agent-memory.md) also enables discovery and batch retrieval. Pairing uses a separate runtime grant. Check its actual session instead of passing a pairing ID to the fixed-profile command.

## Inventory a library

The released wheel returns up to 50 cards (default 20) without a continuation. Its `count` covers only that reply. If the input schema lacks `offset` and `listing_id`, do not claim the list is complete.

On current main, keep the same `query` and pass `next_offset` as `offset` with the returned `listing_id`. Cards are ordered by document ID. A query matches substrings in card metadata, including titles, outline and asset labels. `total` counts visible matches. `truncated` indicates more results. Stop when `next_offset` is null. With an authorized Python reader:

```python
pages = []
page = reader.list_documents(limit=20)
while True:
    pages.extend(page["documents"])
    if page["next_offset"] is None:
        break
    page = reader.list_documents(limit=20, offset=page["next_offset"],
                                 listing_id=page["listing_id"])
assert len(pages) == page["total"]
```

A pin binds the normalized query, visible index and matching document revisions. On `snapshot_changed` (SDK `StaleEvidenceError`), discard the partial inventory and restart. Omitting the pin reads the current state independently. Each page recomputes the visible listing. A listing ID cannot pin a passage read. Verify each citation with `resolve`.
