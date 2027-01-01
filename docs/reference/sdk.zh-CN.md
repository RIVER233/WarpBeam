# Python SDK · `warpbeam.sdk`

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Evidence notebooks · 跨会话记忆](../guides/agent-memory.md) · [Python example](../../examples/agent_memory.py)

[按证据缺口选工具](../guides/projection.zh-CN.md#按证据缺口选工具) · [按物理页回读](read-page.zh-CN.md)

`warpbeam` 提供零第三方依赖、带类型标注的 Python SDK，与 CLI、回环 HTTP 和 MCP stdio 共用同一 SQLite 证据内核与权限校验逻辑。

## 连续阅读与文字引文

在 0.4.0 中，在 MCP 启动参数中显式加 `--continuous`，或在 Python 中使用读者句柄。静态工具清单用 `ScopedReader.tool_specs(include_ranges=True)`，实际可用工具以 `tools/list` 为准。0.3.2 及更早 wheel 没有这些方法。未保存正文映射的旧资料仍可按段读取，范围接口会报 `unmapped`。

```python
with wb.reader(token) as reader:
    ref = reader.search("强度")["results"][0]["ref"]
    page = reader.read_continuous(ref, start=0, limit=2000)
    pins = {k: page[k] for k in ("representation_id", "snapshot_id")}
    while True:
        print(page["text"], end="")
        if page["incomplete"] or page["gaps"]:
            # 按物理页检查分隔、缺页和排除范围。
            pass
        if page["next_start"] is None:
            break
        page = reader.read_continuous(ref, next_start=page["next_start"], **pins)

    hit = reader.locate_evidence(ref, scope="document", quote="抗压强度达到设计值", **pins)
    checked = reader.resolve_anchor(hit["anchor"])
```

- `read_continuous` 省略 start 从当前命中窗口首个真实位置开始。显式 0 从正文开头读。每次上限 8,000 个 Unicode 码点，实际返回量还受块数和 MCP 帧长限制。续读传 next_start 和两个原始 ID。快照变化从头重查。分页复用同一读者上下文，首次核验整篇正文，连接最多保留最近一篇。原位文件每次重验。
- 以 blocks、gaps、incomplete 判断本次覆盖。翻到末尾只说明已读到当前表示末尾。PDF 使用解析文本与物理页，分隔字符、缺页和结构块边界不能跨越引用。正文位置采用零基半开码点范围。旧 `read` 的 offset 仍然是段序。
- `locate_evidence` 默认在指定段内找原句，或传段内 start、end 和 UTF-8 sha256。按正文定位传 scope=document 和 representation_id。原句重复时须指定 start。每次最多引用 4,096 码点。location/1 的 anchor 独立于切片，citation 是可选的旧段内见证。原句跨窗口且没有完整覆盖的旧段时 citation 为空。
- `resolve_anchor` 重验授权、版次、正文表示、范围与逐字摘要。换版或撤回后拒绝旧引文。只处理文字，表头、单位、图片等资源仍需单独复核。图谱预览仍要求一段完整见证，按正文中真实出现的位置判断唯一性。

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

## 混合多跳检索（实验性 SDK）

```python
result = reader.retrieve("哪些实验支持该结论？", ref=ref, hops=2, restart=True)
for lead in result["leads"]:
    print(lead["origin"], lead["root"], lead["steps"])
```

至少给出问题或段落引用之一。仅有引用时用该段正文检索。默认 `expand=("content", "signal")`，内容扩展每跳取当前段落重新检索，默认 BM25，提供已同步段向量的 `provider` 时使用线性混合。信号扩展沿引用或匹配定义走，可在同一文档换段。显式增加 `"graph"` 需要图权限，只沿已接受的出边走，连续图边还要核对中间概念。无权限会报错。

`matches` 保留问题的独立排名。每条 `leads` 线索都须复核，核查每步的 `from_ref` 和 `to_ref`。给出问题和引用时，默认也允许从全库可见范围内排名最高的至多三个命中独立出发（`origin="query"`）。它们与原起点之间没有推定关系。信任起点时传 `restart=False`，仅从引用出发。只有问题时始终从命中起步。

问题明确但起点可疑时可选 `restart="adaptive"`。每一层用新到达的文档和原问题的匹配调整扩展顺序，同时为指定起点的结构线索预留位置。该选项额外返回 `centers`。每层在截至该层的首条候选中，选出原问题排名最好的非根文档。其 `ref` 是路径到达段，`match_ref` 是独立检索匹配段，`match_rank` 是文档名次。没有合适的文档时这三项为空。`frontier_ref` 是本层优先扩展的终点，可以不同。各层的 `origin` 和 `root` 可变，不得拼接成路径。只传一个输入、问题无命中或没有扩展时 `centers` 为空列表。策略不扩大授权、不调用 LLM。

`hops` 为 0–3，0 仅返回匹配。`width` 为 1–10，默认每轮选 5 个不同状态继续扩展。`limit` 为 1–20，默认匹配与线索各最多 5 条。`bounds` 报告邻居、搜索宽度与结果截断。期间数据库发生其他写入也可能触发 `ConflictError`，应重新查询。见[错误起点对照](../benchmarks/multihop.zh-CN.md)。

## 0.2.0a1–0.2.0a7 迁移

只读句柄调用 `review_edition` 返回 403。所有者使用 `wb.review_edition(token, project, as_of=..., reviewer=..., ticket=..., claim=..., decision=...)`，仍需有效读权限和最新票据。文本导入直接在事务中写入，不额外保存 objects 副本。

使用 `wb.enable_graph(grant["id"])` 开通 reader 图权限，然后用 `reader.evidence_paths(start="Authorization Grant")` 查看已审路径，或用 `reader.discover_candidates(ref=..., query=..., limit=10)` 获取同一授权快照内的零模型跨文档待核候选（不自动入图、不修改库；所有者可按需调用 `wb.sync_candidates(domain)` 增量预建索引）。工具定义需显式指定 `include_graph=True`。可选的廉价 LLM 抽图提案器见 `warpbeam.llm_extract.propose_from_reader(...)`（零外部依赖，逐字校验失败即拒收）。见[资料库指南](../guides/library.zh-CN.md)。
