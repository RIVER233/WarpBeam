# Review a change of edition

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

Run
`python3 examples/editions.py` in a checkout. The example rebuilds a fictional
report from two separately retained editions and an appendix. Try the date
before adoption, the first effective day and a project that kept the old
edition. The displayed quotes belong to the synthetic fixture.

For a same-ID replacement run `warpbeam --pretty demo --editions`. It pins a
report, revises a procedure, compares the clauses and records one review in
a temporary directory. Seven citations remain stale after review. The
[demo source](../../src/warpbeam/edition_demo.py) uses real owner and reader
operations with synthetic inputs.

## 1. Pin the report while its sources resolve

The trusted owner runs `warpbeam --home DIR edition pin < pin.json`.
All commands accept one UTF-8 JSON object on stdin, up to 65,536 bytes.
Replace the example references and IDs before running these commands.

```json
{
  "name": "operations",
  "reviewer": "owner",
  "published": "2025-01-01",
  "report": {
    "items": [{"ref":"OLD_RULE_WB1"}, {"ref":"APPENDIX_WB1"}],
    "claims": [
      {"id":"cycle","requires":[0]},
      {"id":"schedule","requires":[0,1]},
      {"id":"backup","requires":[1]}
    ]
  }
}
```

Item zero selects the document to follow. Other items can cite that
document or independent material in the same domain. Pin a separate project
for each baseline document you want to track. The [report rules](reports.md)
apply. All references and any quote hashes must resolve. Pin stores the
manifest and passage fingerprints in the local database. Keep the returned
random `project` key private. Share it only with designated reviewers.
It requires a reader grant covering every input and the selected target.

## 2. Choose what the project adopts

Import the new material using the [source contract](../reference/source.md). Use
`warpbeam --home DIR edition select < selection.json` with the current
sequence number. The first pin returns 1. The owner supplies the relation,
its scope and dates. Target should point to a passage in the new document
that establishes the change where possible. Resolve it before adoption.

```json
{
  "project":"PROJECT_KEY",
  "expected":1,
  "reviewer":"owner",
  "relation":"partial",
  "target":"NEW_EDITION_WB1",
  "scope":[0],
  "published":"2026-01-01",
  "effective_from":"2026-02-01",
  "effective_until":null
}
```

| Relation | Identity and scope |
| --- | --- |
| `revision` | Same ID, higher revision. Include all baseline item indexes. |
| `supersedes` | Separate document. Include all baseline item indexes. |
| `updates` or `partial` | Separate document. Explicitly supply the affected subset of baseline item indexes. |

The last selection is the project's current policy. Every selection points
back to the pinned report. Earlier decisions remain in history. There is no
automatic selection across overlapping policies. A withdrawal is recorded
through the source event stream. Keep different document IDs if editions
must coexist. Overwriting one ID removes the old text from the live store.

## 3. Compare as a reader

In a trusted launcher with `WARPBEAM_TOKEN` set for a reader, run
`warpbeam --home DIR --pretty edition compare < compare.json`.
A read-only agent can use `compare_edition` under `mcp --discovery` with
the same input. The default MCP catalog is unchanged.

```json
{"project":"PROJECT_KEY","as_of":"2026-02-01"}
```

Dates use YYYY-MM-DD. Start is inclusive and end exclusive. A null start
and end mean timing is unknown. Before publication or adoption the selected
edition is pending. Unknown timing, expiry or a changed target prompts
review without recommending a new citation. The date evaluates the latest
selection against **current** sources. It cannot rewind a database. A stale
citation still requires review even on a date before adoption.

CLI exit 5 means some claims need review. For MCP inspect `status` even when
the call succeeds. Any access or validation failure gives no verdict.
The reply distinguishes citation validity from project applicability.

- `source` identifies a still-current passage. `candidate` points to a
  possible counterpart. `basis` identifies the selected target anchor.
  Use `resolve` to inspect each available passage. Never treat a returned
  candidate or a match score as proof. The comparison returns no prose.
- `review` lists the affected indexes for each claim, its complete
  dependencies and a suggested reading order. Read `first` before `verify`.
  An unchanged passage in a superseding edition still needs verification.
  For reports pinned with `anchor/1` items (0.4.0+), an effective
  replacement edition marks those items `review_anchor` for manual re-location.
- An agent can use `expand_search` to look for exceptions or contradictory
  passages within its grant. The owner decides whether a change affects
  the statement. No model is called by WarpBeam.

## 4. Record the owner's judgment

Run `warpbeam --home DIR edition review < review.json` from the trusted
owner shell with the same scoped reader environment. This owner command is
never exposed over MCP. Use the ticket from the most recent comparison.

```json
{
  "project":"PROJECT_KEY", "as_of":"2026-02-01", "reviewer":"owner",
  "ticket":"COMPARISON_TICKET", "claim":"schedule", "decision":"revise"
}
```

Choose `revise`, `retain` or `defer`. The owner command rechecks the
comparison in a write transaction. Changes to the visible snapshot,
selection or review sequence invalidate old tickets. Recompare before the
next decision. Inspect `warpbeam --home DIR edition history` with
`{"project":"PROJECT_KEY"}` on stdin. The history includes owner labels,
source references and selections. Protect it as private data. A decision
does not clear an outdated binding. Save revised prose and a newly checked
manifest, then pin the new report separately.

## Matching boundaries

The comparison handles up to 2,048 indexed passages per edition. Pinning
stores fingerprints of the baseline paragraphs. Span hashes validate the
quoted range, while alignment compares the **whole containing passage**.
A paragraph is a useful comparison unit only when the import preserved
its boundaries. Standalone Markdown headings set the current context.
The nearest heading is a heuristic. Changes to definitions elsewhere,
nested scope and implied exceptions can escape it.

The matcher first looks for a unique body after removing an explicit
section prefix such as `§1`, `1、` or `1)`. Repeated bodies are ambiguous. For
rewrites it tries a unique shared opening sentence of at least ten terms,
then a Dice overlap on distinct tokens from the first 128 terms. At least
two tokens must match, the score must reach 0.55 and the next candidate
must trail by at least 0.12. Han characters count individually. Signed
numbers, percentages and a small English/Chinese modal vocabulary can
raise literal change flags. The matcher cannot establish semantics. A
missing match may be a rewrite or split. It proves no deletion.

Fingerprints can reveal information about short or guessable text. They
are private metadata. Owner labels are self-reported. Tickets are freshness
checks, not signatures. This preview does not monitor external sources,
certify compliance or measure human review time.
