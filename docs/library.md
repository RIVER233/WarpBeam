# Explore a local library · 0.2.0a7

[Hybrid retrieval and vector storage](projection.md)

[中文](library.zh-CN.md) · [SDK](sdk.md) · [Graph model](graph-v1.zh-CN.md) · [Version selection](editions.md)

This alpha ships a Chinese-language owner workbench. Use a private copy of trusted documents. The browser uses a local owner capability, which gives write access. Keep the terminal, URL, files and library directory away from agents. Open the complete address printed by the command. Refreshing a tab removes access until you reopen that address. Stop the process with Ctrl+C.

## Try the graph (real public IETF RFCs)

Run `warpbeam library --demo`. This creates a disposable library seeded with four verbatim public IETF RFC excerpts (BCP 78 attributed): **RFC 6749** (OAuth 2.0), **RFC 6750** (Bearer Token Usage), **RFC 9700** (OAuth 2.0 Security BCP, 2025) and **RFC 9110** (HTTP Semantics `token = 1*tchar` homonym trap). No model or internet connection is required.

1. In 发现 (Discover), **Authorization Grant** in RFC 6749 bridges via the shared OAuth 2.0 definition of **Access Token** to two contrasting **Proof-of-Possession** specs: RFC 6750 (Bearer over TLS does *not* require cryptographic proof-of-possession) vs RFC 9700 (DPoP *uses* proof-of-possession for sender-constrained tokens). RFC 9110 defines HTTP `token` differently (`short textual identifiers`) and does not join.
2. Below the verified paths, the zero-model deterministic candidate engine automatically surfaces unverified cross-document leads (e.g. explicit `[RFC6749]` citations and shared definitions) with a 1-click **预填到待核关系** prefill button—candidates never auto-enter the approved graph.
3. Choose 查看原文 to verify a passage, save both paths with 保存路径笔记, then choose 模拟 RFC 6750 更新 and 确认导入. Only the RFC 9700 path remains; under 复核 (Review), the note relying on RFC 6750 enters `needs_review` while the RFC 9700 note stays current.

![Two-hop real IETF RFC evidence paths and deterministic candidate leads](assets/library-zh.png)

## Use your own documents

Run `warpbeam --home ./study library --folder ./papers` from a private working directory. The folder is optional. The default domain is `library`. Choose an existing managed domain with `--domain NAME`, or a fresh domain for this trial. A domain with unmanaged heads requires explicit owner migration through [managed intake](import-owner.zh-CN.md). The hypothesis lab stays separate.

- 资料库 (Library) → 重新扫描 (Rescan) previews the chosen folder recursively, excluding hidden entries, symlinked files and the library directory. 导入资料 accepts multiple local uploads or a drop. Use trusted UTF-8 TXT or optional text-layer PDF, up to 32 MiB each. The browser workflow treats files as local notes. For title and DOI checks, use the catalog CLI. Uploads are temporarily copied until exit.
- Identity follows the relative path under the selected folder or the uploaded filename. Use the same folder root and domain on each run. Reusing a name can replace a different file. Renames create candidates with new identities. Same-content hints do not merge them. Missing files never withdraw a record. Use stable catalog IDs when renaming or moving material.
- Select the new items you want. Updates require explicit selection. 确认导入 publishes one item per transaction, with at most 100 per request. If a file or head changed, inspect the reported failure and rescan. Successful items survive partial failure.
- Select two or more documents and choose 对照已选 for side-by-side reading. Under a passage, 找联系 opens existing paths or a keyword search for other sources. 添加关系 records a proposed directed edge. Give both concepts, a verbatim quote and a definition from the same passage. For a method choose 估计 and bind its end concept. For an observation bind its start concept and specify observed or not observed. Confirm annotations separately under 复核. Owner names are local declarations.
- Matching concept names alone are insufficient. Definitions must match literally for a verified bridge. Two mentions only establish a shared term. A path does not prove causation. Automated general-purpose relation extraction is outside this alpha. The owner list shows the latest 500 edges. Each path query has a separate expansion budget.
- 跟踪结论 pins one claim to a live passage before the source changes. After importing an update, choose 选版与复核, the target, the relation and dates. Review the candidate wording before recording a decision. Reviewed claims retain their original citation. Keep your own archive. Use the CLI or SDK for multi-citation reports.
- The graph and labels share the SQLite store. Back up the whole stopped library before upgrading. Keep the backup for rollback. Old writers cannot interpret new review workflows.

## Reader integration

Create a dedicated reader grant with the existing [access controls](access.md). In the owner terminal run `warpbeam --home ./study enable-graph GRANT_ID`. Then start `warpbeam --home ./study mcp --graph` with that reader's token in its environment. Revocation disables both capabilities. The original `explore` probe stays unsupported. Graph access and discovery are independent flags.

Call `evidence_paths` with a start concept, optional first passage ref, optional goal and limit 1–10, or call `discover_candidates` (with optional `ref`, `query`, `limit` 1–25) for zero-model unverified cross-document leads within the reader's authorized scope. Read `neighbors`, `paths`, `leads`, `contrasts` and budget flags separately. Status describes two-hop results. A one-hop neighbor may be pending. Non-ASCII names are mapped to stable IDs. Only visible node labels are returned. Treat owner-authored text as untrusted content. The CLI owner workbench must not be exposed as a tool.

The reference test is `python -B -m unittest discover -s tests -p test_library.py` in a trusted checkout with WarpBeam installed. Optional UI testing uses `node scripts/verify_library.cjs` with PLAYWRIGHT_CORE, CHROMIUM and optionally WARPBEAM_CLI set to local paths.

## Read across documents

Choose **联读** beside a passage to see other sources, then **查看原文** to check context. Use **换词补检** to try a different term. Keyword search works out of the box. For optional English semantic retrieval, install NumPy, ONNX Runtime and tokenizers in a separate environment. Supply the two hash-pinned files from [the local provider](../src/warpbeam/local_bge.py) via `warpbeam --home ./study library --bge-dir ./model`. After importing or revising sources, click **更新语义索引**. The model is never downloaded automatically.

## Inspect evidence for a question

In 资料库, type a question and click **按问题找证据**. Review one passage per document and its matched terms. Use **联读此段** to branch out or **跟踪此段** to record a dependency. Enter still searches source text. Keyword lookup works without a model. When using a local encoder, update its index after changes.
