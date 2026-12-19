# Paper tools and advanced permissions

Use [agent setup](../README.md). The default profile reads an entire domain. For a proposal writer restricted to two existing documents use a distinct profile and the returned stdio configuration.

```sh
warpbeam --home LIB agent connect analyst --domain papers --doc paper-a --doc paper-b --graph --suggest
```

Keep the launch profile private. A separate trusted reviewer can use `agent setup curator --role reviewer`. Review is domain-wide and grants no maintenance tools. See the [review workflow](library.md). The older discovery suggestion queue is separate from quoted graph findings.

## Suggested reading workflow

1. Start with list_documents. The result defaults to 20 documents, with a maximum of 50. Each card includes at most 16 sections and 32 assets. A partial list cannot establish absence.
2. Use search, discover_candidates and investigate_evidence for leads. Verify both references using resolve. A path alone does not prove a claim.
3. Use get_resource with a reference or document and ordinal. Image bytes are optional. Unbound PDF images are page candidates and may include unrelated figures.
4. Use propose_finding with headline, why, source_ref and a unique verbatim_quote. A cross-document finding needs target_ref in a different authorized document. Supply target_quote for an exact unique excerpt. Omission uses the first 320 characters of that passage. Omitting the target creates a single-passage annotation. Review the relation and condition as human judgments.

A reviewer must confirm each proposal individually. Both anchors and their literal excerpts are checked again atomically. Either source changing or being withdrawn invalidates dependent links and notes. The original relation label and condition remain available alongside the graph kind. Target evidence is separate from concept matching keys. Existing links are never rewritten automatically. Review legacy single-reference links against the original proposal before relying on them.

## Reprocessing and service changes

Reprocessing reserves a request ID per document. A later request, revision or withdrawal prevents a delayed response from overwriting the current index. Failed requests preserve the previously committed index. Reprocessing the same revision may still invalidate old passage references if the extracted text changes. Keep a backup before reprocessing.

Changing parser or endpoint clears the saved parser key unless a replacement is provided. Automatic PDF uploads are disabled. See the [PDF quality and review guide](document-quality.md) for cache checks, per-file consent, offline import schema, OCR and rollback.
