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
