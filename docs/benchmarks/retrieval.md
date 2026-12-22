# Finding related RFCs from a passage · 从原文寻找相关规范

[English overview](../../README.md) · [中文概览](../../README.zh-CN.md) · [Per-task results](rfc-retrieval.json) · [Runner](../../scripts/rfc_retrieval.py) · [Inputs and labels](../../scripts/rfc_tasks.json)

## Where the second hop helped · 第二跳帮在哪里

Of 18 tasks with known targets, the extra hop completed one more task. It retrieved one additional target on each of `email_dmarc` and `rpki_bgpsec_2hop`. The first hop accounted for six of the eight additional hits over linear search. For a reader looking for a related document quickly, the vector baseline was faster. When missing a dependency matters, start with one hop and follow unresolved leads selectively.

| Method · 方法 | Target hits · 目标命中 | Complete tasks · 全中题 | P50 ms | P95 ms |
| --- | ---: | ---: | ---: | ---: |
| LightRAG 1.5.9rc2 naive | 24/37 | 9/18 | 18.28 | 76.56 |
| WarpBeam 0.2.0rc2 linear | 25/37 | 11/18 | 160.58 | 225.35 |
| WarpBeam 0.2.0rc2 one hop | 31/37 | 13/18 | 395.39 | 471.79 |
| WarpBeam 0.2.0rc2 two hops | 33/37 | 14/18 | 505.72 | 843.56 |

第二跳在邮件认证和路由安全两题中各补回一个目标，但只让一道题从部分命中变成全部命中。另有两题 `email_mtasts` 和 `webrtc_dtls_srtp`，四种方法都没找到任何标注目标。样本以技术规范为主，编号和交叉引用丰富。对论文、内部文档或开放问答应另测。

**Finding a document and proving a link are separate outcomes.** Two-hop retrieval returned all expected documents for `pkix_ct2_obsolete` and `ssh_conn_2hop` while reporting `insufficient_evidence`. A text match can identify a useful document even when the relationship needs more evidence. All six controls without a labeled path returned that status too. LightRAG's vector call returns ranked candidates. We did not score it for a relationship decision.

**命中和关系证明分开计分。** 上述两道正例虽找齐了文档，仍然缺少足够的结构证据。另有六道无标注路径的对照题，两跳均提示证据不足。对照题只参与延迟统计，不把候选列表当作错误回答。实际交付还要检查[原文、审阅决定和独立试验](../guides/reports.md)。

## Protocol · 复测条件

- The fixture pins 36 RFC text files by SHA-256. Cleaning removes page headers and short blocks and stops after reaching 16,000 characters per document at a paragraph boundary. Both systems index the same 2,281 passages with the [local BGE encoder](../guides/projection.md). The benchmark uses labeled starting documents. The fixture query locates a passage within the top 20 lexical matches, with a fallback to a passage in the designated document.
- Each method receives that passage or its reference. WarpBeam uses `investigate` with BGE and structural expansion off, one hop or two hops. LightRAG uses its internal `_get_vector_context` and NanoVectorDBStorage with threshold −1, up to 50 chunks and no reranking. It excludes the starting document and keeps the first five distinct documents. All methods share that output budget. Each implementation retains its own query preprocessing and scoring.
- Count a target once per task. Complete means every labeled target appears. Other relevant documents may be missing from the labels. Timings include query encoding, retrieval and document selection, with WarpBeam's scoped reference checks. Each task runs once per method, rotating the starting method. Median and P95 cover all 24 queries. These are local observations with variable machine load, not service guarantees.
- This tests neither LightRAG's LLM graph modes nor a complete agent. No build-speed, isolation, answer-quality or cost ranking follows from this run. For integration, see [how to resolve an external hit](../../examples/external_hits.py).

36 篇 RFC 按摘要核对，每篇取清洗后前约 1.6 万字符，共 2,281 段。已知起始文档和段落，每题最多返回 5 篇其他文档。计时包含查询编码、检索和选文，不含建库、寻找起点、MCP 传输或生成回答。两端使用同一本地 BGE 模型，各自保留查询预处理和排序。每题每种方法运行一次，轮换先后顺序。不能据此比较完整图谱问答、访问控制或端到端费用。

## Reproduce offline · 离线复现

Measured on an Intel Core i7-14700F under Ubuntu on WSL, Python 3.12.12. The runtime sources match `dd81298`. Compare the normalized source digest and dependency versions in [the result](rfc-retrieval.json). Use a separate environment for this optional experiment. The core package does not require these dependencies.

1. Prepare the files listed in [the manifest](../../scripts/rfc_tasks.json) from the [RFC Editor](https://www.rfc-editor.org/rfc/). Keep the original bytes and filenames. The runner checks the digests before indexing.
2. Prepare the [two pinned model files](../guides/projection.md) as `bge.onnx` and `tokenizer.json`. Install the versions recorded under `dependencies` in the result, including `lightrag-hku==1.5.9rc2`. The runner uses a private LightRAG API and checks that version.
3. From the repository root run `python -B scripts/rfc_retrieval.py RFC_DIR MODEL_DIR > local.json`. Compare the document IDs and hits on each task before interpreting timings.

## Storage and recovery · 存储与恢复

A separate [three-round storage run](rc2-storage.json) used Python 3.12.3 and SQLite 3.45.1 on the same host. All nine recovery probes passed. Run `python -B scripts/reproduce.py --full` for [the workload definition](../reference/systems.md). Each cell is the median of three per-run medians in milliseconds.

| Synthetic documents · 合成文档 | Search 128 visible · 限读 128 篇 | Search full domain · 全域 | Update · 更新 | Audit 64 · 复核 64 项 |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 1.68 | 4.00 | 2.86 | 2.24 |
| 10,000 | 1.74 | 37.22 | 3.20 | 2.35 |
| 100,000 | 1.97 | 412.70 | 3.27 | 2.72 |

十万篇合成文档下，限读 128 篇与全域查询的耗时差异很大。实际部署应按任务需要授权，并按真实可见范围测量。这里测的是存储和词法检索，不能和上表的跨文档调查耗时直接比较。
