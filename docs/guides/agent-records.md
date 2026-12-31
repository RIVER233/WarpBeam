# Local bindings and portable evidence · 原位资料与便携证据

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Evidence notebooks · 跨会话记忆](agent-memory.md) · [Python example](../../examples/agent_memory.py)

[Batch retrieval](projection.md#batch-retrieval-over-mcp) · [批量检索](projection.zh-CN.md) · [Agent setup](../setup.md)

## Bind a selected file

On a supported local POSIX filesystem, use a private state directory outside the original folder. The owner chooses a dedicated domain and grants access to each document explicitly. Supply the returned token only to the intended host through WARPBEAM_TOKEN.

```sh
warpbeam --home "$STATE" local bind --domain site --doc rule --revision 1 --root "$NOTES" spec/limit.md
warpbeam --home "$STATE" access grant analyst --domain site --doc rule --in-place
warpbeam --home "$STATE" mcp --retrieval --discovery
```

Text is read into memory and verified each time. UTF-8 TXT and Markdown have a 4 MiB per-file and 8 MiB per-view text budget. Use an explicit media type on bind to fingerprint a large opaque original instead. A separate grant budget controls full-object checks, defaulting to 256 MiB per audit. Disconnected or replaced files cannot be recovered from the vector cache. Inspect gaps before using results.

Vault snapshots preserve the registered identity, digest and revision. They omit local binding paths, filesystem stamps and external bytes. After restore, check for unbound files, explicitly bind the same content and extraction again at the saved revision, and issue new grants. Use the next revision for changed material. A vault is sensitive even after paths are removed. Managed source payloads and cached vectors remain in it.

## Keep and revisit a decision

1. Use `search_passages` to find a passage. Use `locate_evidence` to verify the quote against approved text.
2. Save `{"anchor": result["anchor"]}` for text or a Paper Schema `asset_item` for resources. A linked image digest covers that image. Other images listed as candidates are leads only.
3. Use pack_asset to seal a record for private storage. This checks structure and permission. Use audit_asset before reuse. It reports stale inputs and propagates review through dependencies. Claims, dissent and selectors are supplied by the caller.
4. A new host must reauthorize sources independently. Keep access controls on the exported record itself. Revocation cannot recall a copy. To request review, explicitly attach a hosted record to a [quoted finding](library.md#attach-a-portable-record).

Run the [memory example](../../examples/agent_memory.py) with `PYTHONPATH=src python3 -B examples/agent_memory.py`. Other examples cover [in-place citations](../../examples/local_evidence.py), [external hits](../../examples/external_hits.py), [portable records](../../examples/portable_asset.py) and [derived artifacts](../../examples/derived_evidence.py).

## 权限与兼容性

- 0.4.0 中只要有一项正文锚点就封装为 `knowledge/3`，可与原位对象、资源和旧段引用分项混用。旧记录维持原摘要，`wb1` 依赖原切片。需迁移时先核验旧引文，用 `assets.revise` 生成草稿，确认新锚点后另存下一版。旧读者需升级才能读新版记录。

- 托管与原位资料分域。原位授权逐文档发放，只读，普通读者令牌不能访问。原件移动与备份仍由外部工具负责。恢复库不会沿旧路径打开本机文件。出现 unbound 时由所有者核对原件，在原版次重新绑定相同内容与分段，再签发新授权。
- 便携记录由宿主保护。先核对原句或具体表格，再保存判断与异议。新会话复核后才能判断哪些依据还可用。选区和派生步骤随记录传递，其语义、提取过程和主张仍需独立核实。
- 外部索引按授权隔离。SourceMap 以索引代次和可见快照绑定外部标识，只回读授权证据。LightRAG 示例使用合成响应。Microsoft GraphRAG、Neo4j 等需自备标识映射，没有内置实时同步。
- 需要审阅时，用 propose_finding 的 asset 附上同域托管证据记录。library_findings 展示待审项，library_review 逐条确认。原位对象留在私有记录中单独复核。关系获认可后，附带主张仍需独立验证。

## Review one claim in a portable record

For a knowledge/2 or knowledge/3 record, call `reader.audit_asset(asset)` or the discovery MCP tool `audit_asset` with the sealed record. The reader must be authorized for the whole record. A single audit checks its sources once and returns the zero-based input indexes per claim in `basis`, including indirect inputs via `depends_on` and `derived.inputs`. An objection only enters a claim's basis through an explicit dependency. Keep `opposes` for independent dissent.

~~~python
audit = reader.audit_asset(asset)
inputs = set(audit["basis"][claim_id])
still_current = sorted(inputs.intersection(audit["current"]))
issues = [row for row in audit["issues"] if row["index"] in inputs]
~~~

The top-level status covers the entire record. An unrelated change may leave this claim's inputs current. Intersect the same inputs with `unchecked_derivations` and `unchecked_selectors` for local follow-up. A current file pin alone cannot verify a crop, a Git branch tip or a scientific interpretation. Do not treat missing basis on older readers as an empty set.
