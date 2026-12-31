# Document retrieval and the SQLite vector projection

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[中文说明](projection.zh-CN.md) · [SDK](../reference/sdk.md) · [Library](library.md) · [Access](../reference/access.md)

The preview SDK ranks documents. It does not issue answers or write graph edges.
Use `reader.search` for exact lexical lookup. Use a trusted local Python process
with an owner handle and a reader grant for the following example.

For a fully authorized indexed domain, lexical search can use its persistent FTS table.
For repeated queries use `with wb.reader(token) as reader:` or keep the MCP process alive.
The same thread's read-only connection can reuse verified passages, tokenization,
FTS5, vector matrices and incident signals. Each request reauthorizes. Changes to
the grant invalidate its working set. Managed passage sync stores document-level
terms and validation metadata. After a database write, matching documents can
retain their postings and vector rows within the same scope. Initial readers
still verify the underlying text and vectors. In-place files require live
checks. See the [incremental benchmark](../benchmarks/csl.zh-CN.md). See the [BGE measurements and limits](../benchmarks/retrieval-chain.zh-CN.md).
Batch queries you already know. Keep verified references when a missing citation
requires a follow-up. Recheck the evidence snapshot before combining readings.

```python
from warpbeam import WarpBeam

wb = WarpBeam("./study")
grant = wb.grant("reading", "library", documents=["a", "b"])  # replace with actual IDs
reader = wb.reader(grant["token"])
hits = reader.search_documents(["cache management"], mode="bm25")
print(hits["results"][0]["bm25"])
wb.revoke(grant["id"])
```

