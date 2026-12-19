<div align="center">

# WarpBeam

**发现遗漏的联系，追踪依据的变化。**

*基于本地 SQLite 的零 LLM 构图证据引擎 —— 2 跳出处发现、条款级改版审计、显式拒答与按授权隔离读者。*

[![版本](https://img.shields.io/badge/release-v0.2.0rc1-00685d?style=flat-square)](CHANGELOG.md)
[![零核心依赖](https://img.shields.io/badge/core_deps-zero-15373a?style=flat-square)](pyproject.toml)
[![Python](https://img.shields.io/badge/python-3.11_%7C_3.12_%7C_3.13-00685d?style=flat-square)](pyproject.toml)
[![测试](https://img.shields.io/badge/tests-253_passed_(6--cell_matrix)-00685d?style=flat-square)](docs/release-audit.md)
[![协议](https://img.shields.io/badge/license-Apache--2.0-4a6668?style=flat-square)](LICENSE)

[**English**](README.md) · [**交互式安装与在线试玩**](https://river233.github.io/WarpBeam/#zh)（[本地 HTML](docs/index.html)） · [**Python SDK**](docs/sdk.zh-CN.md) · [**SQLite 实测**](docs/systems.md) · [**使用边界**](docs/limitations.md)

</div>

---

<div align="center">
  <img src="docs/assets/demo-workbench.gif" alt="WarpBeam 0.2.0rc1 精简模式工作台：2 跳出处卡槽、同名异义拦截、RFC 6750 改版与复核清零进度轨" width="900">
  <br>
  <sub><b>精简模式工作台（<code>warpbeam library --demo</code>）</b> —— 4 份真实公开 IETF RFC：2 跳出处卡槽与就地桥接原文核验、HTTP <code>token</code> 同名异义拦截、RFC 6750 改版模拟与待复核清零进度轨。零 LLM 即可运行。</sub>
</div>

---

**MCP 预览版**　请从 main 安装。运行 `warpbeam agent guide` 查看接入指引。建议先授予只读权限，密钥和库文件保存在仓库外。

## 已经有 LightRAG，为什么还要用 WarpBeam？

普通向量检索和 LLM 构图知识库会把精确原文有损压缩成摘要，面对无关问题无法拒答、容易把同名异义概念合并进全局节点、在隐藏敏感桥接文档时会通过全局图泄漏信息，而且资料改版或撤回后无法追踪哪些既有结论已经失效。

我们在真实公开 IETF RFC 上，使用**完全相同的本地 BGE-small 向量**、**关闭交叉编码器重排**，将 **WarpBeam `0.2.0rc1`（零 LLM 调用）** 与 **官方 LightRAG `v1.5.9rc2`（全量 LLM 构图，`naive`/`local`/`global`/`hybrid`/`mix` 五种官方模式，调用非思考 `deepseek-v4.1-flash-1214`）** 做了预注册正面实测（H29）：

| 对比维度 *（同 BGE-small 向量，同 `limit=5` 文档预算）* | **WarpBeam `0.2.0rc1`（0 LLM）** | LightRAG `v1.5.9rc2`（全量 LLM 构图） | 实测优势 |
| --- | ---: | ---: | --- |
| **建库耗时** *（16 篇真实 RFC · 85.7 KB）* | **0.67 秒** *（建图 32.9 ms）* | 152.1 秒 *（并发 4×8；单线程 385 秒）* | **快 226 倍** |
| **建库 LLM 调用 / Token** | **0 次 / 0 token（\$0）** | 131 次 / 512,572 token *（19 条解析告警）* | **\$0 · 100% 确定性** |
| **查询中位延迟 P50** | **67.2 ms** | 2,192–2,543 ms *（local/global/hybrid/mix）* | **快 36 倍** |
| **36 篇未见完整 RFC 召回** *（3.9 MB · 24 题）* | **33/37 (89.2%)** · 20/24 全中 | 24/37 (64.9%) · 9/24 全中 *（`naive`）* | **+24.3% 召回** *（CI `[+7.4%, +28.7%]`）* |
| **16 篇全量 10 题综合通过@5** *（含拒答+同名）* | **9 / 10 (90%)** *（正例 13/14）* | 5–6 / 10 (50–60%) *（正例 12–13/14）* | **领先 +30% 至 +40%** |
| **零路径无关干扰拒答** *（咖啡壶 / CSV）* | **100%** *（Track A 6/6 · Track B 2/2）* | **0%** *（0/6 · 0/2）* | 显式 `insufficient_evidence` |
| **HTTP `token` 同名异义误连 OAuth** | **0** | **3 / 3 全误连** *（五模式均误连）* | 定义对齐守门 |
| **改版 `RFC 6750` + 撤回 `RFC 7208`** | **< 50 ms · 0 残留 · 精确结论审计** | 19.9 秒 · 删后 `hybrid` 仍提 `7208` · **无结论审计** | 原生 `wb1:` 版本演化 |
| **隐藏桥接 `RFC 6480` 读者权限隔离** | **0 泄漏** *（每读者 `TEMP VIEW` ACL）* | **直接泄漏 37 项** *（2 段 + 13 实体 + 22 关系）* | 隐藏即等价物理删除 |

> **诚实边界说明**：若放开阅读预算，允许 LightRAG 每题吐出全库 10–12 篇文档及数十条合并实体关系，其 `local`/`global`/`hybrid`/`mix` 在 16 篇小库上的不限预算召回可达 `14/14`，也依然适合无引用松散语料的宏观摘要。WarpBeam 不自称“通用开放域 RAG 榜单第一”，而是专注打穿**可验证、会演化、零泄漏的本地证据知识库**赛道。

### 为什么不用 LLM 建库反而更强？

1. **确定性出处图优先于 LLM 有损抽图（`32.9 ms`，\$0）**：论文、标准规范、工程文档和企业制度本来就自带作者写下的显式引用、定义句和稀缺术语。确定性解析写入 SQLite 零幻觉、100% 可复现；跨词面语义相似由入库期增量向量缓存承担，查询期无需重型交叉编码器重排（MultiHop-RAG 论文分块无重排 `MAP@10 = 0.3454`，首次超过论文公开组 `0.3423`）。
2. **不可变 `wb1:` 引文绝不静默重绑**：每条引用精确锁定 `域 + 文档 + 版本 + 字节哈希 + 段落`。资料改版、撤回甚至原样恢复旧字节，受影响结论立即标出（退出码 `5`），独立结论保持有效。
3. **权限隔离下沉到 SQLite 连接级 `TEMP VIEW`**：未授权文档无法通过 BM25 IDF、向量分、快照指纹或两跳桥接路径发生任何侧漏。

---

## 30 秒快速开始

**开发版 · 对话内知识图谱**　具有图权限的 Agent 调用 `evidence_paths`，指定 `canvas: true`，从节点和有向关系生成一张静态图。通过对话展开概念、筛选关系、核对原文。[操作与授权边界](docs/canvas.zh-CN.md)

需要带 SQLite FTS5 的 **Python 3.11–3.13**。纯文本内核零任何第三方依赖（处理文字层 PDF 可选装 `.[pdf]`）。

```sh
python3 -m venv .venv && source .venv/bin/activate
python -m pip install git+https://github.com/RIVER233/WarpBeam-MCP.git@main

# 1. 启动精简模式工作台（内置 4 份真实公开 IETF RFC，零 LLM）
warpbeam library --demo

# 2. 或直接导入你自己的本地文件夹（TXT / PDF）
warpbeam --home ./study library --folder ./papers
```

需要 Windows PowerShell、离线 `.whl` 或 MCP stdio 配置？请直接使用 [**交互式安装与 MCP 配置器**](https://river233.github.io/WarpBeam/#zh)（[`docs/index.html`](docs/index.html)）。

<div align="center">
  <img src="docs/assets/demo-cli.gif" alt="WarpBeam CLI 与 MCP --graph 2 跳出处、撤回审计与 LightRAG 正面实测摘要" width="840">
</div>

### 零依赖 Python SDK 与受限 MCP `--graph`

```python
from tempfile import TemporaryDirectory
from warpbeam import WarpBeam

with TemporaryDirectory() as tmp, WarpBeam(tmp) as wb:
    wb.ingest_text("net", "rfc4271", 1, "RFC 4271 defines BGP-4 autonomous system routing.")
    wb.ingest_text("net", "rfc6480", 1, "RFC 6480 defines RPKI origin validation extending RFC 4271.")
    wb.ingest_text("net", "rfc8205", 1, "RFC 8205 specifies BGPsec path validation built on RFC 6480.")

    reader = wb.reader(wb.grant("assistant", "net")["token"])
    start_ref = reader.search("routing")["results"][0]["ref"]

    # 零 LLM 两跳出处扩展（返回 rfc6480 [1跳] + rfc8205 [2跳] 及逐跳原文路径）
    inv = reader.investigate(start_ref, hops=2, limit=5)
    print([(r["doc_id"], r["hops"], r["bridge"]) for r in inv["results"]])

    # 追踪结论并在源文档改版后精确核验
    wb.ingest_text("net", "rfc4271", 2, "RFC 4271 (rev 2) updates route selection criteria.")
    audit = reader.audit_report([start_ref], [{"id": "bgp_policy", "requires": [0]}])
    print("需要复核:", [c["id"] for c in audit["review"]])  # ['bgp_policy']
```

`ScopedReader.tool_specs(include_discovery=True, include_graph=True)` 与 `warpbeam mcp --graph` 按 MCP `2025-11-25` 协议暴露受限只读工具（含 `evidence_paths`、`discover_candidates` 与 **`investigate_evidence`**），绝不自动写入 `graph_links`。

---

## 按你的角色快速进入

| 读者角色 | 2 分钟能看到的硬价值 | 直达入口 |
| --- | --- | --- |
| **一般用户与研究者** | 精简模式本地工作台（`J/K`、`/`、`M`、`Esc` 焦点归还）、2 跳出处卡槽、复核清零进度轨与零安装 RFC/BERT 演示。 | [在线门户](https://river233.github.io/WarpBeam/#zh) · [RFC/BERT 演示](docs/showcase.html#zh) · [资料库指南](docs/library.zh-CN.md) |
| **AI 与知识库开发者** | 带类型标注的零依赖 SDK、受限只读 MCP `--graph`、可选本地 BGE 向量与校准反证（`assess`），以及完整 LightRAG / MultiHop-RAG / SciFact 消融。 | [Python SDK](docs/sdk.zh-CN.md) · [混合检索与向量缓存](docs/projection.zh-CN.md) · [独立基准](docs/benchmark.md) · [接口契约](docs/interfaces.md) |
| **数据库与系统工程师** | 单库 SQLite WAL/`BEGIN IMMEDIATE` 事务、查询计划、`TEMP VIEW` 权限隔离、故障注入恢复、`SourceBackend` 存储契约与 1 万/10 万篇实测。 | [数据库架构与压测](docs/systems.md) · [存储契约](docs/storage.zh-CN.md) · [系统架构](docs/architecture.md) |

---

## 数据库工程、并发一致性与故障恢复

WarpBeam 在单一本地 SQLite 库内通过 `BEGIN IMMEDIATE` 事务同步维护原件、单调版本水位、持久墓碑、`passage_ranges` 物理区间、FTS5 倒排索引与内容寻址段落向量缓存：

| 负载 *（合成短文档，128 篇读者授权）* | `rc12` | `rc13+` 实测 | 说明 |
| --- | ---: | ---: | --- |
| 1 万篇批量导入吞吐 *（每 250 篇提交）* | 804 篇/s | **19,392 篇/s** | 提升 24.1 倍；新文档跳过冗余全索引清理 |
| 1 万篇受限检索 P50 / P99 | 12.16 / 19.82 ms | **1.57 / 2.54 ms** | 受限键区间探针 |
| 1 万篇 64 条引文批量核验 P50 | 151.55 ms | **2.04 ms** | 提升 74.2 倍（`passage_ranges`） |
| 10 万篇库大小 / 受限检索 P50 / 64 条核验 | — | **94.2 MB / 1.85 ms / 2.28 ms** | 10 万篇全域检索仍为 **407 ms** *（线性扫描）* |

已验证不变量：同版本双写竞争（仅 1 个成功）、125 次并发读（0 混合版本）、清索引后/提交前/提交后回执前进程异常退出（均自动恢复或幂等重试）、`SQLITE_FULL` 空间上限回滚，以及 SQLite 回滚日志与 WAL 双模式 `SourceBackend` 契约全绿（`python3 scripts/systems.py --sizes 1000 10000`）。

<details>
<summary><b>更多基准：MultiHop-RAG（无重排）、SciFact 反证校准与历史 0.1.0 版次 69 组评测</b></summary>

- **MultiHop-RAG 论文分块（40,461 块，2,255 题，无重排）**：`Hits@10 = 89.58%`、`Hits@4 = 78.27%`、`MRR@10 = 65.53%`、**`MAP@10 = 0.3454`**（首次在无交叉编码器重排下超越论文公开 BGE-large 组 `0.3423`，融合 P95 `8.76 ms`）。
- **MultiHop-RAG 原段找齐（50 候选配对消融，字符 ≤ `a6`）**：默认无重排弹性选段达 **20.49%**（`462/2255`，字符降 `6.76%`，P95 `12.55 ms`），超过有重排固定版（`17.25%`）并省去 `112,750` 次交叉重排。
- **SciFact 反证校准（本地 `nli-deberta-v3-small`，非对称校准 + 同文档三视角上下文）**：`claims_train` 提案错率从 `45.74% → 17.79%`，未见 `claims_dev` 单次迁移错率 **`21.24%`**，NEI 正确拒答 **`90.1%`**。
- **历史 `0.1.0` 不重叠 69 组版次基准（13 份公开 RFC/预印本）**：WarpBeam 实质漏报 `0` / 过度重审 `0` / 跨文档取代漏报 `0` / 原样重发漏报 `0`（对照 Git 单文件 `9/16/9/0`、LightRAG `1.5.7` KV 层 `18/14/9/9`、相似度自动重绑 `20/0/4/9`）。详见 [docs/benchmark.md](docs/benchmark.md)。

</details>

---

## 审核边界与发布状态 · `v0.2.0rc1`

- **人机边界**：你负责导入更新、登记版次关系与结论依赖并做最终裁决。程序绝不自动重绑引文，候选绝不自动进入 `graph_links`，也不自动裁定科学真伪。详见 [docs/limitations.md](docs/limitations.md) 与 [SECURITY.md](SECURITY.md)。
- **`v0.2.0rc1` 离线验收**：Linux CPython `3.11.15 / 3.12.3 / 3.13.11` × `basic / pdf` 六组隔离矩阵全通过（**253/253，0 跳过**），6 份 wheel 源文件逐字节一致；Chromium E3 精简模式与焦点归还验收、MCP SDK `2.0.0` 及 `0.2.0a8 → 0.2.0rc1` 只读升级（SQLite SHA-256 不变）全通过。
- 本地回归命令：`./scripts/check.sh`。[变更记录](CHANGELOG.md) · [参与开发](CONTRIBUTING.md) · [支持范围](SUPPORT.md) · [第三方声明](THIRD_PARTY_NOTICES.md)

由 **river233** 维护并决定架构、合并与发布。DeepSeek、OpenAI Codex 和 Gemini 参与了部分开发。Copyright 2026 river233。[Apache-2.0](LICENSE)。
