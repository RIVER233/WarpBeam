# source/1 input contract

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

This is a trusted producer interface. A correct digest can accompany a misassigned attachment. Neither `source apply` nor `ingest` is a dry run. Both can replace the current revision. See the [owner import experiment (中文)](../research/import-owner.zh-CN.md) for preflight and staged approval. Managed domains reject direct source writes.

One JSON file contains one event. The encoding is UTF-8, with a maximum size of
16 KiB. Every field is required. Extra and duplicate keys are rejected. See the
[synthetic input](../../examples/1-upsert.json) and its sibling objects directory.

| Field | Rule |
| --- | --- |
| schema | `source/1` |
| source_id, doc_id | Case-sensitive identifiers, 1–128 ASCII characters, starting with a letter or digit, followed by letters, digits, period, underscore or hyphen |
| revision | Integer from 1 to 2^63 − 1, strictly increasing per source and document, gaps allowed |
| operation | `upsert` or `withdraw` |
| media_type | `text/plain` or `application/pdf`. Content is stored as bytes without media validation |
| sha256 | 64 lowercase hex digits, identifying the new bytes or the content the producer withdrew |

For upsert, put the bytes in `objects/<sha256>` next to the event file or set
`--objects DIR`. Maximum size is 32 MiB. Use a trusted directory controlled by
the producer. Final object symlinks are rejected. Parent directories, manifests
and event authority are trusted. This CLI does not authenticate the producer.

A newer withdrawal clears the current payload even when its digest differs from
the receiver's copy. The producer may have processed intermediate revisions.
A subsequent higher revision can restore the document. Same-revision replay is
idempotent only for identical field values. No file is required for replay or
withdrawal. An older revision is always stale.

`source status SOURCE_ID DOC_ID` returns the latest event metadata only.
`source apply FILE` returns `{"schema":"apply/1","status":"applied","revision":1}`
or status `duplicate`. The state database holds one row per logical document.
Withdrawal is logical removal. Database pages, backups and the source objects
may still contain bytes. Do not use it for secure deletion.

| CLI exit | Meaning |
| --- | --- |
| 0 | Success or identical replay |
| 2 | Usage, schema, missing or invalid object, size or digest error |
| 3 | Storage failure or failed doctor probe |
| 4 | Unknown document |
| 5 | Older revision or conflicting event at the same revision |

Application errors are JSON with an `error` field. Argument syntax errors use
standard argparse diagnostics. Doctor checks FTS5 in memory, attempts a temporary
write in the selected directory and reports whether pypdf is discoverable.
Detection does not enable parsing. No extensions are required to store bytes.

## Updating a manual or preprint

Choose the logical document ID according to what a citation is meant to
track. For a working copy of a procedure, send an `upsert` with the same
source and document ID and a higher revision. Likewise, a preprint can move
from v1 to v2. The earlier reference becomes stale even if the quoted
paragraph is identical. A stale citation is a request to review the
reference. It says nothing about misconduct or the truth of the claim.

Use `withdraw` only to remove that logical document from current use. If
two editions must remain available for different projects, give the editions
separate IDs and grant each reader access to the required edition. Keep
your original files and edition metadata. The current-head store cannot
recover an older edition's text from a stale reference. An upload time or
revision number alone cannot determine which edition applies on a date.
See [report review](../guides/reports.md) before changing claim dependencies.
