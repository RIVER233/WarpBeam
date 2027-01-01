# WarpBeam documentation · 文档导航

[English overview](../README.md) · [中文首页](../README.zh-CN.md) · [FAQ](faq.md) · [常见问题](faq.zh-CN.md)

## Start here

- **Agent** · [Read and cite](agent-start.md) · [查证与引用](agent-start.zh-CN.md) · [Profiles](capabilities.md) · [权限矩阵](capabilities.zh-CN.md)
- **First run · 首次使用** · [Example](quickstart.md) · [示例](quickstart.zh-CN.md) · [Setup](setup.md) · [安装](setup.zh-CN.md) · [Offline commands](index.html)
- **Examples · 实例** · [Revision](../examples/agent_memory.py) · [Portable record](../examples/portable_asset.py) · [Editions](../examples/evidence.py) · [Expected output](benchmarks/evidence.json)
- **Measure · 实测** · [版次与变更影响基准](benchmarks/lifecycle.zh-CN.md) · [全文阅读预算与错误起点](benchmarks/reading.zh-CN.md) · [ACL 引文链测评](benchmarks/acl-paths.zh-CN.md) · [两跳留出测试](benchmarks/investigation.zh-CN.md) · [RFC 全文两跳诊断](benchmarks/rfc-paths.zh-CN.md) · [RFC 五轮复测](benchmarks/rfc-refresh.zh-CN.md) · [中文论文与 HNSW](benchmarks/csl.zh-CN.md) · [检索速度与知识库分工](benchmarks/retrieval-chain.zh-CN.md) · [0.3.0 RFC](benchmarks/0.3.0.md) · [Storage](reference/systems.md) · [存储](reference/systems.zh-CN.md)

## Guides

Choose a task · 按任务查找

| Task · 任务 | Guide · 指南 |
| --- | --- |
| Connect a host · 接入宿主 | [Codex, Antigravity and DSH](guides/desktop.md) · [Permissions](reference/access.md) |
| Import and parse · 导入与解析 | [Library and Paper Schema](guides/library.md#paper-tools-and-permissions) · [解析服务与额度](guides/document-quality.md) |
| Keep files in place · 原位接入 | [Local files and portable records](guides/agent-records.md) · [派生来源链示例](../examples/derived_evidence.py) |
| Find evidence · 检索证据 | [BM25, vectors and fusion](guides/projection.md) · [批量检索与增量索引](guides/projection.zh-CN.md) · [Continuous text & anchors · 连续正文与锚点](reference/sdk.md#continuous-text-and-exact-quotes) |
| Explore and review · 探索与审阅 | [对话图谱](guides/canvas.zh-CN.md) · [Agent 辅助发现](guides/assisted-discovery.zh-CN.md) · [Quoted findings](guides/library.md#submit-once-and-review-independently) |
| Exchange knowledge · 交换知识 | [Notebook revisions](guides/agent-memory.md) · [Portable records](../examples/portable_asset.py) · [External indexes](../examples/external_hits.py) |
| Compare retrieval · 检索实测 | [RFC tasks, latency and limitations · RFC 任务、延迟和限制](benchmarks/retrieval.md) |
| Recheck work · 复核成果 | [Report dependencies & anchors](guides/reports.md) · [Edition changes](guides/editions.md) · [文献与标准换版](guides/editions.zh-CN.md) |
| Inspect history · 历史复核 | [Delivery pins and source recovery · 交付依据与来源回放](guides/history.md) · [Synthetic example](../examples/history.py) |

## Reference

[Upgrade and rollback · 升级与回退](guides/upgrade-0.3.md) · 管理包 0.9.0 配套核心 0.4.0。See `extras/management/README.md` in the Git checkout for recovery, advisor, analysis, lineage and maintenance.

- **Integrate · 集成** — [Python SDK](reference/sdk.md) · [中文 SDK](reference/sdk.zh-CN.md) · [CLI, HTTP and MCP](reference/interfaces.md) · [Access](reference/access.md)
- **Contracts · 契约** — [Source events](reference/source.md) · [Evidence](reference/evidence.md) · [Storage](reference/storage.md) · [存储接口](reference/storage.zh-CN.md) · [Compatibility](reference/compatibility.md)
- **Engineering · 工程** — [Architecture](reference/architecture.md) · [SQLite measurements](reference/systems.md) · [性能与恢复](reference/systems.zh-CN.md) · [Storage JSON](benchmarks/rc2-storage.json) · [ACL isolation JSON](benchmarks/acl-isolation.json) · [Living-corpus JSON](benchmarks/living-corpus.json) · [MCP/WAL/recall JSON](benchmarks/mcp-wal-recall.json)
- **Operations · 运维** — [Security](../SECURITY.md) · [Limitations](reference/limitations.md) · [Support](../SUPPORT.md) · [Contributing](../CONTRIBUTING.md)

## Research

[Research and design decisions · 实验与设计决策](background.md#research) · [定位与评测预算](research/positioning.zh-CN.md) · [五种复核粒度与暂定协作架构](research/review-granularity.zh-CN.md) · [检索边界与多域知识访问方案](research/knowledge-access.zh-CN.md)

## Archive

[Historical measurements and release records · 历史实测与发布记录](background.md#archive) · [Changelog](../CHANGELOG.md)
