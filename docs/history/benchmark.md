# Historical benchmark · 0.1.0

[Archive · 历史资料](../README.md#archive) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

> For the MCP preview see [reproducible database experiments](../reference/systems.md) and [public cases](../benchmarks/evidence.json). The historical comparisons below have a different workload and measurement boundary.

This report uses selected excerpts and owner-supplied edition metadata. The 69 decisions include 27 observations of nine RAG sentences across three states. Some labels are derived from exact text differences. The scope check covers two unauthorized calls. Ablations include simulated changes to review policy. The latency units differ by implementation (batch comparison, path history or single key). The historical 1.32 ms SDK run used rc15. The 0.1.0 repeat measured 1.08 ms. The separate evaluation harness is not bundled here. These figures do not evaluate 0.2 graph discovery.

To test edition tracking, revision binding and permission isolation outside development fixtures, `0.1.0` (introduced in `0.1.0rc15`) was evaluated on a fresh, disjoint set of **13 public documents** across **4 document families** (none used during `rc1–rc14` development):

- **JSON standard (`supersedes`):** IETF RFC 7159 (2014) → RFC 8259 (STD 90, 2017) — UTF-8 `MUST` requirement, IEEE 754 precision wording and verbatim moved clauses.
- **TLS security (`supersedes` + `updates`):** IETF RFC 5246 (TLS 1.2) → RFC 8446 (TLS 1.3) + RFC 8996 (deprecating TLS 1.0/1.1) — removed TLS 1.2 PRF, IANA section renumbering (`Section 12 → Section 11`), verbatim moved definitions and unmatched external updates.
- **CBOR (`partial` + policy windows):** IETF RFC 7049 → RFC 8949 (STD 94) — byte-length errata (`29 → 49`), IANA rewrite, in-scope verbatim moved clause, out-of-scope clauses (`none`), plus `upcoming` (pre-effective-date) and `legacy` (pinned old edition) project controls.
- **Landmark preprints (`revision` + `withdraw` + identical restore):** `arXiv:1706.03762` (Attention v1→v7), `arXiv:2106.09685` (LoRA v1→v2) and `arXiv:2005.11401` (RAG v1→v4, followed by controlled withdrawal and identical-byte restoration) plus document-allowlist unauthorized probes.

All **69 claim-citation evaluations** (35 substantive changes/withdrawals/restorations, 34 non-substantive verbatim/moved/out-of-scope/window controls) run offline with zero remote LLM calls. Edition relations and scopes are explicitly registered by the benchmark harness rather than inferred automatically.

## Competitor comparison (same 69 held-out evaluations)

| System | Substantive misses / 35 | Unnecessary high-priority / 34 | Cross-doc misses / 9 | Identical-restore misses / 9 | Median latency (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Whole-repo Git `HEAD` | 0 | 34 | 0 | 0 | — |
| Content-hash match | 18 | 0 | 9 | 9 | — |
| LightRAG `1.5.7` (`JsonKVStorage` only) | 18 | 14 | 9 | 9 | 0.03 |
| Lexical similarity auto-rebind (Jaccard ≥ 0.60) | 20 | 0 | 4 | 9 | — |
| Git `2.43.0` per-file (`git log -1 -- <path>`) | 9 | 16 | 9 | 0 | 1.09 |
| **WarpBeam `0.1.0` (`warpbeam.sdk`)** | **0** | **0** | **0** | **0** | **1.32** |

Notes on fairness and failure modes:
- **Git per-file** matches WarpBeam on single-file linear revisions and identical-byte restores, but cannot track cross-document `supersedes`/`partial`/`updates` (9/9 missed) and flags every unchanged sentence in a modified file as needing high-priority review (16/34).
- **LightRAG `1.5.7`** was exercised strictly at its local `JsonKVStorage` + `compute_mdhash_id` persistence layer (not its full LLM graph query pipeline). Because identical paragraphs across old and new RFCs hash to the same content key, upserting the new RFC overwrites `full_doc_id` on shared verbatim chunks (causing the 14 false positives) while still missing all 9 cross-document updates and 9 identical-byte restorations.
- **Similarity auto-rebind** silently accepts subtle normative or numeric edits (`Section 12 → Section 11`, `29 → 49`, LoRA abstract revisions) as valid, missing 20/35 substantive changes.
- **WarpBeam `0.1.0`** recorded **0** scope-isolation leaks on unauthorized reader probes and flagged **4/4** expected numeric/section shifts.

## Systematic ablations

| Configuration | Substantive misses / 35 | Unnecessary high-priority / 34 | What breaks when removed |
| --- | ---: | ---: | --- |
| **Full WarpBeam `0.1.0`** | **0** | **0** | Baseline |
| `w/o revision-binding` (content-only) | 9 | 0 | All 9/9 identical-byte restorations pass silently |
| `w/o clause-level triage` (whole-doc invalidation, `rc12`/`rc13` style) | 0 | 22 | Verbatim & moved clauses stay stuck in high-priority review |
| `w/o edition relations & scope` (`audit-report` only) | 9 | 16 | All 9/9 cross-doc RFC updates/supersessions are missed and unchanged sentences in revised preprints spike review load |

Storage-path ablation (`scripts/systems.py --sizes 1000 10000`) on `0.1.0` (`rc15`+ core) confirmed zero regression relative to `rc13`: at 10,000 short documents with a 128-document reader grant, bulk load ran at **16,615 docs/s**, scoped `search_128` P50 was **1.85 ms** (P99 **2.57 ms**) and 64-citation `audit_64` P50 was **2.41 ms** (vs **151.55 ms** without `passage_ranges` in `rc12`).

## Scope limits

These measurements verify deterministic revision tracking, cross-edition clause triage, permission isolation and storage mechanics. They do **not** measure real-world human review time, long multi-column PDF extraction accuracy or autonomous cross-paper scientific discovery quality.
