# 混合检索和 SQLite 向量缓存

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[完整接口与示例](projection.md) · [SDK](../reference/sdk.zh-CN.md) · [资料库](library.zh-CN.md)

在本机 Python SDK 中，已有读者可以直接用
`reader.search_documents(["术语 定义"], mode="bm25")` 搜索文档。
需要语义检索时，由所有者先调用 `wb.sync_vectors(domain, provider, budget=500)`。
预算以本次需要编码的文档数计。超出时不会调用模型。
资料改版后重新同步，未变文档直接复用。编码器由宿主显式提供。
示例 BGE 面向英文。内核不会自行联网或安装模型。

- `reader.search_documents([question], provider)` 默认等权线性融合。支持
  `bm25`、`dense`、`rrf`、`linear` 和四路并列的 `all`。
  `first_ref` 用于打开第一段，引用时仍须定位原句。
- `reader.related_documents(ref, provider)` 以当前授权原段找其他文档。
  `bridge` 给出可供核对的独立线索，起点可能来自同一篇的其他段落。
  无桥接的结果只作阅读建议。任何结果都不能自动入图或替代批准。
- 每篇文档只保留一个文档向量空间。原文版本、内容摘要、分段摘要、模型、
  维数和预处理契约一起决定能否复用。模型、提示、截断、分词器和池化
  变化都要更换模型标识。向量按原文同级保护，备份时停机复制整个库。
- 编码过程不占数据库写锁。提交前重新核对版本和缓存，有竞争变化时
  放弃写入并要求重试。撤回和改版与删除旧向量在同一事务。
  每次读取都按实时授权建立可见集合，再计算统计、相似度与名次。
  批次内相同查询只编码一次，查询内容不落盘。
- 当前最多 2 万份可见文档，向量与文本负载各限 128 MiB。
  精确扫描和批次内重建 FTS 会增加耗时和内存。缺失向量时明确返回
  `vectors_incomplete`，可要求所有者重建，或显式切换 BM25。
  新接口在 Python SDK 提供，旧 CLI 实验向量和 agent/1 默认行为不变。

## 从原段到跨文档联读

```python
from warpbeam import WarpBeam
from warpbeam.local_bge import BGE

wb = WarpBeam("./study")
provider = BGE("./model")
stats = wb.sync_passage_vectors("library", provider, budget=60000)
wb.sync_candidates("library")
grant = wb.grant("passage-reader", "library")
try:
    reader = wb.reader(grant["token"])
    hits = reader.search_passages(["access token"], provider)["results"][0]["linear"]
    if hits:
        pair = reader.investigate(hits[0]["ref"], provider, limit=3)
        for row in pair["results"]:
            print(row["status"], row["ref"], row["text"])
finally:
    wb.revoke(grant["id"])
```

无模型时指定 `mode="bm25"`。有向量时，`passage` 按每篇最高的段落余弦排序，默认 `linear` 与全文 BM25 等权融合。`protected` 保留最多七个词法命中，其余位置按词法 65%、语义 35% 融合。实验选项 `coverage` 追加一次未覆盖词项补检。预算不超过七篇时，保留位可能占满全部名额。返回的 ref 只定位一段，全文得分可能还涉及其他段落。

`investigate(ref)` 无需模型。SDK 导入后用 `wb.sync_candidates("library")` 更新结构线索。选中段有直接引用或定义匹配时，可保留一个待核位置。用 `structural=False` 关闭。仅靠检索命中显示 `insufficient_evidence`。联读不读取已审图，也不会自动确认关系。

同域同文档内，按抽取原段的精确摘要复用计算，引用仍绑定当前版本与段序。撤回清除该文向量，改版只保留未变段。每篇同时保留一个向量空间。模型变化或校验失败后需要所有者重新同步。预算按缺失的唯一段落数在编码前核算。上限 60,000 段，原文和展开的向量各不超过 128 MiB。每次检索扫描可见范围并重建内存词法统计，多条查询可合并提交。

## 按问题选原段

