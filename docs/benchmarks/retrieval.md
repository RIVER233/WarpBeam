# Finding related RFCs from a passage · 从原文寻找相关规范

[最新 RFC 五轮复测](rfc-refresh.zh-CN.md) · [单篇增量刷新与中文论文实验](csl.zh-CN.md)

[English overview](../../README.md) · [中文概览](../../README.zh-CN.md) · [Per-task results](rfc-optimized.json) · [Runner](../../scripts/rfc_retrieval.py) · [Inputs and labels](../../scripts/rfc_tasks.json)

For the published 0.3.0 build see the [five-round replay · 0.3.0 五轮实测](0.3.0.md). The tables below preserve earlier runs. 下方表格保留旧版结果，计时口径与新实验不同。

## Where the second hop helped · 第二跳帮在哪里

Of 18 tasks with known targets, the extra hop completed one more task. It retrieved one additional target on each of `email_dmarc` and `rpki_bgpsec_2hop`. The first hop accounted for six of the eight additional hits over linear search. For a reader looking for a related document quickly, the vector baseline was faster. For questions that require tracing dependencies, requesting two hops directly avoids a second retrieval call.

| Method · 方法 | Target hits · 目标命中 | Complete tasks · 全中题 | P50 ms | P95 ms |
| --- | ---: | ---: | ---: | ---: |
| LightRAG 1.5.9rc2 naive | 24/37 | 9/18 | 29.80 | 84.50 |
| WarpBeam 0.2.0rc2 linear | 25/37 | 11/18 | 174.20 | 245.12 |
| WarpBeam 0.2.0rc2 one hop | 31/37 | 13/18 | 264.35 | 324.54 |
| WarpBeam 0.2.0rc2 two hops | 33/37 | 14/18 | 230.05 | 300.41 |

第二跳在邮件认证和路由安全两题中各补回一个目标，但只让一道题从部分命中变成全部命中。另有两题 `email_mtasts` 和 `webrtc_dtls_srtp`，四种方法都没找到任何标注目标。样本以技术规范为主，编号和交叉引用丰富。对论文、内部文档或开放问答应另测。

**Finding a document and proving a link are separate outcomes.** Two-hop retrieval returned all expected documents for `pkix_ct2_obsolete` and `ssh_conn_2hop` while reporting `insufficient_evidence`. A text match can identify a useful document even when the relationship needs more evidence. All six controls without a labeled path returned that status too. LightRAG's vector call returns ranked candidates. We did not score it for a relationship decision.

**命中和关系证明分开计分。** 上述两道正例虽找齐了文档，仍然缺少足够的结构证据。另有六道无标注路径的对照题，两跳均提示证据不足。对照题只参与延迟统计，不把候选列表当作错误回答。实际交付还要检查[原文、审阅决定和独立试验](../guides/reports.md)。

## Reusing visible signals · 单次调查内复用

Compared with the [earlier run at dd81298](rfc-retrieval.json), all 24 anchors, ordered document lists, hit counts and reported statuses matched across all four methods. Two-hop P50 went from 505.72 to 230.05 ms and P95 from 843.56 to 300.41 ms. These runs were separate. Variation in the unchanged baselines gives some indication of timing noise.

两跳调查过去会为每个中间文档重新扫描可见资料。现在仅在同一次授权读取中复用候选信号和佐证，逐条复核路径引用。纯 ASCII 文本先排除不可能匹配的词，其他情况仍按原正则处理。没有跨请求缓存。两次测量的机器负载可能不同，逐题核对结果比单次计时更可靠。

Each task was timed once per method, so the lower two-hop median does not establish that adding work speeds up a query.

## ACE tool calls · ACE 工具实测

A [separate ACE run](ace-mcp.json) used the same 24 starting references with the lexical MCP backend. Each call opened a new stdio session, requested at most three passages and rechecked prior references. We alternated which policy went first. The staged policy requested two hops from the original anchor only if the first response included a nonempty structural path. No target labels informed that choice. Timings include process startup and exclude anchor selection, model decisions and answer generation.

| Policy · 策略 | Calls · 调用 | Hits · 命中 | Complete · 全中 | P50 s | Total s |
| --- | ---: | ---: | ---: | ---: | ---: |
| One hop only · 仅一跳 | 24 | 26/37 | 8/18 | 0.74 | 18.38 |
| Two hops directly · 直接两跳 | 24 | 25/37 | 7/18 | 0.75 | 18.69 |
| Staged, last response · 分轮只看末轮 | 39 | 25/37 | 7/18 | 1.37 | 29.75 |
| Staged, union · 同一批分轮结果去重合并 | 39 | 28/37 | 9/18 | 1.37 | 29.75 |

