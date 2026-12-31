# Python SDK · `warpbeam.sdk`

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Evidence notebooks · 跨会话记忆](../guides/agent-memory.md) · [Python example](../../examples/agent_memory.py)

[按证据缺口选工具](../guides/projection.zh-CN.md#按证据缺口选工具) · [按物理页回读](read-page.zh-CN.md)

`warpbeam` 提供零第三方依赖、带类型标注的 Python SDK，与 CLI、回环 HTTP 和 MCP stdio 共用同一 SQLite 证据内核与权限校验逻辑。

## 权限边界

0.3.1 的 `reader.list_documents(offset=..., listing_id=...)` 可在同一查询下[分页盘点文档](../capabilities.zh-CN.md#分页盘点文档)。正式版 0.3.0 wheel 仅支持 `query` 和 `limit`。

- **`WarpBeam(home)`**：**所有者句柄**，用于导入修订、撤回、签发/撤销授权以及登记项目选版。不要把所有者句柄或数据库目录交给不可信 Agent。
- **`ScopedReader`**（`wb.reader(token)`）：**默认只读的受限句柄**，绑定单个 Bearer 授权。强制执行域与文档白名单隔离、不回显令牌、遇到过期/撤回/越权时抛出结构化异常且不泄漏新正文。

## 快速上手

运行 `python3 examples/sdk_quickstart.py` 可在临时库体验完整流程（RFC 7231 → RFC 9110 换版对比、优先复核、旧票据冲突、撤回失效与撤权拦截）。

## 异常层级

| 异常类 | 状态码 | 触发场景 |
| --- | ---: | --- |
| `StaleEvidenceError` | `409` | 引文已被改版、撤回或原样重发（fail-closed，不返回替换文本）。 |
| `UnauthorizedError` | `401` / `403` | 令牌无效/过期/撤销、角色不符或访问白名单外文档。 |
| `ConflictError` | `409` | `review_edition` 票据过时或 `select_edition` 序号冲突。 |
| `ValidationError` | `422` / `404` | 参数/标识符不满足闭合模式，或撤销不存在的授权。 |
| `WarpBeamError` | 其他 | 基类，提供 `.code`、`.status` 与 `.payload`。 |

## 接入 Agent 框架

`ScopedReader.tool_specs()` 返回 `describe`、`search`、`read`、`resolve`、`audit_evidence`、`audit_report`、`compare_edition` 的静态定义。传 `include_graph=True` 可加入图与论文工具。当前 MCP 会话能否调用某个工具，以 `tools/list` 为准。单独核对是否提供 `search_passages` 和 `resolve_evidence`。

工具定义 `investigate_evidence` 沿用 MCP 默认的 2 跳、5 条。Python 方法 `reader.investigate` 默认为 1 跳、3 条。映射调用时显式传入两个参数，例如 `reader.investigate(ref, hops=1, limit=3)`。逐项查看 `hops` 和 `path`。已有关系用 `reader.evidence_paths` 查询，两跳状态为 `no_path` 时仍需查看直接关系 `neighbors`。

## 0.2.0a1–0.2.0a7 迁移

只读句柄调用 `review_edition` 返回 403。所有者使用 `wb.review_edition(token, project, as_of=..., reviewer=..., ticket=..., claim=..., decision=...)`，仍需有效读权限和最新票据。文本导入直接在事务中写入，不额外保存 objects 副本。

使用 `wb.enable_graph(grant["id"])` 开通 reader 图权限，然后用 `reader.evidence_paths(start="Authorization Grant")` 查看已审路径，或用 `reader.discover_candidates(ref=..., query=..., limit=10)` 获取同一授权快照内的零模型跨文档待核候选（不自动入图、不修改库；所有者可按需调用 `wb.sync_candidates(domain)` 增量预建索引）。工具定义需显式指定 `include_graph=True`。可选的廉价 LLM 抽图提案器见 `warpbeam.llm_extract.propose_from_reader(...)`（零外部依赖，逐字校验失败即拒收）。见[资料库指南](../guides/library.zh-CN.md)。
