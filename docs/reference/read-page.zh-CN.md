# 按已知 PDF 页码回读

[English](read-page.md) · [Python SDK](sdk.zh-CN.md)

已知资料库文档 ID 和物理页码时，用 `ScopedReader.read_page` 直接读该页。MCP 客户端先查 `tools/list`。托管资料库启用 `--graph` 后，`read_page` 与 `list_documents`、`get_resource` 一起提供。原位文件授权使用另一组工具。核心 `read` 契约不变。

| 字段 | 含义 |
| --- | --- |
| `page` | PDF 物理页码，从 1 起，计入封面和空白页。印刷页码如“iv”或“1”需要对照原件确认。 |
| `ordinal` | 段落在整篇文档中的序号，从 0 起。一页可以有多段，也可能没有可引用段落。 |
| `offset` | 要返回的最小文档段序号，默认 0。`read_page` 只取指定页，`read` 可以跨页。 |
| `limit` | 每次返回的段数上限，取值 1 至 20，`read_page` 默认 20。 |

例如，给 MCP 的 `read_page` 传入 `{"doc_id":"paper","page":3}`。下面的 SDK 示例使用已授权的读者句柄，通过 `next_offset` 和段落引用续读同一页。

```python
batch = reader.read_page("paper", 3)
while True:
    for hit in batch["passages"]:
        print(hit["ordinal"], hit["ref"], hit["snippet"])
    if batch["next_offset"] is None:
        break
    batch = reader.read_page("paper", 3, ref=batch["passages"][0]["ref"],
                             offset=batch["next_offset"])
```

引用时使用各段自己的 `ref`。表头和已有坐标可用 `get_resource(ref=...)` 回读。读者可将返回的 `snapshot_id` 传给 `resolve_evidence`，在同一可见证据快照上核验引文。跨批合并前，检查各批快照是否一致。

- 省略 `ref` 时，每次读取当前版本。传入同一文档任一有效段落的 `ref` 可锁定版本。换版或撤回后返回 `stale`，重新解析后失效的段落返回 `unresolved`，两者均不返回替换文本。
- `passages` 为空只表示没有匹配的索引段落。可能是页码超出范围、扫描页待 OCR、章节未收录、原件尚未索引、纯文本没有页码，或已读到该页末尾。不能据此断定原件缺少证据。工具不会借用邻页、自动 OCR 或返回整页图像。
- 省略引用时，文档不存在或已撤回返回 `missing`。文档超出白名单、引用属于其他文档或其他域时返回 `denied`。授权过期或撤销后返回 `unauthorized`。

## 关键条件没读全时

| 看到的情况 | 按需补读 |
| --- | --- |
| 在前几条搜索结果中找不到目标文档 | 先检查查询词和返回上限。如果客户端先取全库前几条再筛文档，可能漏掉匹配段。已知物理页时直接用 `read_page`。 |
| 客户端只显示一段摘录 | 用 `reader.resolve_evidence([ref], snapshot_id=batch["snapshot_id"])` 回读。检查该项的 `status`，为 `ok` 时取 `text`。 |
| 已读完整段，但开头是半句话，或缺少定义、分母、适用条件 | 从 `read_page` 找到该 `ref` 的 `ordinal`，用 `reader.read(ref, offset=max(0, ordinal - 1), limit=3)` 检查上下文。`ref` 锁定版本，省略 `offset` 会从文档开头读。 |
| 题名或图注在页末中断 | `next_offset` 为空只表示该页索引段已读完。用 `reader.read_page(doc_id, page + 1, ref=ref)` 看续页。首段可能只有页码，核对文字是否接得上。 |
| 页面只有重复的版权行、乱码或缺少图例 | 即使解析状态为 `text`，也可能没有提取到正文。有原件权限时核对原页，否则说明缺口。 |

引用核验成功只说明可以回读对应原文。Agent 仍需检查上下文能否支持结论。

所有者可在[原件逐页诊断](../guides/document-quality.md#看懂原件的逐页诊断)中查看触发解析上限的页、后续未提取的页及全文重复短文本提示。仅凭读者端 `read_page` 的空结果无法区分原因。
