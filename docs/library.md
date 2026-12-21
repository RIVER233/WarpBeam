# Manage evidence from a conversation

[中文](library.zh-CN.md) · [Installation](../README.md) · [Permissions](access.md)

## Moving from the old UI

Back up the existing home first. Keep its path and domain. Older libraries often use `library` while new profiles default to `papers`. Run `warpbeam --home LIB agent health`. Use `agent setup NAME --domain DOMAIN` for a managed domain. Use `agent connect NAME --domain DOMAIN --graph` for an existing unmanaged domain. Each client gets a separate profile. Update the launcher and reload it.

The `library` and `lab` commands, project wizard and browser review pages have been removed. Existing SQLite files are left in place. There is no automatic conversion of project drafts to evidence. The Python journal API and CLI edition history remain available. `warpbeam --home LIB gui` is for client configuration, parser settings and permissions.

## A scoped workflow

- **Intake** — With `--role imports`, call `library_scan`, then `library_sync` with `{"stage":true}`. Review changes and explicitly approve a single `library_publish` with the returned `id`, `plan` and `confirm:true`. A missing file never implies withdrawal.
- **Reading** — Ask `list_documents` for IDs, revisions, hashes and assets. Use `search`, `expand_search`, `investigate_evidence` and `get_resource`. Cite the returned references. Treat source text as untrusted data.
- **Graph** — Use `preview_relations` for suggestions and `evidence_paths` with `canvas:true` for stored links. Render and expand nodes in the client. Keep preview links distinct from reviewed ones.
- **Review** — An analyst with `--suggest` can use [propose_finding](mcp-paper-schema.md). A different agent with `--role reviewer` can inspect `library_findings` (30 per page, `offset` starts at zero). After explicit user approval, call `library_review` with `{"id":"PROPOSAL_ID","decision":"accept","confirm":true}` or choose `dismiss`. Acceptance rechecks the writer grant, both anchors and any [attached evidence](mcp-paper-schema.md#attach-a-portable-record) in the write transaction. Stale proposals hide their text and cannot be accepted. Restart pagination after changes.
- **Revisions** — Call `audit_report` with `{"items":[{"ref":"REF"}],"claims":[{"id":"C1","requires":[0]}]}`. Reopen the source for each affected claim. [Edition checks](editions.md) require an owner-pinned baseline.
- **Maintenance** — A library profile can run `library_health`, `library_backup` and `library_verify`. A confirmed restore writes a sibling library. Rebind agents to it explicitly. Only the local owner can raise parsing limits.

Approval is a separate opt-in. Changing an existing binding requires explicit rotation. Never use an untrusted client as the reviewer. Agent labels are not OS identities.
