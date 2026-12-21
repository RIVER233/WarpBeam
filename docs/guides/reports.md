# Check a report before sharing it

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

Run `python examples/check_report.py` from an installed checkout. The
[example](../../examples/check_report.py) uses the CLI in a temporary directory
and never prints a bearer token. Update one source. The review list contains
`first` and `comparison`. The second source remains current.

For an offline install, copy a verified wheel to the target machine, activate
a clean Python 3.11–3.13 environment and run
`python -m pip install --no-index ./warpbeam-0.1.0-py3-none-any.whl`.
Check `warpbeam --pretty doctor` and run `warpbeam --pretty demo --report`.
The wheel contains the demo. The HTML page and example scripts ship in the
checkout and source archive.

## Capture

1. Import documents into a trusted home using the [source contract](../reference/source.md).
   Keep the same domain and document ID across revisions. Ingest each update,
   including withdrawals. An edit to a file outside the store has no effect.
2. Obtain `wb1:` references from `search` and confirm their text with `resolve`.
   Record opaque claim IDs next to the corresponding sentences in your draft.
   Keep the manifest alongside the report version in private storage.
3. Replace both placeholders below. Item indexes start at zero. Here the
   comparison depends on both passages. The second claim only needs item 1.

```json
{
  "items": [{"ref": "FIRST_WB1_REFERENCE"}, {"ref": "SECOND_WB1_REFERENCE"}],
  "claims": [
    {"id": "comparison", "requires": [0, 1]},
    {"id": "second", "requires": [1]}
  ]
}
```

For a quote, add `start`, `end` and `sha256` together to its item. In Python,
use `hashlib.sha256(text[start:end].encode("utf-8")).hexdigest()` with the
exact `resolve` text. Use Unicode code point offsets with an exclusive end.
Whitespace-only spans fail. Any revision of the document invalidates the old
reference, even if the cited span is identical.

## Check

Issue a [reader grant](../reference/access.md) for only the documents needed. Pass the
secret to the trusted launcher in `WARPBEAM_TOKEN`. Keep secrets out of
command arguments, repositories, logs and model prompts. From that environment
run the following command on the machine holding the database.

```sh
warpbeam --home ./study --pretty audit-report < report.json
```

With `mcp --discovery` the equivalent reader tool is `audit_report`. Pass
the same JSON object. Default MCP does not expose it. A completed check that
needs review is a successful tool call. Inspect `structuredContent.status`
before proceeding. CLI callers should stop on **every nonzero exit**.

| Result | Meaning |
| --- | --- |
| `current` · exit 0 | All submitted references passed for this snapshot. |
| `needs_review` · exit 5 | Inspect `issues` for item index and reason. `review` gives the affected IDs and indexes. |
| Error | No verdict. Out-of-scope items deny the entire request. Check grants and input before retrying. |

For the example above, when only item 0 goes stale the relevant fields are

```json
{"issues":[{"index":0,"status":"stale"}],"review":[{"id":"comparison","indexes":[0]}]}
```

The `report/1` result also includes `total` (item count), `claim_count`,
`snapshot_id`, `manifest_sha256` (items) and `report_sha256` (items and
claims). Digests use Python `json.dumps` with sorted keys, ASCII escapes,
compact separators and unchanged list order, then UTF-8. These identify the
supplied data. They provide no signature or binding to your actual draft.
Save the reviewed mapping with every revision. A reader cannot approve claims.
Re-read the new passage and record a new reference only after review.

## Limits and counterexamples

- Send 1–64 items and 1–64 claims. Every item must be used. Each claim
  requires a nonempty list of distinct valid indexes and a unique ID matching
  `[A-Za-z][A-Za-z0-9_-]{0,47}`. CLI input is one UTF-8 JSON object up to
  65,536 bytes. The MCP envelope also counts toward its frame limit.
- One request reads one authorized snapshot. Separate batches may observe
  different revisions. The check uses only the dependencies you declare.
  Alternative support, semantic entailment and study independence need review.
- A claim that says “both sites were warmer” can pass every version check
  even though the fictional sources say “cooler”. Keep the wording review.
- [impact.py](../../examples/impact.py) builds 27 temporary homes. Each input
  has one short passage per source, so the entire snippet fits. The content
  policy compares each source's live snippet with the original at the same
  document ID. The whole-report policy flags every claim after any change.
  An independent set intersection gives expected results for all seven
  nonempty subsets. The page shows four of those claims. This test cannot
  establish retrieval quality, prevalence of errors in real reports or
  superiority over another project.

Return to the [quick start](../../README.md) or see the [journal workflow in Chinese](../research/hypotheses.zh-CN.md).
