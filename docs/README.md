# WarpBeam documentation · 文档导航

[English overview](../README.md) · [中文首页](../README.zh-CN.md) · [FAQ](faq.md) · [常见问题](faq.zh-CN.md)

## Start here

[First citation](quickstart.md) · [首次引用](quickstart.zh-CN.md) · [Agent capabilities](capabilities.md) · [Agent 能力矩阵](capabilities.zh-CN.md) · [0.3.0 RFC replay · 五轮实测](benchmarks/0.3.0.md)

| Goal · 目标 | Start with · 入口 | Verify · 验收 |
| --- | --- | --- |
| Try an offline example · 离线体验 | [Run the replay](../examples/evidence.py) | [Expected output](benchmarks/evidence.json) |
| Install and connect · 安装与接入 | [Setup](setup.md) · [中文部署](setup.zh-CN.md) · [Client configuration](guides/desktop.md) | `doctor` → `agent check` → `list_documents` |
| Delegate deployment · 交给 Agent | [Agent instructions](setup.md#agent-deployment) · [操作清单](setup.zh-CN.md#agent-部署) | `warpbeam agent guide` · MCP `tools/list` |
| Add a document · 首次入库 | [Intake and review](guides/library.md) · [资料管理](guides/library.zh-CN.md) | `search` → `resolve` |
| Remember a decision · 跨会话复核 | [Evidence notebooks](guides/agent-memory.md) · [Python example](../examples/agent_memory.py) | `search_memory` → `read_memory` |

A trusted owner configures access. An agent should inspect the actual tool list before choosing a workflow. For an offline command generator, open `docs/index.html` from the checkout.

由可信所有者配置授权。Agent 先查看当前会话的工具目录，再按任务选择用法。可在源码目录打开 `docs/index.html`，离线生成安装命令。

## Guides

Choose a task · 按任务查找

| Task · 任务 | Guide · 指南 |
| --- | --- |
| Connect a host · 接入宿主 | [Codex, Antigravity and DSH](guides/desktop.md) · [Permissions](reference/access.md) |
| Import and parse · 导入与解析 | [Library and Paper Schema](guides/library.md#paper-tools-and-permissions) · [解析服务与额度](guides/document-quality.md) |
| Keep files in place · 原位接入 | [Local files and portable records](guides/agent-records.md) · [派生来源链示例](../examples/derived_evidence.py) |
| Find evidence · 检索证据 | [BM25, vectors and fusion](guides/projection.md) · [批量检索与增量索引](guides/projection.zh-CN.md) |
| Explore and review · 探索与审阅 | [对话图谱](guides/canvas.zh-CN.md) · [Agent 辅助发现](guides/assisted-discovery.zh-CN.md) · [Quoted findings](guides/library.md#submit-once-and-review-independently) |
| Exchange knowledge · 交换知识 | [Notebook revisions](guides/agent-memory.md) · [Portable records](../examples/portable_asset.py) · [External indexes](../examples/external_hits.py) |
| Compare retrieval · 检索实测 | [RFC tasks, latency and limitations · RFC 任务、延迟和限制](benchmarks/retrieval.md) |
| Recheck work · 复核成果 | [Report dependencies](guides/reports.md) · [Edition changes](guides/editions.md) · [文献与标准换版](guides/editions.zh-CN.md) |
| Inspect history · 历史复核 | [Delivery pins and source recovery · 交付依据与来源回放](guides/history.md) · [Synthetic example](../examples/history.py) |

源码仓另含可选的下游数据管理包。见 `extras/management/README.md`，了解实例认领、报告版本登记和授权内复核。管理包 0.4.0 的 `warpbeam-advisor` 只读查询报告、解释风险、生成预演和核对操作回执。授权与部署边界见源码仓 `extras/management/ADVISOR.md`。管理包 0.5.0 新增 `warpbeam-analysis`，对两个已认领副本作限额比对和复核，见源码仓 `extras/management/ANALYSIS.md`。管理包 0.6.0 的 `warpbeam-lineage` 反查已登记的运行、版本和分区依赖，向本地索引和记忆消费者提供通知。见源码仓 `extras/management/LINEAGE.md`。管理包 0.7.0 的 `warpbeam-maintenance` 仅执行所有者逐次批准的恢复集镜像，见源码仓 `extras/management/MAINTENANCE.md`。基础安装独立可用。

## Reference

Management **0.8.0** requires core **0.3.0**. See [upgrade and rollback](guides/upgrade-0.3.md) and `extras/management/README.md` in the Git checkout. The versions above record when each feature appeared.

当前管理包 **0.8.0** 精确依赖核心 **0.3.0**。上文版本号记录功能首次引入时间。部署前请阅读[升级与回退](guides/upgrade-0.3.md)及源码仓的 `extras/management/RECOVERY.md`。

- **Integrate · 集成** — [Python SDK](reference/sdk.md) · [中文 SDK](reference/sdk.zh-CN.md) · [CLI, HTTP and MCP](reference/interfaces.md) · [Access](reference/access.md)
- **Contracts · 契约** — [Source events](reference/source.md) · [Evidence](reference/evidence.md) · [Storage](reference/storage.md) · [存储接口](reference/storage.zh-CN.md) · [Compatibility](reference/compatibility.md)
- **Engineering · 工程** — [Architecture](reference/architecture.md) · [SQLite measurements](reference/systems.md) · [性能与恢复](reference/systems.zh-CN.md) · [Storage JSON](benchmarks/rc2-storage.json) · [ACL isolation JSON](benchmarks/acl-isolation.json) · [Living-corpus JSON](benchmarks/living-corpus.json) · [MCP/WAL/recall JSON](benchmarks/mcp-wal-recall.json)
- **Operations · 运维** — [Security](../SECURITY.md) · [Limitations](reference/limitations.md) · [Support](../SUPPORT.md) · [Contributing](../CONTRIBUTING.md)

## Research

These documents describe design goals and experiments. Check the guides and live tool catalog for supported client operations.

这里区分研究问题、实验接口与产品使用方式。日常部署和工具权限以上面的指南及当前会话为准。

- **图谱与发现** · [研究目标](research/knowledge-graph.zh-CN.md) → [检索基线](research/graph-baseline.zh-CN.md) → [图遍历实验](research/graph-v1.zh-CN.md) → [跨文献前提](research/discovery-v1.zh-CN.md)
- **假设与异议** · [独立检验](research/hypotheses.zh-CN.md) · [概念与语义](research/meaning.zh-CN.md) · [跨段证据](research/segments.zh-CN.md) · [保留分歧](research/disputes.zh-CN.md)
- **导入质量** · [设计要求](research/import-quality.zh-CN.md) · [所有者实验](research/import-owner.zh-CN.md)
- **Design decisions · 架构决策** · [Source](decisions/001-source.md) · [Evidence](decisions/002-evidence.md) · [Evaluation](decisions/003-evaluation.md) · [Ranking](decisions/004-ranking.md) · [Interfaces](decisions/005-interfaces.md) · [Access](decisions/006-access.md) · [Release policy](decisions/007-release-policy.md) · [Discovery](decisions/008-discovery.md)

## Archive

Version-specific records · 旧版本记录，仅供追溯

[Development history](history/development.md) · [First-use replay](history/walkthrough.md) · [Benchmark](history/benchmark.md) · [Release plan](history/public-release.md) · [Release audit](history/release-audit.md) · [Changelog](../CHANGELOG.md)