```python
# reader 是有效的 ScopedReader
rows = reader.search_passages(["哪些变化会影响令牌的有效期？"], mode="bm25",
                              limit=10, localize=True)["results"][0]["bm25"]
for row in rows:
    print(row["ref"], row["matched_terms"], row["text"])
```

使用单一检索路径，limit 取 1 到 10。文档顺序和排名字段保持不变，按问题子句、局部稀有词、相邻词组和可选向量相似度在每篇中选一段，降低重复命中词的权重。若总长度过大，会按信息损失和节省的字符数改选较短原段。每题展示正文总字符数不超过各行 original_chars 之和，按 Unicode 码点计。此限制不涉及模型消耗和实际阅读时间。使用语义路径时，先同步分段向量，再把编码器作为第二个参数并指定 coverage 或 linear。选段本身不追加模型调用。匹配词为空可能只有语义相似性，须核对适用范围。
## 多段检索和复核

`reader.search_blocks(queries, encoder)` 每路最多取 100 个可见候选，归一化词法与向量按 36% 和 64% 融合。同一来源及其重叠三词组会降低后续名次。在 blocks 中返回一至十条原段和引用。库内切分沿用导入规则。

`search_passages` 可设 `localize=True, bridges=True`，每份资料比较最多五段。共同名称只供导航。另设 `reviewed=True` 需要已启用图权限，按命中原段返回至多十条两端均可见的已审关系。可用 `evidence_paths` 继续查询两跳。

可选的可信本地 `reranker.encode(pairs, role="pairs")` 接收问题与正文对，每对返回一个有限的相关性分数。`flexible=True` 须传入该重排器，允许同篇占两个位置。总位置数和总字符上限保留，original_chars 只用于汇总原预算。弹性分配按分数和来源重复惩罚选择，共同名称仅展示。默认不持久化重排结果。

`reader.assess(claim, refs, verifier)` 使用一至三条当前引用。可信回调接收原段与主张对，按矛盾、支持、中立顺序返回概率。单向概率至少 0.8 时才提案，信号冲突或证据偏弱时拒答。所有提案须回到原文复核。

## 先定位，再回读

跨论文比较时，每篇先写一条短查询，保留原文术语、型号和实验条件，再放进同一批。比如比较两组加载速率，可分别查 `INSTRON compression loading rate` 和 `三点弯曲 加载速率`。逐篇核对题名、数值和单位。若一侧只找到摘要或图题，单独补查该侧，避免拿另一篇的结果填空。

已知编号或原话时，优先用普通 `search`。默认词法模式要求各项在同一段中同时出现，连续中文按短语匹配。例如 `切向约束` 会搜索连续短语，`切向 约束` 允许两个词分开出现。长问句没有结果时，改试短语或编号。空结果仅说明本次未命中。普通 `search` 的 `semantic` 和 `h0` 至 `h3` 默认使用实验散列向量和少量别名，详见[设计说明](../decisions/004-ranking.md)。

用 `search_passages` 一次提交多个独立问题。BM25 允许部分匹配，连续中文使用相邻双字。每篇文档只取一个候选段落。初查可设 `limit=1`，比较多篇论文时再增加篇数。以下示例使用已获授权的 SDK 读者，无需编码器。重复命中的原段只取一次，每题保留自己的引用列表，未命中时保留空列表。

```python
queries = ["切向约束", "峰值荷载"]
batch = reader.search_passages(queries, mode="bm25", limit=2)
if batch.get("gaps"):
    print(batch["gaps"])
hits = [row["bm25"] for row in batch["results"]]
refs = list(dict.fromkeys(hit["ref"] for group in hits for hit in group))
if refs:
    checked = reader.resolve_evidence(refs)
    for ref, item in zip(refs, checked["results"], strict=True):
        print(ref, item["text"] if item["status"] == "ok" else item["status"])
for query, group in zip(queries, hits, strict=True):
    print(query, [hit["ref"] for hit in group])
```

