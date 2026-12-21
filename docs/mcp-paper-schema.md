# Paper tools and advanced permissions

Use [agent setup](../README.md). The default profile reads an entire domain. For a proposal writer restricted to two existing documents use a distinct profile and the returned stdio configuration.

```sh
warpbeam --home LIB agent connect analyst --domain papers --doc paper-a --doc paper-b --graph --suggest
```

Keep the launch profile private. A separate trusted reviewer can use `agent setup curator --role reviewer`. Review is domain-wide and grants no maintenance tools. See the [review workflow](library.md). Discovery candidates and quoted findings share admission and assessment. Only quoted findings support graph publication.

## Suggested reading workflow

1. Start with list_documents. The result defaults to 20 documents, with a maximum of 50. Each card includes at most 16 sections and 32 assets. A partial list cannot establish absence.
2. Use search, discover_candidates and investigate_evidence for leads. Verify both references using resolve. A path alone does not prove a claim.
3. Use get_resource with a reference or document and ordinal. Image bytes are optional. Unbound PDF images are page candidates and may include unrelated figures.
4. Use propose_finding with headline, why, source_ref and a unique verbatim_quote. A cross-document finding needs target_ref in a different authorized document. Supply target_quote for an exact unique excerpt. Omission uses the entire passage if it fits in 600 characters. For a longer passage, retry `target_quote_required` with a unique excerpt of at most 600 characters. Omitting the target creates a single-passage annotation. Review the relation and condition as human judgments.

## Submit once and review independently

Each writer grant admits 50 distinct submissions across `submit_candidate` and `propose_finding`, including decided entries. At capacity, `queue_full` leaves the queue unchanged. Retry the same normalized finding with the same active grant and current evidence to recover its ID and status (`pending_owner_review`, `accepted` or `dismissed`). Changing an explanation, condition or asset creates a distinct proposal. Old pending IDs remain reviewable. No historical proposals are copied into the new quota.

An owner can assess usefulness through the existing suggestion queue. Its report counts assessments, including those on new findings. The reviewer sees the rating without private review notes. A useful rating never publishes a link. A reviewer with a different agent name must confirm the specific ID and decision. Acceptance rechecks the writer grant and all evidence in one transaction. Expired or revoked writer grants hide pending entries and block decisions. Revoking a writer after publication leaves the reviewed record intact.

## Attach a portable record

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
