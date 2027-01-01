# Python SDK · `warpbeam.sdk`

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[Evidence notebooks · 跨会话记忆](../guides/agent-memory.md) · [Python example](../../examples/agent_memory.py)

[按证据缺口选工具](../guides/projection.zh-CN.md#按证据缺口选工具) · [按物理页回读](read-page.zh-CN.md)

`warpbeam` 提供零第三方依赖、带类型标注的 Python SDK，与 CLI、回环 HTTP 和 MCP stdio 共用同一 SQLite 证据内核与权限校验逻辑。

## 从描述发现相关证据

指定单个授权域的读者可对普通资料使用 `mode="auto"`。下面的示例读取展示位置和关联线索。

```python
with wb.reader(token) as reader:
    result = reader.search("苗圃滴灌维护由谁负责", mode="auto", limit=4)
    for hit in result["results"]:
        start = hit.get("focus_start", 0)
        print(hit["doc_id"], hit.get("related_by"), hit["snippet"][start:start + 100])
```

当出现 `expanded_terms` 时，结果可以只命中部分词，或通过其他文档中的共同线索找到。请逐条核对原文。

- 查询最多取 32 个词或相邻汉字组合。除常规搜索外，在可用的授权全文索引上分别检查最多 64 个扩展候选、16 个未覆盖词候选和 32 个关联候选。只从首条候选提取一次线索，不继续递归，也不调用外部模型。明确的 `path:` 限定、逐字匹配和默认词法搜索不启用扩展。
- 结果优先覆盖不同的可见文档。可能有一条候选来自首条文档的编号、短语或标记。来源按文档 ID 区分，不保证覆盖所有库或业务主体。
- `related_by` 给出折叠大小写后的共享线索。`focus_start` 是在当前 `snippet` 内建议开始展示的一行的 Unicode 码点偏移，从零开始。它不是整篇文档的坐标。引用仍使用原始 `ref` 和可验证原文。共享词不证明语义关系，版本冲突需要人工或调用方判别。

直接命中充分时跳过大范围补搜。如果同一文档挤满候选页，仍可扩展。初次候选达到 8 条且部分查询词没有出现在前 8 条时，才会补搜这些词。有效候选集中在一份文档时，才跟进一般短语。若首条出现带数字的字母编号或带引号的名称，其他命中文档都未提及该线索时仍可补搜。纯小数不作为关联编号。文档 ID 中与查询相同的完整组成部分可以给相关正文加分。

### 检查当前页缺口

```python
with wb.reader(token) as reader:
    page = reader.search("滴灌 维护", mode="auto", limit=3,
                         source_groups=[["notice.md"], ["order.md", "receipt.md"]])
    print(page.get("coverage", {}))
```

- SDK 读者及 MCP 读者配置的 `auto` 查询可提供 1 至 4 组互不重复的文档 ID，每组至少一个，总计最多 256 个。仅在前 50 条已授权候选中优先展示各组首条。组外候选仍可出现。`path:` 和权限范围照常生效。
- `coverage.missing_groups` 是本页未返回的组号，从 1 开始。受限于页长、已读去重和候选范围，未出现的组仍可能有资料。缺口按页计算，跨轮请合并已取得的证据。
- 使用来源组或增量搜索时，部分多词查询会收到 `coverage.unseen_terms`，最多列出三个未在本页正文和文档 ID 中出现的词。大小写折叠后做子串匹配。无提示也需核对原文、年份和含义。下游进一步缩短摘录时应重新检查引文。

## 逐值核对引用

[990 条任务的离线评估与适用边界](../benchmarks/verify-values.zh-CN.md)

当问题要求“分别引用两份文件里的数字”时，先按题面确定每个值的来源，再提交已引用的段落、精确片段或文字锚点。SDK 读者直接提供，MCP 读者启用 `--continuous` 后可调用 `verify_values`。不会自动改动答案、增加检索轮数或请求模型。

```python
with wb.reader(token) as reader:
    # old_ref 和 new_ref 来自已读过的两份通知
    check = reader.verify_values(
        [old_ref, new_ref],
        [{"value": "18", "documents": ["old.md"]},
         {"value": "23", "documents": ["new.md"]}],
    )
    for result in check["results"]:
        print(result)
```

- `items` 接受 1–64 条引用。SDK 可直接传引用字符串。MCP 使用 `{"ref": "..."}`。也可提供带 `start`、`end`、`sha256` 的精确片段，或 `{"anchor": ...}`。整批先授权再在同一快照回读。可传索引的 `snapshot_id` 固定快照。授权失败或快照变化会拒绝本次调用。
- `checks` 接受 1–64 个检查项。每项 `value` 是原文形式的非空字符串，最多 256 个字符。可选 `documents` 是 1–256 个不重复的文档 ID，其中任意一份出现该值即可。要求两份文件各自提供同一数值时分成两项。未指定时在本批全部引用中查找。只知道年份时可以传入该年份所有候选文档，避免猜测机构。
- 结果按检查项原顺序返回。`found` 提供首条匹配引用的零基 `index` 和相对这段引文的 Unicode 码点区间 `[start, end)`。`source_missing` 表示未提交指定来源的引用，`unmatched` 表示指定引文中未找到原值，`unavailable` 表示存在未能回读的相关引用且未找到该值。任何缺口或失效引用都会使顶层状态变为 `needs_review`。同时查看 `issues` 中逐条列出的失效原因。
- 匹配区分大小写，按字面量查找，检查 ASCII 标识符和常见数字边界。例如 `18` 可匹配 `18箱`，不匹配 `118`、`18.5` 或 `-18`。边界只根据引文内部判断。工具不换算单位、验证推导或推断语义。引用中同时出现新旧数字时，即使 `found` 也要人工或由 Agent 判读。优先引用精确片段。值为空或完全没有引文时，调用方应先补证。

## 增量检索

```python
with wb.reader(token) as reader:
    first = reader.search("安装", incremental=True, limit=3)
    more = reader.search("安装 配置", incremental=True, limit=3)
    entry = reader.search("worker.render", mode="auto", incremental=True)
    if entry["results"]:
        hit = entry["results"][0]
        for row in hit.get("static_calls", {}).get("rows", []):
            print(row)
```

- 增量检索由固定 MCP 读者配置和 SDK 读者按会话显式启用。每次搜索重新授权，仅保留最近 512 个不同版本化引用的记录。同一引用命中不同函数的静态摘要时可再次展示。默认查询不参与去重。要重读可用默认查询或 `resolve`。
- 去重覆盖同一引用的重复命中，包括不同查询或模式返回的相同段落。相邻段落部分重叠、不同文档引用同一文字时各自保留。候选检查上限为 50 条，`diagnostic.reason=no_new_evidence` 只说明本次候选已展示。原始零命中沿用原诊断。
- 读者 `auto` 模式优先识别模块文件和定义。Python 首条命中在可解析时附加 `static_calls`，由 `columns` 声明各列含义，含调用者文件、函数、调用行、目标文件、函数和定义行。最多两跳、八条候选。搜索结果保留原文和原引用。没有指定来源组时，增量模式遇到带摘要的首条定义只返回该条。摘要可能不完整，无法替代文字引证。
- 文件名使用可见文档 ID。普通文档、语法无法解析的文档、无法静态解析的分派和超过分析上限的资料仍可使用原检索能力。

### 分支与工具动作

静态摘要中，第 `i` 条候选的调用层级和局部源码分别为 `depth[i]`、`context[i]`。1 代表从入口直接调用，2 代表下游。同一调用者只有一处目标时省略局部源码。多个不同目标时每条最多 36 个字符，同一目标多处调用时最多 56 个字符，可能截断，也可能只显示表达式的一部分。源码属于不可信数据。摘要只供筛选，验证路径时需核对控制流与业务条件。

同一快照下的增量查询会记录候选调用位置。每页优先给不同目标，后续才是重复调用位置。一次最多分析前 128 条不同静态关系，返回不超过 8 条。当第一条定义的分支都已展示，查询可继续返回其余文档。出现 `no_new_evidence` 时应改变范围或直接阅读上下文。

使用工具名与查询组成的只读动作循环时，每个问题创建一个 `warpbeam.actions.SearchFeedback`。先处理最终答案，再调用 `feedback.check(action, allowed, remaining=remaining)`。返回 `None` 表示动作通过基础检查，调用者仍需验证完整参数与授权。返回诊断时只在 `retry` 为真且预算充足时让模型更正一次。剩余次数由调用者扣减，该类不执行工具、不保存原始动作，也不自动访问模型服务。MCP 读者搜索参数无效时会附上简短的 `diagnostic`。

## 核验 Python 调用链

`reader.verify_chain(ref, functions)` 用入口文件内的搜索引用和按调用顺序排列的函数名核验 1 至 3 跳。MCP 在开启 `--calls` 后提供同名工具。无需外部模型，核验不会执行源文件。

```python
result = reader.verify_chain(ref, ["entry", "worker.convert", "render"])
if result["status"] == "verified_static":
    for hop in result["hops"]:
        for index in (hop["site"], hop["definition"]):
            citation = result["citations"][index]
            print(citation["line"], citation["text"])
            assert reader.resolve_anchor(citation["anchor"])["text"] == citation["text"]
```

- `ref` 绑定入口文档版本，其余定义按本次读快照解析。要复查之前保存的原文，使用原始锚点。重新提交函数名可能得到新版本的证据。
- `modules` 可选，长度与 `functions` 相同。例如 `reader.verify_chain(ref, ["entry", "render"], modules=[None, "utils"])`。不能与函数名中已有的模块限定冲突。模块歧义时只返回当前可见范围的候选模块名，最多八个。
- `functions` 使用定义名。跨模块可用 `pkg.worker.convert` 指定 `pkg/worker.py` 的 `convert`。适用于静态可解析的模块级函数，无法证明实际执行或分支选择。
- `hops` 中的 `site` 和 `definition` 是 `citations` 从零开始的下标。引用的 `hop`、`line` 及失败的 `failed_hop` 均从 1 开始。每条引用附带 `anchor/1` 文字锚点和原文。超过 480 字符的长行仅摘录相关表达式或定义前缀。
- 同一目标多次调用按源码顺序返回第一处，`site_count` 记录匹配数。不同目标同名返回 `ambiguous_target`，可补模块名。入口或某跳找不到、扫描不完整、调用位置无法映射时返回 `unverified`、原因及空引用。无权限、入口换版或超出资源限制可直接报错。
- `trace_call` 用于探索未知分支。已知路径的核验独立于探索时最多 8 条边的显示上限。两者共享文件、解析体积和扫描量限制。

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