The union can contain up to six passages. Its gain comes with a larger budget. All 24 last responses matched direct two-hop calls. A missing path in a capped response alone cannot guarantee that no bridge exists.

此处用真实 ACE 工具进程和固定规则测量，每次最多三段，不能与上面的 BGE 五文档结果横比。15 题追加调用，总耗时增加约 59%。末轮排序可能挤掉首轮命中，保留两轮已复核的候选才有额外收益。明确需要追溯依赖时可直接请求两跳。首轮已满足问题时就停止，缺乏路径时保留证据不足状态。候选命中不代表关系已证实。

## BGE protocol · BGE 复测条件

- The fixture pins 36 RFC text files by SHA-256. Cleaning removes page headers and short blocks and stops after reaching 16,000 characters per document at a paragraph boundary. Both systems index the same 2,281 passages with the [local BGE encoder](../guides/projection.md). The benchmark uses labeled starting documents. The fixture query locates a passage within the top 20 lexical matches, with a fallback to a passage in the designated document.
- Each method receives that passage or its reference. WarpBeam uses `investigate` with BGE and structural expansion off, one hop or two hops. LightRAG uses its internal `_get_vector_context` and NanoVectorDBStorage with threshold −1, up to 50 chunks and no reranking. It excludes the starting document and keeps the first five distinct documents. All methods share that output budget. Each implementation retains its own query preprocessing and scoring.
- Count a target once per task. Complete means every labeled target appears. Other relevant documents may be missing from the labels. Timings include query encoding, retrieval and document selection, with WarpBeam's scoped reference checks. Each task runs once per method, rotating the starting method. Median and P95 cover all 24 queries. These are local observations with variable machine load, not service guarantees.
- This tests neither LightRAG's LLM graph modes nor a complete agent. No build-speed, isolation, answer-quality or cost ranking follows from this run. For integration, see [how to resolve an external hit](../../examples/external_hits.py).

36 篇 RFC 按摘要核对，每篇取清洗后前约 1.6 万字符，共 2,281 段。已知起始文档和段落，每题最多返回 5 篇其他文档。计时包含查询编码、检索和选文，不含建库、寻找起点、MCP 传输或生成回答。两端使用同一本地 BGE 模型，各自保留查询预处理和排序。每题每种方法运行一次，轮换先后顺序。不能据此比较完整图谱问答、访问控制或端到端费用。

## Reproduce offline · 离线复现

Measured on an Intel Core i7-14700F under Ubuntu on WSL, Python 3.12.12. The runtime sources match `fbe1fb5`. Compare the normalized source digest and dependency versions in [the result](rfc-optimized.json). Use a separate environment for this optional experiment. The core package does not require these dependencies.

1. Prepare the files listed in [the manifest](../../scripts/rfc_tasks.json) from the [RFC Editor](https://www.rfc-editor.org/rfc/). Keep the original bytes and filenames. The runner checks the digests before indexing.
2. Prepare the [two pinned model files](../guides/projection.md) as `bge.onnx` and `tokenizer.json`. Install the versions recorded under `dependencies` in the result, including `lightrag-hku==1.5.9rc2`. The runner uses a private LightRAG API and checks that version.
3. For the historical single measurement use the matching revision. The current runner defaults to five timed rounds after warm-up. Run `python -B scripts/rfc_retrieval.py RFC_DIR MODEL_DIR --rounds 5 > local.json`. Compare the document IDs and hits on each task before interpreting timings.

## Storage and recovery · 存储与恢复

A separate [three-round storage run](rc2-storage.json) used Python 3.13.11 and SQLite 3.51.0 (`WAL`, `synchronous=FULL`, per-domain FTS5, pooled RO connections) on the same host. All nine recovery probes passed. Run `python -B scripts/reproduce.py --full` for [the workload definition](../reference/systems.md). Each cell is the median of three per-run medians in milliseconds.

| Synthetic documents · 合成文档 | Search 128 visible · 限读 128 篇 | Search full domain (warm) · 全域热查 | Update · 更新 | Audit 64 · 复核 64 项 |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 0.32 | 0.11 | 4.68 | 1.98 |
| 10,000 | 0.31 | 0.09 | 3.67 | 1.92 |
| 100,000 | 0.33 | 0.10 | 3.76 | 2.05 |

十万篇合成文档下，常驻连接首次冷读仍需计算一次完整顺序 SHA-256 快照（实测 `94.78 ms`，见 [mcp-wal-recall.json](mcp-wal-recall.json)），热会话下全域与限读 128 篇查询均保持在亚毫秒级。这里测的是存储和词法检索，不能和上表的跨文档调查耗时直接比较。