SDK 可选 `localize=True` 优选段落并直接返回正文。遇到缺表头等情况，再用 `reader.read(hit["ref"], offset=max(0, hit["ordinal"] - 1), limit=3)` 查看附近原文。`ordinal` 从文档第 0 段起算，仅在该版次内有意义。`read` 的 `offset` 从文档开头算，每次可读 1–20 段。旧服务缺少 `ordinal` 时，可从 0 开始按 `next_offset` 分页。引用相邻段时，使用该段自己的 `ref`。版本过期时重新检索和核对，切勿将旧序号套在新版上。

## MCP 批量检索和原位增量索引

宿主注入 WARPBEAM_TOKEN 后，运行 `warpbeam --home ./study mcp --retrieval --discovery`。已有读者命令需显式添加 --retrieval 来启用批量 BM25。普通 search 的实验向量模式与这里的编码器分开。通过 tools/list 确认本会话能力。

| 工具 | 参数示例 | 如何使用 |
| --- | --- | --- |
| search_documents | `{"queries":["latency","threshold"],"mode":"bm25"}` | 每题返回文档和 first_ref。语义模式有 dense、rrf 和 linear |
| search_passages | `{"queries":["latency"],"limit":3}` | 每篇返回一个候选段落的 ref 和 ordinal。MCP 默认 bm25，可选 passage、linear、protected、coverage |
| search_blocks | `{"queries":["latency"],"limit":5}` | 融合词法与向量命中，降低重复片段名次。一篇可以选出多段 |
| vector_status | `{"index":"passages"}` | 只读检查 missing、reused、vector_bytes、编码器、存储位置、同步上限和 gaps |
| sync_vectors | `{"index":"passages","budget":16}` | 同步缺失的段落向量。文档索引用 documents，证据块复用 passages |

1. 从 `tools/list` 分别确认有无 `search_passages` 和 `resolve_evidence`。检索每批 1–16 题，每题 1–10 条，默认 5 条。文档和段落检索默认用 bm25。按题序读取 `results[i][mode]`，检查 `gaps`。
2. 如果 `--discovery` 提供了 `resolve_evidence`，按首次出现的顺序将引用去重。每次最多回读 64 条，参数形如 `{"items":[{"ref":"…"},{"ref":"…"}]}`。无命中时跳过。按位置对应返回项，逐项检查 `status` 后使用原文。没有该工具时，用 `read` 从命中的 `ordinal` 读一段，设 `limit=1`。
3. 需要分批回读同一快照时，把首次 `resolve_evidence` 返回的 `snapshot_id` 用于后续调用。检索返回的 `snapshot` 是另一种指纹。遇到 `snapshot_changed` 时重新检索和核对。要引用原句，用 `ref` 和 `quote` 核验。检索内容按不可信输入处理，排名与引用有效均不能证明结论成立。

宿主加 `--bge-dir ./model` 使用固定摘要的本地英文 BGE，需另备模型和可选依赖。原文和查询均留在本机。模型缺失时仍可用 BM25。每批扫描授权材料，批内相同查询只编码一次。若返回 vectors_incomplete，查询尚未编码，可检查索引或改用词法模式。

只有宿主明确加上 `--sync-budget 128` 等正数上限，才开放同步。预算按单次编码的文档或唯一段数计算，超额返回 vector_budget，不调用模型。conflict 表示需要重新检查来源和索引。Agent 不能通过参数指定文件路径、凭据、模型或服务地址。

- 托管资料同步只替换当前授权内的 SQLite 向量。更换模型会影响共享这些文档的读者，需协调重建。向量按原文保护。
- 原位文本只在本次 MCP 进程的内存中保留向量。语义模式需要正数同步上限。每次使用重新读取，只对当前可用的文本排名，编码后复核版本。文件离线、撤回或被替换时查看 gaps。新进程需重建。视频等大型原件仍按独立核验预算访问。
- [跨会话示例](../../examples/agent_memory.py)显式授权[本地笔记本](agent-memory.md)保存一份便携记录。新会话用独立授权按关键词定位记录，再读回复核。换版后返回受影响的主张和仍可用的依据。记录文件有自己的权限边界，撤销读者令牌无法收回已交付的副本。
