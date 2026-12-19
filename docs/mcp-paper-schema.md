# Local workbench and paper tools in 0.2.0rc1+s2

This is a local development build. Install the matching wheel into a fresh environment and use a separate library home for evaluation. Git release instructions for rc1 refer to the earlier release.

## Permissions and setup

The owner workbench can generate a configuration under 服务配置 → MCP 接入. It covers the selected domain for up to 24 hours. Use the CLI for document restrictions. For example, replace the two example IDs with documents in your existing library.

```sh
warpbeam --home ./data access grant my-agent --domain library --doc paper-a --doc paper-b --suggest
```

Keep the returned token private. Enable graph access with the returned grant ID, set WARPBEAM_TOKEN in the client environment, and start the server with the same home.

```sh
warpbeam --home ./data enable-graph "GRANT_ID"
warpbeam --home ./data mcp --graph --discovery
```

Omit --suggest for a reader who should never submit findings. The server advertises propose_finding only with --graph and an active reader grant with both graph and suggestion permissions. It rechecks these inside the write transaction. Use access revoke with the grant ID to revoke a grant. The static SDK tool_specs requires explicit include_graph=True and include_proposals=True to include the proposal schema. The live server checks permissions even if a caller supplies a tool name directly.

## Suggested reading workflow

1. Start with list_documents. The result defaults to 20 documents, with a maximum of 50. Each card includes at most 16 sections and 32 assets. A partial list cannot establish absence.
2. Use search, discover_candidates and investigate_evidence for leads. Verify both references using resolve. A path alone does not prove a claim.
3. Use get_resource with a reference or document and ordinal. Image bytes are optional. Unbound PDF images are page candidates and may include unrelated figures.
4. Use propose_finding with headline, why, source_ref and a unique verbatim_quote. A cross-document finding needs target_ref in a different authorized document. Supply target_quote for an exact unique excerpt. Omission uses the first 320 characters of that passage. Omitting the target creates a single-passage annotation. Review the relation and condition as human judgments.

The owner must approve each proposal. Both anchors and their literal excerpts are checked again atomically. Either source changing or being withdrawn invalidates dependent links and notes. The original relation label and condition remain available alongside the graph kind. Target evidence is separate from concept matching keys. Existing links are never rewritten automatically. Review legacy single-reference links against the original proposal before relying on them.

## Reprocessing and service changes

Reprocessing reserves a request ID per document. A later request, revision or withdrawal prevents a delayed response from overwriting the current index. Failed requests preserve the previously committed index. Reprocessing the same revision may still invalidate old passage references if the extracted text changes. Keep a backup before reprocessing.

Changing parser or endpoint clears the saved parser key unless a replacement is provided. Automatic PDF uploads are disabled. See the [PDF quality and review guide](document-quality.md) for the sample check, per-file consent, offline import schema, OCR and rollback.
