# 当前 Agent 可以用哪些工具？

[English](capabilities.md) · [安装与授权](setup.zh-CN.md) · [首次引用](quickstart.zh-CN.md)

在目标客户端先查 `tools/list`，同时核对工具名和输入参数。即使工具可用，特定文档也可能不在授权范围。需要扩大范围时先请所有者确认。

## 检查固定配置

0.3.1 可只查一个任务。移除 `--workflow inventory` 查看全部任务，`--help` 列出可选值。配置检查仍用 `agent check PROFILE`，启动参数只在本机保存。

```sh
warpbeam --home LIB agent capabilities PROFILE --workflow inventory
```

把 LIB 和 PROFILE 分别换成库目录及 setup 或 connect 返回的配置编号。命令实际启动本地 stdio 服务，返回工具清单、授权范围类型、有效期和工作流。输出省略令牌、路径及文档编号。例如 `workflows.inventory.available` 为 false 时，查看 `missing` 和 `ask_owner`。检查不会新增授权。客户端启动参数不同时，以该客户端实际列出的工具为准。

## 按任务选择最小授权

| 任务 | 所有者配置 | 需要核对的工具 |
| --- | --- | --- |
| 检索并回读 | 普通令牌读者或固定读者 | `describe`、`search`、`resolve`、`read` |
| 盘点文档、复核报告 | 新建 `agent setup` 或 `agent connect` 读者 | 上述四项加 `list_documents`、`audit_report` |
| 按物理页阅读、追查关系 | 读者配置加 `--graph` | `read_page`、`get_resource`、`evidence_paths`、`investigate_evidence`、`audit_evidence` |
| 封装、复核便携记录 | 可信读者以 `mcp --discovery` 启动 | `pack_asset`、`audit_asset` |
| 连续正文与跨窗口锚点（0.4.0） | 可信读者以 `mcp --continuous` 启动 | `read_continuous`、`locate_evidence`、`resolve_anchor` |
| 批量检索 | `mcp --retrieval` | `search_documents`、`search_passages` |
| 共享笔记 | `agent connect` 加 `--memory NAME`，写入另加 `--memory-write` | `search_memory`、`read_memory`，写入另有 `save_memory`、`withdraw_memory` |
| 提交关系提案 | `setup --suggest` 或 `connect --graph --suggest` | `propose_finding` |
| 独立复核 | 另设 `setup --role reviewer` | `library_findings`、`library_review` |
| 导入已复核文件 | 另设 `setup --role imports` | `library_scan`、`library_sync`、`library_publish` |
| 整库备份与恢复 | 可信 `setup --role library`，覆盖所有资料域 | `library_backup`、`library_verify`、`library_restore` |

setup 覆盖整个资料域，包含后续新增文档。按篇授权用 `agent connect NAME --domain DOMAIN --doc ID`。[笔记本连接](guides/agent-memory.md)也会启用发现和批量检索。动态配对使用独立的运行时授权，请在实际会话检查工具，不要把配对 ID 当固定配置编号。

## 分页盘点文档

0.3.0 旧版 wheel 默认返回 20 篇，最多 50 篇，`count` 只统计本页。若输入参数没有 `offset` 和 `listing_id`，不能据此宣称已完成盘点。

0.3.1 每页默认 20 篇，最多 50 篇，按文档 ID 排序。保持 `query` 不变，将返回的 `next_offset` 作为下一次的 `offset`，同时传回 `listing_id`。查询按卡片元数据做子串匹配，范围包括编号、标题、提纲及资源标签。`total` 是授权内匹配总数，`truncated` 表示后面还有结果。直到 `next_offset` 为 null 才结束。已有授权的 Python 读者可执行以下代码。

```python
pages = []
page = reader.list_documents(limit=20)
while True:
    pages.extend(page["documents"])
    if page["next_offset"] is None:
        break
    page = reader.list_documents(limit=20, offset=page["next_offset"],
                                 listing_id=page["listing_id"])
assert len(pages) == page["total"]
```

`listing_id` 固定规范化查询、可见索引及匹配文档的版次。遇到 `snapshot_changed`（SDK 抛出 `StaleEvidenceError`）时丢弃已收集的页面，从头重查。省略标识时每次独立读取当前状态。每页会重新计算可见列表。该标识仅供列表续读，核对原文仍需用 `resolve`。
