# Read a known PDF page

[中文](read-page.zh-CN.md) · [Python SDK](sdk.md)

Use `ScopedReader.read_page` when you know the library document ID and physical page. In MCP, look for `read_page` alongside `list_documents` and `get_resource` in `tools/list`. The `--graph` option exposes these tools for stored documents. In-place file grants use a different tool set. The core `read` contract is unchanged.

| Field | Meaning |
| --- | --- |
| `page` | Physical PDF position, starting at 1 and counting covers and blank pages. Check the original to map printed labels such as “iv” or “1”. |
| `ordinal` | Zero-based position of a passage in the whole document. A page may have several passages or none. |
| `offset` | Minimum document ordinal to return, default 0. `read_page` filters to one page. `read` can cross pages. |
| `limit` | Maximum passages per call, from 1 to 20. `read_page` defaults to 20. |

For example, pass `{"doc_id":"paper","page":3}` to the MCP tool. With an authorized SDK reader, use the returned `next_offset` and a passage reference to continue on a long page.

```python
batch = reader.read_page("paper", 3)
while True:
    for hit in batch["passages"]:
        print(hit["ordinal"], hit["ref"], hit["snippet"])
    if batch["next_offset"] is None:
        break
    batch = reader.read_page("paper", 3, ref=batch["passages"][0]["ref"],
                             offset=batch["next_offset"])
```

Cite each passage by its own `ref`. Use `get_resource(ref=...)` for a table's headers or available coordinates. A reader can pass the returned `snapshot_id` to `resolve_evidence` to check a quote against the same visible evidence. Check that the snapshot stayed the same across calls when combining batches.

- Without `ref`, each call reads the current revision. A supplied `ref` may point to any live passage of that same document. Replacement or withdrawal yields `stale`. A passage lost after re-parsing yields `unresolved`. Neither returns substitute text.
- An empty `passages` list means no indexed passages matched. This covers out-of-range pages, pages awaiting OCR, excluded sections, unindexed originals, text without page numbers and exhausted offsets. It does not establish that the source lacks evidence. The tool never substitutes a neighboring page, runs OCR or returns page images.
- A missing or withdrawn document without a pin yields `missing`. A document outside the allowlist or a reference from a different document or domain yields `denied`. An expired or revoked grant yields `unauthorized`.

## When a key detail is missing

| What you see | What to read next |
| --- | --- |
| The top search results omit the target document | Check the terms and result limit. A client that filters by document after taking the top hits across the library can miss matches. Use `read_page` if you know the physical page. |
| The client shows an excerpt | Call `reader.resolve_evidence([ref], snapshot_id=batch["snapshot_id"])`. Check the item's `status` and read `text` when it is `ok`. |
| The full passage starts mid-sentence or lacks a definition, denominator or condition | Find the matching `ref` and its `ordinal` in `read_page`. Check nearby passages with `reader.read(ref, offset=max(0, ordinal - 1), limit=3)`. The reference pins the revision. Omitting `offset` starts at the beginning of the document. |
| A title or caption breaks at the bottom of the page | A null `next_offset` exhausts only that page's indexed passages. Call `reader.read_page(doc_id, page + 1, ref=ref)`. The first passage may be just a page number. Check where the text resumes. |
| The page contains only repeated copyright lines, garbled text or a figure with a missing legend | Parse status `text` can still mean the body was missed. Check the original page if authorized, or report the gap. |

A successful reference check confirms that the passage can be read. The agent still needs to check whether the context supports the claim.

Owners can check the import preview or `quota inspect` for page flags. A `parse_limit` marks where extraction stopped. Later pages marked `not_extracted` have unknown content. The owner can review partial coverage and explicitly import a matching offline result. Strict ingestion still rejects the file. A `repeated_text` warning means every page has identical short text, possibly just a copyright line. These diagnostics belong to the owner view. An empty `read_page` response alone cannot identify the cause.
