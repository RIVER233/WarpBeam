![WarpBeam](docs/images/warpbeam.svg)

[English](README.md) · [安装与授权](docs/setup.zh-CN.md) · [常见问题](docs/faq.zh-CN.md) · [所有指南](docs/README.md) · [Apache-2.0](LICENSE) · [![自动测试](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml)

# 规范改了，报告里哪些判断需要重审？

实测延迟 **4 ms**，原规范上限 **5 ms**，报告写着「符合要求」。新版把上限改成 **3 ms**。下次打开报告，哪些句子还可以引用？

**WarpBeam 是给人和 AI Agent 用的本地 SQLite 证据库。** 它把判断关联到特定版次的原文。资料更新或撤回后，它沿着已登记的依赖列出待复核项，并按读者权限提供原文。

[试跑离线示例](#试跑离线示例) · [接入 MCP](docs/setup.zh-CN.md) · [Glama](https://glama.ai/mcp/servers/RIVER233/WarpBeam) · [Python SDK](docs/reference/sdk.zh-CN.md) · [跨会话记忆](docs/guides/agent-memory.md) · [反馈](https://github.com/RIVER233/WarpBeam/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-dark.zh-CN.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/review.zh-CN.svg">
  <img alt="规范换版影响限值判断，实测记录和异议仍可复核" src="docs/images/review.zh-CN.svg">
</picture>

**旧上限和合规判断需要重审。** 实测值仍然能回到原句，审阅者「只测了一次」的异议也保留了出处。引文状态只反映来源是否仍然有效，计算和适用条件仍需单独核对。

[完整换版示例](examples/agent_memory.py) · [跨宿主复核](examples/portable_asset.py) · [论文换版](examples/evidence.py)

## 试跑离线示例

**发布候选版 0.3.0rc2** · 本版尚未发布，配套可选管理包 0.8.0rc2。安装和回退见[升级指南](docs/guides/upgrade-0.3.md)。下方命令安装已发布的 0.2.0。

在新的 Python 3.11–3.13 虚拟环境中安装已发布的文本核心。它使用 SQLite FTS5，无第三方运行时依赖。下载后，演示使用临时库中的合成数据，无需模型、账号或个人文档。

```sh
python -m pip install "https://github.com/RIVER233/WarpBeam/releases/download/v0.2.0/warpbeam-0.2.0-py3-none-any.whl#sha256=880cf53c5622f1c91cf50b741f49b91dcd5a5bbb88d69de67b586976b3ea617e"
warpbeam --pretty demo --report
```

观察结果中的 `withdraw_south`。撤回南广场的数据后，`south` 和依赖两处观测的 `both` 进入复核清单。北广场的独立记录仍然有效。即使恢复相同原文，旧引文仍然失效，直到重新核对并引用新版。

### 整理科研资料

支持 Agent Skills 的客户端可从本地源码加载 [warpbeam-organize](skills/warpbeam-organize/SKILL.md)。试试「按项目盘点已绑定的收件箱，列出重复和缺失，保持原件不动」。技能本身不授予权限。[整理和复查示例](docs/guides/library.zh-CN.md#按项目整理)说明了整目录暂存和逐项批准的边界。

### 可选的对话绘图技能

先[连接 WarpBeam MCP](docs/setup.zh-CN.md)，确认读者已获图查询权限。支持 Agent Skills 的客户端可从项目目录安装[绘图技能](skills/warpbeam-canvas/SKILL.md)，也可在 [skills.sh](https://www.skills.sh/river233/warpbeam/warpbeam-canvas) 查看说明。

```sh
npx skills add RIVER233/WarpBeam --skill warpbeam-canvas
```

安装技能不会授权读取文档。可以请 Agent「从刚才的引文开始画关系图，用虚线区分待核线索，再给出第二条关系的两端原句」。[对话示例](docs/guides/canvas.zh-CN.md)

---

## 四项核心工程不变量

| 不变量 | 底层实现机制 |
| --- | --- |
| **不可变版次引文（`wb1:`）** | 每条引用锚定 `domain + doc_id + revision + sha256 + chunk_id`。原文修订、撤回甚至字节级原样恢复，都不会静默重绑旧结论。 |
| **每读者零泄露隔离** | 整域读者直查经计数核验的分域 FTS5 表（`fts_d_*`），零跨域 IDF 串扰；受限白名单读者在连接级 `temp.permitted` 与私有 `temp.scoped` 上检索（切换授权或吊销时立即清除内存副本）。 |
| **原子 WAL 提交与崩溃恢复** | 版本水位（`heads`）、持久墓碑、FTS5 表、`domain_meta` 与 `passage_ranges` 在单次 `BEGIN IMMEDIATE` 事务内提交（每次写连接均强制 `synchronous=FULL` + 默认 `WAL`），经崩溃注入与 `SQLITE_FULL` 回滚验证。 |
| **Fail-Closed 发现与审阅闸门** | 机器候选永不自动进入已批准图谱；`reader` 与 `reviewer` 权限分离；缺乏结构桥接依据时显式返回 `insufficient_evidence`。 |

---

## 上下游生态与架构定位

WarpBeam 既可零外部服务独立运行，也可作为**证据、权限与版本审计层**，无缝嵌在文档解析上游、已有检索/图谱索引与下游 AI 客户端之间：

```text
  上游数据源与解析器                            WARPBEAM 核心（SQLite）                 下游消费宿主与接口
  ──────────────────                            ───────────────────────                 ──────────────────
  • 纯文本 / Markdown（零依赖）            ┌──────────────────────────────┐         • MCP stdio（2025-11-25）
  • 可选 PDF 文字层（.[pdf]）         ───▶ │  heads · 墓碑 · WAL 事务     │ ───▶      Codex · Antigravity · Claude
  • MinerU · Docling Serve · Mistral OCR   │  分域 FTS5 · 每读者零泄露 ACL│           及任意标准 stdio 宿主
  • POSIX 原位文件登记与多模态摘要链       │  wb1: 引文 · 版次对比 · 图谱 │         • 零依赖 Python SDK 与 CLI
                                           └──────────────▲───────────────┘         • 本机回环 HTTP（127.0.0.1）
  平行检索与图谱索引（经 SourceMap 桥接）                 │                         • 密封便携知识记录
  • LightRAG · GraphRAG · Neo4j · 向量库 ─────────────────┘（受权核验，无隐式后台同步）
```

| 生态层 | 支持的集成与明确边界 |
| --- | --- |
| **MCP 宿主** | 内置 **Codex**（`agent setup codex`）、**Antigravity**、**Claude Code / Desktop** 及任意标准 stdio MCP 宿主接入。按最小权限分角色授权（`reader` / `reviewer` / `imports` / `library`），默认限时到期；常驻 stdio 会话查询 **P50 `0.20 ms`**。[客户端指南](docs/guides/desktop.md) · [对话内画图](docs/guides/canvas.zh-CN.md) |
| **Python 与自动化** | 强类型零依赖 [Python SDK](docs/reference/sdk.zh-CN.md)（`WarpBeam`、`ScopedReader`、`tool_specs()`）、所有者 CLI 与单机[回环 HTTP](docs/reference/interfaces.md)。 |
| **上游导入与解析** | 可选 `pypdf` 提取文字层，[按需安装 PaddleOCR-VL-1.8](docs/guides/document-quality.md#paddleocr-vl-18) 在本机导出 PDF 解析结果，可在 GUI [按需启停 vLLM](docs/guides/document-quality.md#可选的-vllm-加速)，也可离线导入结构化文件。**MinerU / Docling Serve / Mistral OCR** 支持本地额度上限。参见[实测与选型](docs/research/paddleocr-vl.md)。POSIX 系统支持[原位登记文件](examples/local_evidence.py)而不抢占 Git/本地目录所有权；支持按摘要[追溯表格、图片区域与视频片段](examples/derived_evidence.py)。 |
| **外部检索与图谱** | [SourceMap](examples/external_hits.py) 可将外部 chunk ID（示例对接 LightRAG `/query/data` 结构，同样适用于 GraphRAG、Neo4j 或向量库）映射回当前授权和版次下的 `wb1:` 原文引文。标识映射由宿主提供，不内置实时同步。 |

### 与相邻工具的分层边界

| 品类 | 核心优化目标 | WarpBeam 如何互补或区分 |
| --- | --- | --- |
| **向量数据库** *（Chroma、Qdrant、pgvector）* | 高召回语义相似度检索 | 补齐不可变版次锚点、每读者 FTS 零泄露隔离与结论影响面审计；需要时可叠加本地英文 BGE 向量融合检索。 |
| **LLM 知识图谱** *（LightRAG、GraphRAG）* | 全局语料摘要与 LLM 抽取实体图 | 入库 **0 LLM 调用 / $0**，保留逐字原文而非有损摘要，图关系必须经独立审阅批准，也可借 `SourceMap` 为 LightRAG 命中提供版次核验。 |
| **Agent 情景记忆** *（Mem0、Zep、MemPalace）* | 单用户跨会话偏好与对话记忆 | 面向可核验的技术文档与论文语料，提供严格多读者 ACL、条款级换版对比与显式异议保留，不做对话有损压缩。 |
| **文件版本管理** *（Git）* | 代码与文本树的行级变更历史 | 追踪跨文档 `supersedes` / `updates` / `partial` 版次关系，仅标记受影响的结论，避免文件一改整篇标红。 |

**何时不要用 WarpBeam（明确非目标）：**
- 多节点分布式高并发写入或云端多租户 SaaS（WarpBeam 定位单机单写者 SQLite 引擎）。
- 千万级向量 ANN 检索或无需引文的开放域全局摘要（上游用专业向量库或 LLM KG，需要可审计引文时通过 `SourceMap` 接入 WarpBeam）。
- 取证级字节擦除（`withdraw` 通过墓碑阻断检索与旧事件复活，但未 `VACUUM` 的 SQLite 页或备份可能仍保留旧字节，见 [SECURITY.md](SECURITY.md)）。

---

## 可复现评测（`v0.2.0`）

以下全部数据均由仓内零网络脚本实测生成并留存原始 JSON（[`docs/benchmarks/`](docs/README.md)）。

### 1. SQLite 规模扩展、WAL 并发与常驻 MCP 延迟

在 Ubuntu（WSL、i7-14700F、Python `3.13.11`、SQLite `3.51.0`、`WAL` + `synchronous=FULL`、分域 FTS5 + 基于 `PRAGMA data_version` 校验的连接池）上独立运行三轮（[`rc2-storage.json`](docs/benchmarks/rc2-storage.json)）：

| 合成文档规模 | 批量入库 | 全域检索 P50 *（热会话）* | 限读 128 篇 *（P50 / P99）* | 单篇更新 P50 | 批量复核 64 项引文 P50 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| **1,000 篇** | 14,302 docs/s | **0.11 ms** | **0.32 / 0.59 ms** | 4.68 ms | **1.98 ms** |
| **10,000 篇** | 15,037 docs/s | **0.09 ms** | **0.31 / 0.46 ms** | 3.67 ms | **1.92 ms** |
| **100,000 篇** *（116 MB）* | 13,392 docs/s | **0.10 ms** *（优化前 412.7 ms）* | **0.33 / 0.58 ms** *（优化前 1.97 / 4.71 ms）* | 3.76 ms | **2.05 ms** |

- **10 万文档冷热开销与空间权衡**（[`mcp-wal-recall.json`](docs/benchmarks/mcp-wal-recall.json)，单轮实测）：维护分域 FTS5 带来 **+23% 磁盘占用**（`94.2 → 116.2 MB`）及轻微单篇更新开销（`3.27 → 3.76 ms`）；新连接首次冷读仍需计算一次完整顺序 SHA-256 `snapshot_id`（实测 **`94.78 ms`**，以保持与冻结 `agent/1` 字节级一致），随后热会话查询保持 **`0.08–0.10 ms` P50**。
- **多进程 WAL vs DELETE 持续写并发** *（4 独立 OS 读进程竞态 12 × 80 篇批量写，`synchronous=FULL`，单轮实测）*：`WAL` 读吞吐达 **`34,747 reads/s`** vs `16,628 reads/s`（**2.09×**），读尾延迟 **P99 降低 24.7×**（`9.62 ms → 0.39 ms`），批量写更稳（`8.49 → 7.46 ms`），**0 锁冲突 / 0 错读**。
- **常驻 MCP stdio 延迟** *（1,000 篇文档，JSON-RPC `2025-11-25`，单轮实测）*：常驻会话 **P50 `0.20 ms` / P95 `0.35 ms`**，避免了按次冷启动 Python 进程的 `~261 ms` 开销。
- **崩溃恢复与竞态核验**：**9/9** 项崩溃注入与快照恢复探针全过（提交前后 `os._exit`、`SQLITE_FULL` 回滚、损坏 `passage_ranges` 降级）；**375** 次并发竞态读观测到 **0** 次混合快照 *（注：本轮因线程调度 375 次竞态读均落于提交前，另含 150 次提交后复核，详见 [systems.zh-CN.md](docs/reference/systems.zh-CN.md)）*。

### 2. 多租户 ACL 与 BM25 IDF 侧信道对抗探针

探针 1–3 在相同语料上对比 WarpBeam 与真实 SQLite 后置过滤基线；探针 4 核验 WarpBeam 自身全域与受限读者的图谱隔离（[`bench_acl_isolation.py`](scripts/bench_acl_isolation.py) · [`acl-isolation.json`](docs/benchmarks/acl-isolation.json)）：

| 对抗探针 | 基线 / 对照 | **WarpBeam** |
| --- | --- | --- |
| **跨域 IDF 洪泛** *（未授权域注入 200 篇）* | 全局 FTS5 后置过滤 BM25 漂移 **`2.920`** *（侧信道泄露）* | **`0.0` 漂移** · 快照完全一致 · `0` 泄露 |
| **同域白名单 IDF 洪泛** *（同域未授权 200 篇）* | 全局 FTS5 后置过滤 BM25 漂移 **`1.581`** *（侧信道泄露）* | **`0.0` 漂移** · 快照完全一致 · `0` 泄露 |
| **Top-K 预算饥饿** *（50 篇高词频未授权 + 5 篇授权）* | Top-20 / Top-50 后置过滤召回塌缩至 **`0/5`** | **`5/5`（100%）召回** · `0` 泄露 |
| **隐藏桥接图谱** *（`RFC 4271 → [6480 隐藏] → 8205`）* | 全域读者发现 `["rfc6480", "rfc8205"]` | 受限读者：**`0` 泄露** · `insufficient_evidence` |

### 3. 修订审计场景套件（32 题：真实 WarpBeam vs 规则基线模型）

WarpBeam 在 **API 规范、合规策略、RFC 与论文**（16 项实质变更/撤回/原样恢复 + 16 项对照）上运行真实 SQLite/`editions` 接口（跨文档 `supersedes`/`partial` 由审阅方显式登记版次关系），对照四类常见方案的确定性规则模型（[`bench_living_corpus.py`](scripts/bench_living_corpus.py) · [`living-corpus.json`](docs/benchmarks/living-corpus.json)）：

| 范式 *（规则模型 vs 实跑 WarpBeam）* | 实质变更漏报 *（共 16 项）* | 无效高优告警 *（共 16 项）* | 跨文档换版漏报 *（共 5 项）* | 撤回后原样恢复漏报 *（共 3 项）* |
| --- | ---: | ---: | ---: | ---: |
| 整仓快照哈希 *（Git HEAD 模型）* | 0 | **16** | 0 | 0 |
| 单文件版本追踪 *（文件级 Git 模型）* | **5** | **6** | **5** | 0 |
| 分块内容哈希 KV *（常规 RAG 模型）* | **8** | 0 | **5** | **3** |
| 相似度自动重绑 *（Jaccard ≥ 0.60 模型）* | **14** | 0 | **5** | **3** |
| **WarpBeam（`v0.2.0`，真实执行）** | **0** | **0** | **0** | **0** *（审计 P50 `5.16 ms`）* |

### 4. 跨文档发现与显式拒答（36 篇 IETF RFC）

在 36 篇按 SHA-256 固定的公开 RFC（2,281 段、同一本地 BGE-small 向量、`limit=5` 篇不同文档、**0 LLM 调用**）上从已知原文出发寻找关联文档（[`retrieval.md`](docs/benchmarks/retrieval.md)）：

| 检索方式 | 目标命中 *（18 道正例）* | 全中题数 | 无路径对照拒答 *（6 题）* | 单轮 P50\* |
| --- | ---: | ---: | ---: | ---: |
| LightRAG `1.5.9rc2` *（naive 向量）* | 24/37 | 9/18 | — *（仅返回候选列表）* | 29.8 ms |
| WarpBeam 线性检索 | 25/37 | 11/18 | — | 174.2 ms |
| WarpBeam 一跳 | 31/37 | 13/18 | **6/6** `insufficient_evidence` | 264.4 ms |
| **WarpBeam 两跳** | **33/37** | **14/18** | **6/6** `insufficient_evidence` | 230.1 ms\* |

> \*数据录自 `rfc-optimized.json`（每题单次 CPU 测量，`±35 ms` 调度波动导致两跳略低于一跳；[`scripts/rfc_retrieval.py`](scripts/rfc_retrieval.py) 现已支持 `--rounds 5` 多轮中位数并拆分 `encode_ms` 与 `engine_ms` 供复测）。LightRAG 仅测内存纯向量路径；WarpBeam 包含每读者授权核验与结构桥接校验。

<details>
<summary><b>中英双语召回与长段跨界消融（真实基线实跑，<code>mcp-wal-recall.json</code>）</b></summary>

- **1,000 字长段滑动重叠** *（128 字符词边界重叠）*：跨切分边界短语召回从旧切分器实跑 **`0/6`** 提升至 **`6/6`**，保持单段 `≤ 1,000` 字符且不改变短段既有 `chunk_id`。
- **零依赖中文 2-gram（`projection.search_documents`）**：中文多词技术查询在单字干扰项下实现 **`4/4`** Top-1 命中。
- **中文跨文档定义桥接**：修复 `_ZH_DEF_RE` 贪婪匹配与中文内容词提取后，实测发现 **`3` 对有效定义关系**，对比旧正则实跑 **`0`** 对。

</details>

---

## 从源码验证论文示例

文本核心仅需 **Python 3.11–3.13** 与 SQLite FTS5，无第三方运行时依赖：

```sh
git clone https://github.com/RIVER233/WarpBeam.git
cd WarpBeam
python -B examples/evidence.py --check
```

[查看预期结果 JSON](docs/benchmarks/evidence.json) · [让 Agent 部署](docs/setup.zh-CN.md#agent-部署) · [连接客户端](docs/guides/desktop.md) · [常见问题](docs/faq.zh-CN.md)

---

## 经得起模型更迭与时间演进

模型会换代，检索栈会演进，团队会交接。活证据让每一项 AI 辅助决策始终锚定原文、完整保留前提与分歧，跨会话、跨客户端、跨模型持续保持可信。

[架构与取舍](docs/reference/architecture.md) · [数据库实验与故障恢复](docs/reference/systems.zh-CN.md) · [安全边界](SECURITY.md) · [已知限制](docs/reference/limitations.md) · [参与开发](CONTRIBUTING.md)
