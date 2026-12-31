# Local evidence contracts

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

## Ingest

`warpbeam ingest FILE [--objects DIR]` accepts [source/1](source.md). The
`apply/1` status is applied, duplicate or indexed. Indexed means that a raw
head was promoted without fetching its object again. Each source assigns
strictly increasing revisions per document. Withdrawals and restorations use
new revisions. Identical bytes at a later revision still invalidate old refs.

UTF-8 text accepts a leading BOM. PDF uses the optional pinned pypdf reader.
Blank pages retain their original positions. A standalone References or
参考文献 heading ends the body. The rule is deliberately simple and may omit
appendices. Long prose uses page-local windows of up to 1,000 Unicode code
points with up to 128 code points of overlap. Tables may repeat headers.
A boundary can still split a match. Keep each passage's own reference and
local offsets. Concatenating snippets cannot reconstruct a document reliably.

New indexed extractions record normalized source blocks and their window
ranges internally. A projection rebuild can replay the same windows without
changing the approved text. Existing libraries remain readable without a
backfill. The public `read/1` offset still counts passages and `wb1` still
identifies a single passage.

Invalid UTF-8,
NUL, replacement characters, no searchable tokens, failed PDF parsing, more
than 4 million extracted characters or more than 10,000 chunks reject ingest.
A missing PDF reader returns pdf_unavailable (exit 3). Inputs must be trusted.

## Search

`warpbeam search QUERY [--domain SOURCE_ID] [--limit N] [--mode MODE]` accepts 1–256 characters,
up to 64 query groups and 1–50 results (default 10). Query groups are ANDed.
Hyphenated identifiers are whole terms. Runs of basic Han characters are
matched as FTS phrases over character tokens. FTS ignores whitespace between
tokens. The default lexical mode has no stemming or synonym expansion.
See [experimental ranking](../decisions/004-ranking.md) for optional modes.

| search/1 field | Interpretation |
| --- | --- |
| snapshot_id | SHA-256 over the ordered searchable corpus including source events and passage fingerprints, scoped to the selected domain when present |
| requested_mode, effective_mode | Default lexical. Hybrid fallback reports effective lexical and a warning |
| warnings, results | Arrays, including for zero matches |
| domain, doc_id, title | source_id, logical ID, and the ID as display title until sources provide titles |
| revision, chunk_id, ref | Producer revision, hash of page/ordinal/text, and a replayable locator |
| page_start, page_end | Same 1-based PDF page, both null for plain text |
| snippet, bm25 | Entire matching passage and raw SQLite BM25, smaller ranks first |

Domain selection also scopes BM25 statistics. Agent grants force a single domain.
A detected passage checksum mismatch returns index_mismatch (exit 3).
Snapshot computation scans indexed document metadata per request. This is
a small-corpus implementation. No performance guarantee is implied.

## Resolve

`warpbeam resolve REF [--domain SOURCE_ID]` accepts the following versioned locator.
Local CLI domain filters are optional. HTTP and MCP enforce the [grant](access.md).

```text
wb1:<source_id>:<doc_id>:<revision>:<object_sha256>:<chunk_id>
```

Each resolve/1 response has schema, status and http_status. The HTTP number is
the loopback transport mapping. Only success includes text, ref, snapshot_id,
page_start and page_end. Start HTTP explicitly with `warpbeam serve`.

| Status | HTTP | Exit | Meaning |
| --- | --- | --- | --- |
| ok | 200 | 0 | Current document and verified passage |
| stale | 409 | 5 | Withdrawn or different revision or object digest |
| missing | 404 | 4 | Unknown source and document pair |
| denied | 403 | 6 | Outside requested domain |
| unresolved | 422 | 2 | Invalid locator, unavailable chunk or chunk digest mismatch |

A reference pins a single revision. Unrelated updates can change the snapshot
without invalidating the reference. Hashes detect accidental inconsistencies,
not a malicious database owner. Locators are neither secrets nor permissions.