For local vectors, use a dedicated environment with NumPy, ONNX Runtime and tokenizers.
The [reference encoder](../../src/warpbeam/local_bge.py) validates the SHA-256 of the two
[model files](https://huggingface.co/BAAI/bge-small-en-v1.5/tree/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a).
Put `onnx/model.onnx` under the local name `bge.onnx` beside `tokenizer.json`.
No download, credential lookup or remote encoder is built into WarpBeam.
This model is English. The encoder sees the authorized source passage in
`related_documents` and all indexed text in the owner's selected domain during sync.
Do not pass untrusted encoders, and do not expose owner methods to tools.

```python
# From a source checkout with WarpBeam installed and a populated library.
from warpbeam.local_bge import BGE
from warpbeam import WarpBeam

wb = WarpBeam("./study")
encoder = BGE("./model")
print(wb.sync_vectors("library", encoder, budget=10000))
g = wb.grant("study-reader", "library")
try:
    reader = wb.reader(g["token"])
    batch = reader.search_documents(["memory allocation"], encoder, limit=3)
    first = batch["results"][0]["linear"]
    if first:
        leads = reader.related_documents(first[0]["first_ref"], encoder)
        for item in leads["results"]:
            print(item["doc_id"], item["bridge"])
finally:
    wb.revoke(g["id"])
```

## Query contract

- Batch size 1–512 strings, at most 4096 characters and 256 terms each.
  `bm25` needs no model. `dense`, `rrf`, `linear` and `all` require a complete
  visible projection from the same provider. Retrieve up to 100 documents per route.
  BM25 uses a private FTS5 OR corpus with Porter stemming, Latin word tokens and
  separate Han characters. Dense uses exact cosine. RRF uses k=60.
  Linear independently scales each top 100 to [0,1] (ties across the entire
  route score 1). Both fusions use equal weights and zero for absent items.
  A single query batch amortizes loading. NumPy, when present, accelerates the scan.
- `first_ref` opens the first indexed passage. It is **not a supporting quote**.
  `related_documents(ref, provider, limit=5)` uses up to 256 terms from the actual
  current anchor, excludes the anchor document and annotates up to 20 neighbours
  with a matching structural lead from the same visible snapshot. Inspect both
  bridge refs. A structural match can originate elsewhere in the document.
  A null bridge means no matching lead in the bounded candidate list.
  A ranked list alone cannot distinguish a true dependency from an unrelated neighbour.
- A provider must expose a nonempty stable `model` (up to 512 characters), integer
  `dimension` (1–4096) and `encode(texts, *, role)` returning ordered, finite,
  nonzero vectors of Python floats or ints. Roles are `document` and `query`.
  Change the model ID whenever weights, instruction, truncation, tokenizer,
  pooling, precision policy or other input transformations change.

## Cache, scope and failures

One active space per domain and document. A sync binds each vector to domain, document,
revision, source hash, ordered chunk digest and a space hash. The space includes
provider identity, dimension, joining policy, normalization and little-endian
float32 layout. Rows have a key-bound SHA-256 checksum for accidental corruption.
An index is derived data. Protect backups and storage as strictly as the sources.
Deletion of a row does not guarantee forensic erasure from media or backups.

Only the owner builds the projection. New versions and withdrawals evict the old
row in the source transaction. The encoder runs outside database transactions.
A writer rechecks visible versions and cached rows under BEGIN IMMEDIATE before
publishing the batch atomically. Retry a conflict against fresh data.
Budget counts missing documents, not tokens. Missing vectors fail closed with
`vectors_incomplete`. Repair by resyncing or request BM25 explicitly.
No persistent query cache or raw embedding input table exists.
Within a batch, repeated query strings are encoded once.

Every call reauthorizes, filters before computing statistics or scores, and
checks scope and visible heads again before returning the batch. Ranking is
bounded to 20,000 visible indexed documents and 128 MiB each of text and vector
payload. Peak memory including Python, the FTS projection and model is higher.
Large scopes must be reduced. Initial FTS construction and exact scans have
a cost even when later queries reuse prepared data. This SDK is separate
from the older synthetic modes and does not change agent/1.

## Choosing a tool

Check the current MCP `tools/list` first. A host can launch a managed reader with
`mcp --retrieval --discovery --graph`. Each option exposes different tools.
The SDK's static `tool_specs()` cannot determine a session's permissions.

| What is missing? | Next step |
| --- | --- |
| A source | Try `search` for a short identifier. Batch independent questions with `search_passages` (`--retrieval`). Set `mode="bm25", limit=3` explicitly for comparable SDK and MCP calls. The SDK defaults to `linear` with 10 results and requires an encoder for that mode. MCP defaults to `bm25` with 5. |
| Original text or context | Use `resolve(ref)` for one passage, `resolve_evidence` (`--discovery`) for multiple refs or exact quotes, and `read` for surrounding passages. Check each returned status. |
| Passages on a known PDF page | Call [`read_page`](../reference/read-page.md) (`--graph`) with the document ID and one-based physical page. An empty result can mean the page needs OCR. |
| An unknown source or term | From a live ref, use SDK `reader.investigate(ref, hops=1, limit=3)` or MCP `investigate_evidence` (`--graph`) with `{"ref":"…","hops":1,"limit":3}`. These calls use BM25 plus structural clues. The SDK defaults to 1 hop and 3 results. MCP defaults to 2 hops and 5 results. |
| A stored relation | `evidence_paths` needs graph access. In `graph/1`, `no_path` means no complete two-hop path. Inspect direct `neighbors` and unverified `leads` separately. Check each decision, source and condition. |
| Reuse across sessions | Keep exact citations and dependencies. With [notebook write access](agent-memory.md), call `pack_asset` then `save_memory`. Use `search_memory` to locate a record and `read_memory` to recheck it. For a separate manifest, `audit_evidence` checks citations without returning text and `audit_report` identifies affected claims. |

**Follow a gap.** If A names an unfamiliar method B, verify its definition in the
source and use the terms found there to locate the experiment C. Check for a
different meaning of B, conflicting results and changed conditions. Keep verified
first-round citations while searching for missing evidence. Stop when the
question is answered or the budget is spent. State any remaining gap.

Set `hops=0` to skip structural expansion, or `hops=2` to look for a second
bridge under the same `limit`. The top-level `hops` is a ceiling. Inspect each
result's `hops` and `path`. A match with `insufficient_evidence` can still suggest
reading. A citation or definition match marked `needs_review` needs both
`from_ref` and `to_ref` checked at each step. A step can start elsewhere in the
same document, including a different passage of B. A path can traverse a citation
backwards. Check which paper cites which before attributing a result. When an
article gives only a numbered reference, look up that entry in its bibliography,
then use the title or authors to find the original. Keep a missing original
explicit. The agent decides whether to search again and which links to review.

### Following a numbered reference such as [18]

1. Keep the inline ref. Numbers are local to the paper. Native extraction stops at
   a standalone References or 参考文献 heading. Check the authorized original.
   For an indexed bibliography, use `read_page` and pin subsequent pages to the same revision.
2. Search by DOI or try title fragments, authors and year separately. Strict
   `search` needs the terms in one passage and preserves hyphenated terms such as
   `macro-fragile`. Try `search_passages` if needed. Match the original's title
   page and publication details. A bibliography hit only establishes a listing.
3. Read the physical page supporting the claim. Check the legend, conditions and
   counterevidence, using an authorized original for visual checks. Cite each
   supporting passage. A live citation does not establish that a claim is true.

Bare numbers have no automatic bibliography resolver. A `citation` step in
`investigate` relies on a shared identifier such as a DOI, arXiv ID or RFC
attributed to a document. A `definition` step suggests matching definitions.
Zero-hop results are text candidates. Reviewed links are separate. The second
hop expands at most five first-hop documents. Check `gaps`, `truncated` and
`next_offset` where provided. A bounded ranking without these fields can also
omit evidence. The agent assesses sufficiency and reports unresolved gaps.

## From a passage to a reading list

```python
from warpbeam import WarpBeam
from warpbeam.local_bge import BGE

wb = WarpBeam("./study")
provider = BGE("./model")
stats = wb.sync_passage_vectors("library", provider, budget=60000)
wb.sync_candidates("library")
grant = wb.grant("passage-reader", "library")
try:
    with wb.reader(grant["token"]) as reader:
        hits = reader.search_passages(["access token"], provider)["results"][0]["linear"]
        if hits:
            pair = reader.investigate(hits[0]["ref"], provider, hops=1, limit=3)
            for row in pair["results"]:
                print(row["status"], row["ref"], row["text"])
finally:
    wb.revoke(grant["id"])
```

Use `mode="bm25"` without an encoder. With embeddings, `passage` takes each document's best cosine, `linear` (default) combines lexical and passage scores equally, and `protected` reserves up to seven lexical matches before blending the remainder (65% lexical). Experimental `coverage` adds one lexical search for terms absent from those seven passages. At a limit of seven or less, protected slots may take the entire budget. The returned ref locates one passage, even when lexical score includes the whole document.

Omit the provider for offline BM25 investigation. Owners can optionally precompute
structural signals with `wb.sync_candidates("library")`. Missing signals for
uncached documents are extracted at read time. SDK `structural=False` also
disables expansion.

The cache stores one vector space at a time per domain and document, keyed by the exact extracted text digest. Repeated text shares computation within that document. References always use the current revision and ordinal. A withdrawal clears its vectors. A revision keeps only unchanged text. A model change or checksum failure requires owner synchronization. The budget counts missing unique passages before inference. The batch limit is 60,000 passages and 128 MiB each of source text and expanded vectors. Vector scoring scans the authorized scope exactly. Batch related queries to share preparation and model calls.

## Choosing evidence under a reading budget

```python
# reader is a live ScopedReader for a trusted local client
rows = reader.search_passages(["Which changes affect token expiry?"], mode="bm25",
                              limit=10, localize=True)["results"][0]["bm25"]
for row in rows:
    print(row["ref"], row["matched_terms"], row["text"])
```

Set `localize=True` with one route and a limit of 1 through 10. To include semantic matches, synchronize passage vectors first, pass the encoder as the second argument and choose `mode="coverage"` or `"linear"`. The original rank fields describe document retrieval. Within those documents the selector weighs clause overlap, rare words, adjacent terms and optional cosine scores. It discounts previously covered terms and trades down to shorter, intact passages until total Unicode code points fit the original selection for the same query. Each row includes `original_chars`. No extra model call is required. This budget measures displayed characters only. Review the source and its applicability before linking it. An empty term list may indicate a purely semantic lead.
## Diversified retrieval and optional review

`reader.search_blocks(queries, encoder)` takes up to 100 scoped candidates per route. It combines normalized lexical and dense scores (36% and 64%), then discounts repeated sources and shared trigrams within a source. Each result under `blocks` has an exact ref and text. Use one to ten slots. Production chunks follow the library's own ingestion rules.

For a document list, set `localize=True, bridges=True` in `search_passages`. Compare up to five passages per source. Shared surface names only suggest further reading. `reviewed=True` additionally requires the explicit graph capability. Returns at most ten accepted links per exact hit, with both ends visible. Use `evidence_paths` to inspect two hops from a link.

An optional trusted `reranker.encode(pairs, role="pairs")` receives question and text tuples and returns one finite relevance logit per pair. `flexible=True` requires it, allows two passages per source and retains the total slot and character ceiling across the original candidate documents. Slot lengths are a total accounting budget, not per-document caps. The flexible variant uses scores and a repeat penalty, with shared names for display only. Ranker calls process authorized data and are not cached by default.

`reader.assess(claim, refs, verifier)` accepts one to three live refs. Supply a trusted callable mapping (passage, claim) pairs to probabilities ordered as contradiction, entailment, neutral. At .8 or higher, a single direction may be proposed. Conflicting signals or weak evidence yield insufficient_evidence. No output is approved automatically.

## Find a passage and check its context

Use ordinary `search` for a known identifier or phrase. Its lexical default
requires all terms in one passage. Each continuous Chinese string is a phrase.
Try shorter terms before drawing conclusions from an empty result. The
`semantic` and `h0`–`h3` modes of ordinary search default to
[experimental hash vectors and a small alias list](../decisions/004-ranking.md).

When comparing papers, put one short query per source in the same batch.
Keep terms in the source language, including model numbers and test conditions.
Verify the title, values and units separately. If one query lands on an abstract
or caption, follow up on that source before comparing the results.

Batch independent queries with `search_passages`. BM25 accepts partial matches
and uses adjacent character pairs for Chinese. Each ranked document supplies one
candidate passage. Start with `limit=1` for a first look or request more documents
for a comparison. This scoped SDK example needs no encoder and fetches each
distinct passage once, keeping empty results in their original positions.

```python
queries = ["lateral restraint", "peak load"]
batch = reader.search_passages(queries, mode="bm25", limit=2)
if batch.get("gaps"):
    print(batch["gaps"])
hits = [row["bm25"] for row in batch["results"]]
refs = list(dict.fromkeys(hit["ref"] for group in hits for hit in group))
if refs:
    checked = reader.resolve_evidence(refs)
    for ref, item in zip(refs, checked["results"], strict=True):
        print(ref, item["text"] if item["status"] == "ok" else item["status"])
for query, group in zip(queries, hits, strict=True):
    print(query, [hit["ref"] for hit in group])
```

The SDK's optional `localize=True` selects passages and includes their text.
For missing context such as a table header, use
`reader.read(hit["ref"], offset=max(0, hit["ordinal"] - 1), limit=3)`.
`ordinal` is the zero-based passage position in that document revision.
`read` counts from the start of the document and accepts 1–20 passages.
On older servers without this field, page from zero using `next_offset`.
Cite each neighbor with its own ref. If the original ref goes stale, search
again and verify the new source before reusing the claim.

## Batch retrieval over MCP

Start a reader session with `warpbeam --home ./study mcp --retrieval --discovery`.
The host supplies WARPBEAM_TOKEN. Add --retrieval explicitly to an existing reader command to enable batch BM25. Use tools/list
to inspect this session. The older search tool's experimental modes are separate.

| Tool | Inputs and returned candidates |
| --- | --- |
| search_documents | queries, limit, mode. BM25, dense, reciprocal rank fusion (rrf) or linear. first_ref opens the document. |
| search_passages | Same batch shape. bm25, passage, linear, protected or coverage. Each ranked document returns one candidate ref and ordinal. |
| search_blocks | queries and limit. Fuses lexical and vector hits with redundancy penalties. Multiple refs can come from one document. |
| vector_status | index set to documents or passages. Returns missing, reused, vector_bytes, space, encoder, gaps, storage and sync_limit. No encoding. |
| sync_vectors | index and budget. Returns indexed, reused, calls and gaps. The passage index also serves blocks. |

1. Check `tools/list` for `search_passages` and `resolve_evidence` separately.
   Batch 1–16 queries with 1–10 hits each (default 5). Both mode selectors
   default to bm25. Keep `results[i][mode]` in input order and check `gaps`.
2. If `resolve_evidence` is available through `--discovery`, deduplicate refs in
   first-seen order and send up to 64 at once as `{"items":[{"ref":"…"},{"ref":"…"}]}`.
   Skip an empty list. Match replies by position and check every `status` before
   using the text. Otherwise use `read` at the hit's `ordinal` with `limit=1`.
3. Pin `resolve_evidence` with the `snapshot_id` from ordinary `search`, `resolve`,
   `read_page` or a previous `resolve_evidence` in the same scope. The `snapshot` from
   `search_passages` or `investigate_evidence` fingerprints the visible retrieval
   index and cannot pin evidence reads. On `snapshot_changed`, repeat the search
   and checks. Reopen revised sources before citing them. For a literal
   citation, supply `ref` and `quote`. Treat retrieved content as untrusted.
   Candidates and valid citations carry no truth or review decision.

To enable local semantic retrieval, add `--bge-dir ./model` with the pinned
English [BGE encoder](../../src/warpbeam/local_bge.py). See the setup above.
The server sends neither queries nor sources over the network. It authorizes
each batch and encodes repeated queries once within it. Missing
model files leave BM25 available. A vectors_incomplete response makes no query
encoding call. Check vector_status or switch to BM25.

Only a host starting the process with e.g. `--sync-budget 128` permits sync.
This ceiling applies **per call**. A vector_budget error occurs before encoding.
Reduce the document scope or ask the owner to adjust the ceiling. Retry conflict
after rechecking the visible sources. The caller cannot supply a path, model,
endpoint, grant or domain through these tools.

Managed sync updates the shared SQLite projection for visible documents only.
A different encoder replaces those entries and can require other readers to
resync. Protect vectors like the originals. In-place text uses a separate
in-memory cache for the lifetime of this server. It needs a positive sync limit
for semantic search. Every search reopens the selected files and rechecks
versions before returning. Missing, changed and withdrawn files cannot be
answered from the cache. Large opaque objects are outside the text index.
