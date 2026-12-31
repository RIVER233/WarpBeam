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

## Continuous text and text anchors

Opt-in range operations (`read_continuous`, `locate_evidence`, `resolve_anchor`
in `ScopedReader` or `mcp --continuous`) read and cite approved `text/1` blocks
using 0-based half-open Unicode code-point ranges:

- **`read_continuous` (`continuous/1`):** Reads up to 8,000 code points per page
  (default 2,000), pinned by both `representation_id` and `snapshot_id`. Exposes
  `blocks`, `gaps` (separators or empty blocks) and `incomplete`. Pass
  `next_start` with both pins to continue; restart on `snapshot_changed`.
- **`locate_evidence` (`location/1`):** Maps a passage-local or document-level
  (`scope="document"` + `representation_id`) quote of up to 4,096 code points
  within one source block to a chunk-independent `anchor/1`
  (`domain`, `doc_id`, `revision`, `source_sha256`, `representation_id`,
  `start`, `end`, `quote_sha256`), plus an optional legacy `citation` witness
  (`null` if the quote spans multiple retrieval windows).
- **`resolve_anchor` (`anchor-resolution/1`):** Re-verifies authorization,
  current revision, `representation_id`, range and UTF-8 quote SHA-256.

| Status | Meaning |
| --- | --- |
| `ok` | Current authorized document, matching representation and verified quote |
| `stale` | Document withdrawn or replaced by a newer revision |
| `representation_changed` | Same revision was reparsed into a different normalized representation |
| `snapshot_changed` | Visible corpus changed between pinned `read_continuous` pages |
| `unmapped` | Legacy document without `text/1` map, or range crosses block/separator |
| `missing_quote` / `ambiguous_quote` | Literal not found or occurs multiple times without `start` |
