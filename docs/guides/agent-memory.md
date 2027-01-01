# Evidence notebooks · 跨会话证据记忆

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Runnable Python example](../../examples/agent_memory.py) · [Portable knowledge](agent-records.md) · [Retrieval](projection.md#batch-retrieval-over-mcp)

## Give a client a notebook

Use an existing library with documents `spec` and `trial`. The owner can give two clients access to the same notebook. Use the returned stdio command and arguments for each. Keep the profiles private.

```sh
warpbeam --home LIB agent connect analyst --domain lab --doc spec --doc trial --memory study --memory-write
warpbeam --home LIB agent connect peer --domain lab --doc spec --doc trial --memory study
```

The first client can persist, revise and withdraw records. The second can search and read. Both returned launches enable batch BM25 and discovery. A graph, model, review queue and parser service are optional. Ordinary grants have no notebook access. For a host using `access grant`, add the same notebook flags and launch `mcp --discovery --retrieval` with the token supplied privately. In-place grants also require `--in-place` and an explicit document list.

A notebook is shared only when the owner grants the same name, domain, source mode and **exact document allowlist**. Order does not matter. Whole-domain, narrower and wider grants use separate notebooks, even for records whose citations overlap. Granting a notebook shares prior decisions with that scope, including records by other agents. Use separate names for private work. Grant expiry or revocation ends access. Restored libraries need fresh grants.

## Keep a quote across retrieval changes

Add `--continuous` to a new `agent connect` or `agent setup` profile, or to the MCP launch, to use `locate_evidence`. In Python, save `{"anchor": reader.locate_evidence(ref, quote=quote)["anchor"]}` as an item. The resulting `knowledge/3` record pins the source revision, approved text, range and quote digest. A quote within one block may cross several retrieval windows. [Reports](reports.md#durable-quotes-and-dependencies) accept the same items.

Changing the search engine or rebuilding windows leaves those pins intact. A changed extraction of the same bytes can return `representation_changed`. A new source revision or withdrawal makes the earlier pin stale, even when the same words reappear. Reopen and review the source before saving a new revision. Saved records are never rewritten in place.

## MCP and ScopedReader

| Tool | Example arguments | Result and cost |
| --- | --- | --- |
| `save_memory` | Pass the result of `pack_asset` as `asset` | Checks current evidence and saves the sealed record in SQLite. Returns `saved` and a `link`. An identical current head returns `duplicate` without another audit. `needs_review` writes nothing. |
| `search_memory` | `{"query":"latency"}` | Scans latest active records for a case-insensitive substring in IDs, text, conditions or units. Empty query lists records. Returns up to 20 links ordered by ID. Pass the returned `after` until null. |
| `read_memory` | `{"id":"latency","revision":1}` | Omit revision to open the latest. Returns `latest`, `link` and a fresh `audit`. Current evidence returns the sealed `asset`. Otherwise inspect `audit.review`, `audit.issues` and indexed `current_items`. |
| `withdraw_memory` | Pass the three fields of the latest `link` directly | Hides all revisions and reserves the ID. Retrying that link is safe. History remains in the database and backups. |

**Recovery.** A native Vault restore represents the capture time. A new grant on an older snapshot can reveal a record withdrawn later. For current withdrawal checks, keep an independent owner checkpoint and use the optional management package's scoped recovery drill before considering any new notebook access. A successful document probe alone leaves notebooks pending.

The link contains `id`, `revision` and `sha256`. For an update, pass the link as `parent` to `pack_asset` with the complete revised items and claims. In Python, `assets.revise(record)` prepares this draft. Saving checks the predecessor atomically. On `conflict`, inspect the latest revision before attempting a new one. An old source reference never follows a replacement. Reopen changed sources and supply newly verified citations. Keep the original item indexes when interpreting audit results.

A keyword match only identifies a saved decision. It can still match an outdated record. A user with notebook access can infer saved terms from searches. Limit that permission separately from source access. Read and save may check local files and stream objects up to the grant's per-audit budget. No embeddings or network calls are needed. The 48 KiB record limit also applies here. The notebook stores supplied words, pins and dependency information, so protect its database and backups like the originals. This is logical withdrawal, with no secure deletion guarantee.

## 跨会话使用

上面的两条命令为同一范围创建可写端和只读端。用各自返回的 stdio 配置连接。普通读者默认没有笔记本权限。资料域、接入方式、笔记本名和文档白名单必须完全一致才能共享。白名单顺序无关，全域授权另算。授权同名同范围笔记本会共享以往记录，个人工作应分别命名。

1. 在 0.4.0 中，可在 MCP 启动参数加 `--continuous`，从 `search_passages` 找到段落，用 `locate_evidence` 核对原句。将返回的 `anchor` 包成 `{"anchor": ...}` 放入 `items`。再把引文、主张、条件、单位、异议、依赖交给 `pack_asset`，将结果作为 `asset` 调用 `save_memory`。保存不代表审阅通过。
2. 新会话用 `search_memory` 按关键词查找。空串列出最新记录，每页最多 20 条。查找只扫描笔记，过期内容也可能匹配。持有笔记权限者可以通过查询推知已保存的词语。
3. 用 `read_memory` 复核来源，按需指定历史版次。依据有变化时不返回整份主张正文，可按原始下标查看 `current_items` 和受影响的判断。原位大对象受单次核验预算约束。
4. 修订时将最新 `link` 作为 `parent` 重新封装完整记录，出现 `conflict` 先读最新版本。重复保存当前版本返回 `duplicate`，仍需读回复核。用最新链接的三个字段调用 `withdraw_memory` 可撤回所有版本，原编号不再复用。

笔记本只保存明确提交的内容。应用自行选择何时记录、复核和修订。文字可能包含私有信息，库与备份须同级保护。撤回不会擦除历史、备份和已交付的副本。跨宿主交换时可导出便携记录，由接收方按自己的授权重新核对。
