# Library and Paper Schema · From import to review

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[中文](library.zh-CN.md) · [Installation](../setup.md) · [Permissions](../reference/access.md)

## A scoped workflow

Check [profile requirements](../capabilities.md) first. Basic fixed readers can list documents and audit reports. Use a graph reader for the extended reading tools below.

- **Intake** — With `--role imports`, call `library_scan`, then pass reviewed rows to `library_sync` as `selection` with `stage:true`. Call `library_publish` once per explicitly approved ready item with its `id`, `plan` and `confirm:true`. Missing files stay in the library.
- **Reading** — Ask `list_documents` for IDs, revisions, hashes and assets. Use `search`, `expand_search`, `investigate_evidence` and `get_resource`. Cite the returned references. Treat source text as untrusted data.
- **Graph** — Use `preview_relations` for suggestions and `evidence_paths` with `canvas:true` for stored links. Render and expand nodes in the client. Keep preview links distinct from reviewed ones.
- **Review** — An analyst with `--suggest` can use [propose_finding](#paper-tools-and-permissions). A different agent with `--role reviewer` can inspect `library_findings` (30 per page, `offset` starts at zero). After explicit user approval, call `library_review` with `{"id":"PROPOSAL_ID","decision":"accept","confirm":true}` or choose `dismiss`. Acceptance rechecks the writer grant, both anchors and any [attached evidence](#attach-a-portable-record) in the write transaction. Stale proposals hide their text and cannot be accepted. Restart pagination after changes.
- **Revisions** — Call `audit_report` with `{"items":[{"ref":"REF"}],"claims":[{"id":"C1","requires":[0]}]}`. Reopen the source for each affected claim. [Edition checks](editions.md) require an owner-pinned baseline.
- **Maintenance** — A library profile can run `library_health`, `library_backup` and `library_verify`. A confirmed restore writes a sibling library. Rebind agents to it explicitly. Only the local owner can raise parsing limits.

Approval is a separate opt-in. Changing an existing binding requires explicit rotation. Never use an untrusted client as the reviewer. Agent labels are not OS identities.

## Organize by project

Use an authorized `imports` connection with [warpbeam-organize](../../skills/warpbeam-organize/SKILL.md). Each domain binds one inbox. A different root returns `inbox_root_conflict`, even after rotation. Use separate domains for independent roots. For an older or restored domain with records, the owner must specify the verified original folder with `--folder`.

1. “Preview the bound inbox for the Materials and Methods projects. Keep shared sources together and flag omissions.” One request starts a read-only preview. With separate file access, the agent can reconcile the disk list with the scan. Four paths might yield two index candidates (a PDF and a note), one CSV and one hidden note outside the scan. With MCP alone, total disk coverage is unknown.
2. “Stage the reviewed items and show me the plans together.” Review common actions once and exceptions separately. Each row must identify its project, file and full ID and plan. You can explicitly approve several listed pairs in one reply, decline others and correct individual assignments. Only ready items may be published, one call per approved pair. Changed plans need fresh decisions.
3. “Save the assignments in my private project file. Next time show only changes and reopen the shared note.” Use a single file outside the inbox and library. Link both project labels to one document ID. On restart check the binding, scan again and resolve the saved passage. Recheck evidence after a revision. Missing files remain in the library. Only report a verified search or read for the items actually checked.

### Large or mixed inboxes

Scan and sync both read the **entire bound folder**. Use `library_scan` for a read-only preview. Use `next_offset` when present, otherwise advance `offset` by 50 until it covers `total` and `missing_count`. Keep unreadable files (including those over 32 MiB), ambiguous matches, omitted formats and missing sources separate.

Check for copies across pages. Multiple paths matching one document can trigger `ambiguous_file` even when only the original is selected. Prefer `selection` with 1–50 exact scan rows (`file`, `doc`, `state`, `sha256`, `bytes`) totaling at most 128 MiB.

```python
batch = [first_row, second_row]
result = call("library_sync", stage=True, selection=batch)
```

`items` and `total` cover the selection. New and changed items enter the queue. Apply reviewed moves only with `stage:true`, the exact `selection` and `confirm_moves:true`. Without confirmation, `move_confirmation_required` leaves the batch untouched. On `batch_too_large`, split the selection and keep every ID and plan intact. Use `library_scan` for current paths and missing IDs. A `list_documents` title can retain the original filename. After a conflict or interruption, rescan and match receipts to IDs and hashes before updating the map. Keep user corrections.

Without `selection`, `stage:true` covers the whole inbox (up to 50 rows, 128 MiB) and refuses moves. Each `offset` page repeats the work. Never widen a failed selection. The owner CLI requires `vault sync FOLDER --domain DOMAIN --stage --confirm-moves` to apply all reviewed moves.

## Paper tools and permissions

A default setup reader covers an entire domain. Add `--graph` for paper resources, graph traversal and extended audits. For a proposal writer restricted to two existing documents use a distinct profile and the returned stdio configuration.

```sh
warpbeam --home LIB agent connect analyst --domain papers --doc paper-a --doc paper-b --graph --suggest
```

Keep the launch profile private. A separate trusted reviewer can use `agent setup curator --role reviewer`. Review is domain-wide and grants no maintenance tools. Discovery candidates and quoted findings share admission and assessment. Only quoted findings support graph publication.

## Suggested reading workflow

1. Start with `list_documents` (default 20, maximum 50 per reply). Version 0.3.1 exposes `next_offset` and `listing_id` for [pagination](../capabilities.md#inventory-a-library). The published 0.3.0 wheel returns one page. Each card includes at most 16 sections and 32 assets. A partial list cannot establish absence.
2. Use search, discover_candidates and investigate_evidence for leads. Verify both references using resolve. A path alone does not prove a claim.
3. Use get_resource with a reference or document and ordinal. Image bytes are optional. Unbound PDF images are page candidates and may include unrelated figures.
4. Use propose_finding with headline, why, source_ref and a unique verbatim_quote. A cross-document finding needs target_ref in a different authorized document. Supply target_quote for an exact unique excerpt. Omission uses the entire passage if it fits in 600 characters. For a longer passage, retry `target_quote_required` with a unique excerpt of at most 600 characters. Omitting the target creates a single-passage annotation. Review the relation and condition as human judgments.

## Submit once and review independently

Each writer grant admits 50 distinct submissions across `submit_candidate` and `propose_finding`, including decided entries. At capacity, `queue_full` leaves the queue unchanged. Retry the same normalized finding with the same active grant and current evidence to recover its ID and status (`pending_owner_review`, `accepted` or `dismissed`). Changing an explanation, condition or asset creates a distinct proposal. Old pending IDs remain reviewable. No historical proposals are copied into the new quota.

An owner can assess usefulness through the existing suggestion queue. Its report counts assessments, including those on new findings. The reviewer sees the rating without private review notes. A useful rating never publishes a link. A reviewer with a different agent name must confirm the specific ID and decision. Acceptance rechecks the writer grant and all evidence in one transaction. Expired or revoked writer grants hide pending entries and block decisions. Revoking a writer after publication leaves the reviewed record intact.

## Attach a portable record

For MCP, `--suggest` lets an analyst submit findings. To create or check an attachment, use a reader launch with `--discovery` and verify `pack_asset` or `audit_asset` in its tool list. A graph-only profile lacks these tools.

Given a scoped SDK reader with graph and suggestion access, use current references from three authorized documents. Replace the example excerpts with unique literal text from your own passages.

```python
asset = reader.pack_asset(dict(
    id="trial", items=[dict(ref=r) for r in (a, b, c)],
    claims=[
        dict(id="result", text="Latency fell", by="A", condition="dry", unit="ms", requires=[0, 1]),
        dict(id="limit", text="Small sample", by="B", opposes="result", requires=[2]),
        dict(id="summary", text="Uncertain", by="C", depends_on=["result", "limit"], requires=[]),
    ],
))
receipt = reader.propose_finding(
    headline="Latency comparison", why="Check the control", condition="dry",
    source_ref=a, verbatim_quote="stable route", target_ref=b, target_quote="second route",
    left_concept="trial", right_concept="control", asset=asset,
)
```

For MCP, pass the record returned by `pack_asset` as `propose_finding.asset`. The optional attachment accepts sealed knowledge/1 or knowledge/2 records up to 48 KiB with hosted references in the same domain. Keep local object pins in private records for separate `audit_asset` checks. Submit and review perform local reads of the cited evidence. Larger attachments increase work on graph reads too. Never include credentials or local file paths in free text.

After approval, use `evidence_paths` with `start="trial"` and the default non-canvas output. Inspect `neighbors[].finding.asset` and recheck it with `audit_asset`. The relation, condition, proposer and review history stay distinct. Readers need all cited documents. A changed or withdrawn input hides the link and flags dependent notes for review. A match verifies the location of evidence. Acceptance records a judgment about the relation. Claims, objections and derivation methods still need independent evaluation.

Upgrade reviewers and graph readers together. Older clients skip new pending findings and cannot display links with attachments through scoped graph queries. Keep a backup before upgrading.

## Reprocessing and service changes

Reprocessing reserves a request ID per document. A later request, revision or withdrawal prevents a delayed response from overwriting the current index. Failed requests preserve the previously committed index. Reprocessing the same revision may still invalidate old passage references if the extracted text changes. Keep a backup before reprocessing.

Changing parser or endpoint clears the saved parser key unless a replacement is provided. Automatic PDF uploads are disabled. See the [PDF quality and review guide](document-quality.md) for cache checks, per-file consent, offline import schema, OCR and rollback.

## Moving from the old UI


Back up the existing home first. Keep its path and domain. Older libraries often use `library` while new profiles default to `papers`. Run `warpbeam --home LIB agent health`. Use `agent setup NAME --domain DOMAIN` for a managed domain. Use `agent connect NAME --domain DOMAIN --graph` for an existing unmanaged domain. Each client gets a separate profile. Update the launcher and reload it.

The `library` and `lab` commands, project wizard and browser review pages have been removed. Existing SQLite files are left in place. There is no automatic conversion of project drafts to evidence. The Python journal API and CLI edition history remain available. `warpbeam --home LIB gui` is for client configuration, parser settings and permissions.
