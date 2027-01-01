# Changelog

## [0.4.1]

- **Python distribution** — Install the text core with `python -m pip install warpbeam==0.4.1`. The package description links to versioned documentation. The GitHub wheel and source archive are checked against the same tag before publication to TestPyPI and PyPI.
- **Offline upgrades** — Management 0.9.1 requires core 0.4.1 and retains support for pinned 0.4.0 recovery sets. The offline rehearsal now includes upgrades and rollbacks from 0.4.0. Management remains a separate GitHub download.

## [0.4.0]

- **Canonical normalized text & verified window origins (`text/1`):** New indexed extractions record normalized source blocks (`representations`, `text_blocks`) and verified window-to-document origin maps (`window_spans`) alongside compatible `chunk/1` passages. Projection rebuilds replay identical `wb1:` windows without altering approved text, legacy libraries stay readable without backfill, and `vault verify` validates the text-to-passage mapping end to end.
- **Continuous reading & chunk-independent text anchors (`anchor/1`):** Added opt-in `read_continuous`, `locate_evidence`, and `resolve_anchor` via `ScopedReader`, `ScopedReader.tool_specs(include_ranges=True)`, and `warpbeam mcp --continuous`. Quotes up to 4,096 Unicode code points can span multiple retrieval windows within one source block and stay independent of chunk boundaries; graph relation previews now verify quote uniqueness against source locations rather than overlapping FTS windows.
- **Anchor-pinned reports, notebooks & transitive claim dependencies (`report/2`, `knowledge/3`):** `audit_report`, `audit_evidence`, `pack_asset`, `audit_asset`, and notebooks accept `anchor/1` items alongside `wb1:` references and share transitive `depends_on` → `basis` dependency expansion. Rebuilding search projections preserves anchors while reparsing fails closed with `representation_changed`, edition comparisons flag anchor items as `review_anchor`, and candidate signals invalidate automatically on reparse. Added offline cost and projection benchmarks (`scripts/bench_text_projection.py`, `scripts/bench_anchor_audit.py`).
- **Scoped investigation and reading plans:** Python callers can pass a query to `ScopedReader.investigate` and opt into `ranking="balanced"` to share the structural budget across depths. The default remains `"explore"`. The new `trace_candidates` returns query matches and directed one- or two-step citation paths separately. Its optional `read_budget` limits the reading plan without restricting the search.
- **Experimental mixed retrieval:** `ScopedReader.retrieve` expands a query, a passage reference or both for up to three hops. It combines content and structural signals, with graph expansion available by explicit opt-in to authorized readers. Query matches can start independent routes. Use `restart=False` to stay with the seed or `restart="adaptive"` to reprioritize routes each round. Review each step before citing a lead. See the [SDK guide](docs/reference/sdk.md#experimental-mixed-retrieval-in-python).
- **Evaluation:** New offline benchmarks cover [revision integrity and claim impact](docs/benchmarks/lifecycle.zh-CN.md), [citation paths](docs/benchmarks/acl-paths.zh-CN.md), [reading coverage with mismatched seeds](docs/benchmarks/reading.zh-CN.md) and [mixed retrieval](docs/benchmarks/multihop.zh-CN.md).
- **Management 0.9.0 & upgrade path:** Optional management 0.9.0 requires core 0.4.0, records and reviews `knowledge/3` anchor assets, and verifies pinned `recovery/1` sets from 0.2.0 through 0.3.2. The [offline transition](docs/guides/upgrade-0.3.md) also checks rollback from 0.3.2.

## [0.3.2]

- Reuse verified lexical indexes, exact vector matrices and incident signals within a scoped reader. Reauthorize each request and check the visible generation before returning results.
- Refresh changed documents after managed passage sync. New vector tables use ordinary SQLite row storage. Existing tables stay readable. The [Chinese paper benchmark](docs/benchmarks/csl.zh-CN.md) and [RFC replay](docs/benchmarks/rfc-refresh.zh-CN.md) describe the cold and warm paths.
- Include benchmark JSON and offline runners in source distributions. Keep the installed-package comparison against the checkout.
- Management 0.8.2 requires core 0.3.2 and verifies pinned 0.3.1 recovery sets. The [offline transition](docs/guides/upgrade-0.3.md) also checks rollback from 0.3.1.

## [0.3.1]

- Start with `agent guide start` or use `agent capabilities PROFILE --workflow inventory`. The unfiltered commands still provide the full guide and workflow catalog. Both bundled skills load detailed procedures by task.
- The optional management package 0.8.1 requires core 0.3.1 and accepts pinned 0.3.0 recovery sets alongside earlier supported versions. The offline kit rehearses upgrades and rollback from both 0.3.0 and 0.2.0. See [upgrade and rollback](docs/guides/upgrade-0.3.md).

- Page `list_documents` in MCP and Python with `offset`, `next_offset` and an optional `listing_id` pin. Discard partial listings on `snapshot_changed`. The count remains page-local.
- Use `agent capabilities PROFILE` to check the tools advertised by a fixed profile and identify missing workflow steps. Reader startup instructions explain inventory and evidence checks.
- Add a [five-round RFC replay](docs/benchmarks/0.3.0.md) of the published v0.3.0 package and verify release inputs, Git history and offline archives before publishing.

## [0.3.0]

- New reader profiles expose six MCP tools for search, citation checks and report review. Use `--graph` for extended evidence and graph tools. The compatibility probe `explore` no longer appears in discovery.
- Bind one inbox per domain. Use `library_scan` to preview. Moving paths requires a reviewed selection and `confirm_moves:true`. Each publication still needs an approved plan. Compact UTF-8 replies preserve both MCP result formats.
- Keep the registered server name when checking a rotated setup profile. Optional desktop pairing and the per-user broker require separate consent and host verification.
- Check indexed PDF passages by physical page. Inspect missing text layers and coverage before approval. Rollback restores the previous indexing state, including after an upgrade from 0.2.0.
- Restore verified Vault copies with WAL enabled. Native snapshots reflect capture time. The optional management package 0.8.0 requires core 0.3.0 and accepts pinned `recovery/1` manifests from 0.2.0, 0.3.0rc1 and 0.3.0rc2. Reconcile later withdrawals before reopening a library.

See [upgrade and rollback](docs/guides/upgrade-0.3.md). The text core requires Python 3.11–3.13 with SQLite FTS5. The frozen `agent/1` contract is unchanged.

## [0.2.0] · 2026-12-23

First stable `0.2.0` release of **WarpBeam** (renamed from `WarpBeam-MCP` to reflect its SQLite evidence-database core across Python SDK, CLI, loopback HTTP, and MCP stdio).

### Storage, Concurrency & Security Hardening
- **Per-domain persistent FTS5 partitions (`fts_d_<hash>` + `domain_meta`):** Full-domain lexical reads now query dedicated per-domain FTS5 tables directly (zero copy, zero cross-domain BM25 IDF leakage), with automatic `indexed` count verification and fail-safe fallback to `temp.scoped` on legacy or desynchronized databases. Cuts warm 100k-document full-domain P50 from **`412.70 ms` → `0.10 ms`** (cold first read **`94.78 ms`** preserving byte-identical `agent/1` sequential SHA-256 `snapshot_id`; trade-off: +23% DB size at 100k).
- **Default SQLite WAL + unconditional `synchronous=FULL` + persistent `Service` RO pool:** Newly created libraries enable `PRAGMA journal_mode=WAL` with concurrent-creation lock retry; every write connection enforces `PRAGMA synchronous=FULL` and `PRAGMA trusted_schema=OFF`. Under 4 independent OS reader processes racing 12 × 80-doc write batches, WAL achieves **`34,747 reads/s`** vs `16,628 reads/s` in `DELETE` mode (**2.09×** throughput) and cuts reader **P99 by 24.7×** (`9.62 ms → 0.39 ms`) with `0` busy errors.
- **`PRAGMA data_version`-verified caching & fail-closed `temp.scoped` hygiene:** `CachedConnection` caches verified `snapshot_id` and restricted `temp.scoped` projections across unchanged `data_version` (cutting 100k 128-doc scoped search from `1.97 / 4.71 ms` → **`0.33 / 0.58 ms`** P50/P99 and persistent stdio MCP P50 to **`0.20 ms`**), while purging `temp.scoped` immediately on grant switch, auth failure (post-rollback), or revocation.
- **Resource & backup hygiene:** Added `.close()` and context-manager protocol to `ScopedReader`, dead-thread eviction and locked vector-cache switching in `Service`, clean pool shutdown on `mcp.serve()` exit, and `domain_meta`/`fts_d_*` verification in `vault.check()`.

### Retrieval & Bilingual Recall
- **128-character word-aligned sliding-window overlap:** Long prose paragraphs (`> 1,000` chars) now overlap up to 128 characters across split boundaries while staying `≤ 1,000` chars and preserving frozen `chunk_id` hashes for all `≤ 1,000`-char paragraphs (boundary-crossing phrase recall `0/6 → 6/6`).
- **Zero-dependency CJK 2-grams & English inflection overlap:** Upgraded `projection._tokens` to emit CJK character bigrams (`4/4` Top-1 precision vs single-character distractors), added lightweight English morphological normalization in `selection.py`, and fixed greedy `_ZH_DEF_RE` + CJK content-token filtering in `candidates.py` (Chinese cross-doc definition bridges `0 → 3` pairs).

### Benchmarks, Testing & Documentation
- Added three offline, zero-network benchmark suites and committed raw JSON baselines: `scripts/bench_acl_isolation.py` (`acl-isolation.json`), `scripts/bench_living_corpus.py` (`living-corpus.json`), and `scripts/bench_mcp_and_recall.py` (`mcp-wal-recall.json`), plus `--rounds 5` and `encode_ms`/`engine_ms` breakdown in `scripts/rfc_retrieval.py`.
- Added 9 dedicated regression & security invariant tests in `tests/test_optimizations.py` (**357/357 tests passing, 0 skipped**, full `verify_dist.py` sdist/wheel audit green).
- Refreshed bilingual homepages (`README.md`, `README.zh-CN.md`), dark-mode adaptive diagrams (`review-dark.svg`, `review-dark.zh-CN.svg`), ecosystem stack diagram, non-goals, and repository branding (`RIVER233/WarpBeam`).

## 0.2.0rc2 · 2026-12-21

- Revisit a delivered claim with a pinned vault, portable knowledge record and optional graph review versions. Identify changed evidence and affected dependent claims.
- Opt into a publication journal for a managed domain. Export a snapshot-relative delta and replay a chosen position into a fresh, paused library. See [scope and retention](docs/guides/history.md).
- Use scoped evidence notebooks across sessions, check derived resources, and query authorized passages and blocks through MCP. Recheck external leads against local originals.
- **Upgrade from RC1** — Browser workbenches have retired. Use the [agent workflow](docs/guides/library.md) and the setup panel. Back up the private library and client configuration before changing versions. Validate a separate copy and issue fresh grants after restore. [Installation and recovery](docs/setup.md) · [安装与恢复](docs/setup.zh-CN.md).

## Agent workflows · 0.2.0rc1+s2.mcp1

- Retired the library, lab, project and review browser interfaces, their demo pages and browser tests. The remaining setup panel configures agents, grants and document parsers. See the [migration guide](docs/guides/library.md).
- Graph-enabled MCP profiles can now expand searches, audit citations and compare pinned editions. Submission and review of findings use separate opt-in permissions.
- Owner commands support parser configuration, offline imports, OCR, rollback and legacy suggestion review. The removed workbench model registry is no longer used. Existing local settings are preserved.
- The following entries are historical. Commands and demonstration assets mentioned there may have been retired.

## First MCP preview

- Start a verified stdio profile with `agent setup`. Use separate grants for readers, inbox imports and library maintenance.
- Request graph data with `evidence_paths` and `canvas: true`. Preview quoted relations without publishing them.
- Verify and restore library snapshots, check cache integrity and track local MinerU limits.
- CI now uses Node 24 actions and probes an installed MCP session in every Linux configuration.

Earlier entries describe development milestones. They do not imply published tags in this repository.

## [0.2.0rc1] - 2026-12-17

- Wired 2-hop provenance expansion (`hops=2`, `limit=5`) and reranker-free flexible passage allocation directly into the `warpbeam library` workbench (`investigate` and `locate`), rendering hop-by-hop provenance slots with inline bridge quote expansion.
- Upgraded `warpbeam library` with default Compact Mode (`精简模式` / `完整模式`, shortcut `M`), P0 dialog focus return on `Esc`/close, Case-Closed review progress meter, Contrast Duel cards, keyboard navigation (`J/K`, `/`), non-blocking toast feedback, `prefers-reduced-motion`, and dynamic version footer.
- Added the scoped, read-only `investigate_evidence` tool to `mcp --graph` and `ScopedReader.tool_specs(include_graph=True)`, preserving fail-closed authorization, revision verification, and zero auto-writes to `graph_links`.
- Curated bilingual READMEs with H29 head-to-head LightRAG `v1.5.9rc2` full-KG proof, recorded lightweight workbench and CLI/MCP GIFs (`docs/assets/demo-workbench.gif`, `docs/assets/demo-cli.gif`), and added the zero-dependency interactive install & demo portal (`docs/index.html`) for GitHub Pages.

## [0.2.0a8] - 2026-12-17

- Added submodular query-term and sub-clause coverage to `fusion.fuse_blocks` and `ScopedReader.search_blocks` without introducing any cross-encoder reranker.
- Enabled reranker-free flexible passage allocation (`search_passages(..., localize=True, flexible=True)`) as the default no-reranker production path, combining global passage cosine, uncovered-term coverage, and intra-document shingle overlap penalties under the exact character budget.
- Extended `ScopedReader.investigate(..., hops=0|1|2)` with authorized, revision-checked 1-hop and 2-hop provenance expansion (`path`, `hops`) over direct citations and matched definitions, keeping surface co-occurrence out of approved graphs and preserving zero auto-writes.
- Added asymmetric NLI calibration (`calibrated=True`) and same-document sibling context windows (`context_window=True`) to `evidence_review.verdict` and `ScopedReader.assess` to curb false counterevidence proposals while preserving fail-closed abstention on weak or conflicting evidence.

## [0.2.0a7] - 2026-12-17

- Diversify lexical and semantic block matches. Review shared names beside separately authorized, accepted graph links. Optionally score up to five candidate passages per source and reallocate reading slots.
- Check a claim against up to three live passages using a caller-supplied classifier. Abstain on conflicting signals. All proposals still require review.
- Start with an isolated two-source tour from an empty library. Introducing the owner source storage protocol and reusable conformance tests. SQLite remains the sole implemented database.

## [0.2.0a6] - 2026-12-17

- Select one passage per document for a question with the optional SDK flag `localize=True`. Keep document order and the original total character ceiling. Include the current source, exact text and matching terms.
- Open **按问题找证据** in the library to compare those passages, then follow a lead or track its dependency. The default keyword route needs no model.

## [0.2.0a5] - 2026-12-17

- Rank distinct documents by passage similarity, lexical matches or both. Compare pinned lexical results with an optional second search for uncovered terms.
- Reuse unchanged passage vectors inside each document. Check authorization and revision again after inference.
- Open 联读 in the library to inspect evidence beside the selected passage. An optional local English encoder can supplement keyword matches. Every relationship still requires review.

## [0.2.0a4] - 2026-12-17

- Added reader-scoped document search and reading leads with optional structural bridges. Compare BM25, dense cosine, RRF and normalized linear fusion using the [SDK](docs/guides/projection.md).
- Added owner-only, budgeted SQLite vector synchronization with revision-bound invalidation, checked model identities, and atomic publication after inference.
- Reduced administrative co-citations, consolidated competing bridges per document pair and distinguished unsent items from model rejections. All suggestions remain unverified.
- Preserved the default lexical interface. No new mandatory dependency.

## [0.2.0a3] - 2026-12-17

- Added explicit non-thinking LLM controls (`LLMConfig.thinking`, `LLMConfig.extra_body`, bumped default `max_tokens=2048`) and fail-closed truncation detection (`SourceError("llm_truncated")` on `finish_reason == "length"`) in `warpbeam.llm_extract`.
- Added opt-in incremental ingest-time LLM concept normalization (`WarpBeam.sync_llm_concepts`, cached in SQLite `candidate_llm_docs`/`candidate_llm_signals` with automatic revision/withdrawal invalidation and strict reader allowlist scoping) and tiered low-confidence candidate denoising (`llm_extract.denoise_candidates`), preserving direct structural citations (`direct_citation: true`) and matched definitions without LLM veto.
- Filtered boilerplate academic stopwords, pure numeric ranges (`2-4`), and high-DF indirect third-party co-citations (such as universal `RFC 2119` mentions across unrelated RFCs) in `warpbeam.candidates`.

## [0.2.0a2] - 2026-12-17

- Replaced the fictional four-file demo in `warpbeam library --demo` with verbatim public IETF RFC excerpts (**RFC 6749** OAuth 2.0, **RFC 6750** Bearer Token Usage, **RFC 9700** OAuth 2.0 Security BCP 2025, and **RFC 9110** HTTP `token = 1*tchar` homonym trap; BCP 78 attributed in `THIRD_PARTY_NOTICES.md`).
- Added the zero-model, incremental, read-scoped cross-document candidate engine (`warpbeam.candidates`, `WarpBeam.sync_candidates`, `ScopedReader.discover_candidates`, MCP `--graph` tool `discover_candidates`, and 1-click prefill cards in the local library UI). Candidates stay strictly unverified and never auto-enter the approved graph or leak unauthorized documents.
- Added strictly opt-in, zero-dependency cheap-LLM candidate drafting (`warpbeam.llm_extract.propose_from_reader`) using stdlib `urllib.request` for any OpenAI-compatible endpoint with fail-closed verbatim quote, unique-span, and stance-conflict verification.
- Marked plain-text exact matches without detected heading hierarchy with explicit `context_unknown: true` in `clauses.py` and surfaced the scope warning in the library edition review sheet.

## [0.2.0a1]

- Added the local owner library, folder previews, selective imports, comparison, edition review, two-hop evidence paths and versioned note dependencies.
- Added opt-in SDK and MCP graph reads. Default agent/1 operations are unchanged.
- Moved SDK review writes to the owner handle, eliminated incidental raw SDK text files and aligned tool arguments with reader methods. See [migration](docs/reference/sdk.md).
- Scoped supplemental retrieval before its 2,000 passage budget. Track parent headings and selected plain-text scope changes in new pins.
- This alpha requires explicit annotation and review. The demo uses fictional records.

## [0.1.0] - 2026-12-16

First integrated `0.1.0` release candidate ready for public release review (P0–P5 audited offline; P6 publication remains a separate maintainer decision).

### Highlights
- **Unified bilingual homepage & cross-linked offline demos:** Reorganized [README.md](README.md) and [README.zh-CN.md](README.zh-CN.md) around three audiences (general users & researchers, KB developers & researchers, and database & systems engineers). Cross-linked docs/showcase.html (retired) (HTTP RFC 9110 + BERT `arXiv:1810.04805` v1→v2), docs/editions.html (retired) (9-claim procedure matrix), and docs/playground.html (retired) (27-state withdrawal/restore replay) with refreshed screenshots and zero-network CSP.
- **Version-aware evidence engine & edition triage:** Zero-dependency Python standard library + SQLite FTS5 core (`wb1:` revision-bound citations, fail-closed `409 stale` without replacement text leakage, durable tombstones, `edition pin/select/compare/review/history` across `revision`/`updates`/`supersedes`/`partial` relations, effective date windows, and clause-level triage).
- **Typed Python SDK & frozen transports:** Stable zero-dependency [`warpbeam.sdk`](docs/reference/sdk.md) (`WarpBeam`, `ScopedReader`, `tool_specs()`, typed exceptions) alongside frozen `agent/1` CLI, single-user loopback HTTP, and MCP stdio (`2025-11-25`) plus opt-in `discovery/1` MCP tools and local owner lab.
- **Database engineering & independent benchmark:** Verified 10k/100k SQLite performance (`19,392 docs/s` ingest, `1.57 ms` scoped search P50, `2.04 ms` 64-citation audit P50) and crash-injection recovery ([docs/systems.md](docs/reference/systems.md)), plus a disjoint 69-case public benchmark comparing against Git per-file, LightRAG `1.5.7` KV persistence, content-hash, similarity auto-rebind, and three core ablations ([docs/benchmark.md](docs/history/benchmark.md)).
- **Offline CI coverage:** Added `examples/public_editions.py --check-page` and `examples/sdk_quickstart.py` to `.github/workflows/check.yml`.

## [0.1.0rc15] - 2026-12-15

- Added a stable, typed, zero-dependency Python SDK (`warpbeam.sdk` and top-level
  `WarpBeam`, `ScopedReader`, `StaleEvidenceError`, `UnauthorizedError`,
  `ConflictError`, `ValidationError`) plus `ScopedReader.tool_specs()` for agent
  frameworks. See [SDK guide](docs/reference/sdk.md) and [quickstart](examples/sdk_quickstart.py).
- Added a bilingual real-corpus offline showcase (docs/showcase.html (retired),
  `python3 examples/public_editions.py --check-page`) featuring HTTP RFC 9110
  (`supersedes` RFC 7231, `partial` RFC 7230, `updates` RFC 3864) and BERT
  (`arXiv:1810.04805` v1 → v2).
- Published an independent 69-case public evolution benchmark, competitor
  comparison (Git per-file, LightRAG `1.5.7` KV layer, content-hash, similarity
  auto-rebind, whole-repo HEAD) and systematic ablation study in
  [docs/benchmark.md](docs/history/benchmark.md). Default `agent/1` contracts and `rc13`
  10k-document performance remain preserved.

## [0.1.0rc14] - 2026-12-15

- Pin a report before revision, select a project edition and compare
  individual clauses with scoped readers. Preserve explicit review history.
- Offer compare_edition via opt-in discovery MCP. Default agent/1 is unchanged.
- Try demo --editions or the bilingual adoption replay (retired).

## [0.1.0rc13] - 2026-12-15

- Skip projection cleanup for a new key and track optional passage ranges
  under the same transaction as the source and index.
- Probe authorized document keys for scoped snapshot hashing and BM25.
  Keep the legacy scan when a range is missing or incomplete.
- Add reproducible [systems workloads](docs/reference/systems.md), process-exit
  recovery tests and an SQLite page-limit failure probe.

## [0.1.0rc12] - 2026-12-15

- Check joint citations with audit-report and opt-in MCP audit_report.
  Return affected claim IDs and item positions in one reader snapshot.
- Try demo --report, open the bilingual offline replay (retired)
  or recompute all 27 synthetic cases with python examples/impact.py --check-page.
- The default agent/1 tools and schemas are unchanged.

## [0.1.0rc11] - 2026-12-15

- Check up to 64 citations and optional quote hashes in a single scoped
  snapshot via audit-evidence or discovery MCP audit_evidence.
- Replay a prediction, conflicting measurements, withdrawal, identical
  restoration and permission revocation with warpbeam demo --falsification.

## [0.1.0rc10] - 2026-12-15

- Combined rc9 and rc10. Optional two-pass evidence assessment with reverse-order
  verification, scoped quote checks, abstention, and read-only review alternatives.
  No separate rc9 artifact. Default discovery and owner approval remain unchanged.

## [0.1.0rc8] - 2026-12-15

- Optional trusted, local passage scoring in discovery sessions. Rerank up to 24
  lexical matches and 12 same-document neighbors without changing quote anchors.
  No default model or additional core dependencies.

## [0.1.0rc7] - 2026-12-14

- Added scoped natural-query retrieval to opt-in discovery and a read-only
  host loop for model reformulation, competing explanations and abstention.
  Default search, agent/1 and owner decisions are unchanged.

## [0.1.0rc6] - 2026-12-14

- Added opt-in discovery/1 MCP checks for quoted claims, cross-document links
  and potential counterexamples, with scoped counterevidence search.
- Added a separate proposal permission, owner review page and paired reports
  for unique findings, incorrect links and review time. No hosted model required.

## [0.1.0rc5] - 2026-12-14

- Compare two distinct definition sentences while preserving both citations.
  An explicit second-reader decision is shared within the same rule revision.
  Reversals invalidate old prediction pins. Check vetoes under both wordings.
- Import individual TXT or optional text-layer PDF papers through owner preflight,
  with title and DOI checks, original bytes and page-specific evidence.
  Existing rc4 projects remain readable. Owner guide (中文) (retired).
- Distinguish narrowly anchored English revision statements from unexplained
  same-source numeric differences in the local comparison API.

## [0.1.0rc4] - 2026-12-14

- Added a persistent, local owner workflow with `warpbeam lab --project DIR`.
  Preview and approve two text excerpts, review their meanings, register a
  falsifiable prediction and add independent measurements after registration.
  See the project guide (中文) (retired).
- Added reviewed evidence links, managed intake, bounded rule evaluation,
  separate definition and result anchors, source challenges and live replay
  of conflicting tests. Use `warpbeam lab --demo` for a disposable example.
- Preserved the agent/1 contract. Owner experiments use separate local entry
  points. Project mode requires a dedicated directory and a local filesystem
  with hard links. No automatic paper extraction or truth adjudication.

## [0.1.0rc3] - 2026-12-13

- Added `warpbeam gui` for owner-managed grants, revocation, scoped MCP launch
  profiles and proposal review. See [Windows and Linux setup](docs/guides/desktop.md).
- Normalized Windows directory handling for invalid manifests. Tested 60 cases
  with Python 3.12 on Windows and Linux. On Windows without symlink privileges
  the object rejection test uses a directory and a simulated symlink.
- Public author name is `river233`. No email is included in package metadata.

## [0.1.0rc2] - 2026-12-13

- Fixed an upgrade check that could run the installed candidate twice. The probe
  now verifies the archived dev3 wheel, rejects old reference syntax, and checks
  the exact evidence identity recovered by searching a copied database.
- Added regression tests, archive content comparisons, version checks for the
  installed CLI and MCP server, and digest pins for CI tools and optional PDF tests.
- Clarified the scope of local release evidence in the [audit](docs/history/release-audit.md).
  Runtime behavior and the RC1 agent fixture are unchanged.

## [0.1.0rc1] - 2026-12-13

First public release candidate of the local-first, revision-aware evidence core.

### Added
- **Revision-bound evidence core (`wb1:`):** Closed `source/1` event ingestion and atomic SQLite FTS5 indexing (`warpbeam ingest`, `warpbeam source apply`, `warpbeam source status`), monotonic per-document revision watermarks, durable tombstones preventing late upsert resurrection, and fail-closed `409 stale` (exit `5`) resolution with zero replacement text leakage.
- **Optional text-layer PDF support:** Opt-in `pypdf==7.0.1` extra (`pip install '.[pdf]'`) with 1-based page tracking and deterministic quality rejection for blank/corrupt text.
- **Unified local transports (`agent/1`):** Shared service core across CLI, single-user loopback HTTP (`warpbeam serve`), and MCP stdio (`warpbeam mcp`, protocol `2025-11-25`) with frozen 20-exchange contract tests and defensive HTTP framing (including graceful `413` drain).
- **Database-native agent governance:** Per-client, per-domain, and document-allowlist (`--doc`) bearer grants, connection-local SQLite `TEMP VIEW` read isolation (preventing BM25 IDF and snapshot fingerprint leaks), owner review queue with competing-proposal conflict resolution, same-grant idempotent retries, and a trigger-maintained 1,000-event audit ring.
- **Offline evaluation & wheel-only demos:** Isolated 6-mode retrieval ablation (`warpbeam evaluate --mode all`) preserving the Chinese `han` ranking regression counterexample, `warpbeam demo --walkthrough` (disposable full lifecycle replay), `warpbeam demo --export DIR` (byte-identical wheel export), `--version`, `--pretty`, UTF-8 terminal output, and distinct `missing` (exit `4`) manifest errors.
- **Repository & release governance:** English and Simplified Chinese READMEs, timed walkthrough guide, architecture diagrams, explicit limitations, dependency and license inventory, contribution/security/support policies, and offline CI verification (`scripts/verify_dist.py`, `scripts/verify_mcp.py`, `scripts/verify_upgrade.py`).
