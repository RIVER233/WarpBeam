# WarpBeam Graph 本地实验接口 graph/1

[Research · 研究实验](../README.md#research) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

0.2.0a1 新增[资料库与授权图读取](../guides/library.zh-CN.md)。以下为历史实验接口的说明。

从仓库根目录用 `PYTHONPATH=src` 运行。仅在副本中显式调用，首次写入才在同一个 SQLite 文件安装 graph_ 表。关闭入口即可继续使用原检索，彻底回退请还原停机备份。没有新的网络服务或 agent/1 工具。

## G03 · 本地所有者写入

- `graph.Link(left, right, kind, source, target, quotes, proposer, ...)` 是不可变候选。left 和 right 为域内概念标识。source 和 target 是两个必须可核对的 wb1 引用，单篇观察两端填同一引用。跨文献引用的目标由标注者指定，原文只证明列出了条目。禁止跨域。study 是人工分配的研究组标识，未知时为空。condition 和 stance 分别记录条件与立场。
- `quotes` 是来源段落内可替代的引文元组。每个 `Span(text, start=None)` 用 Unicode 码点、左闭右开范围定位。省略 start 时要求唯一命中。仅保存位置及 SHA-256，正文从源库重验后返回。无命中、歧义或空白会记录缺口。left_key 和 right_key 可分别指向两端定义及单位的完整原文。更改任何定位、版本或解释均新建候选。
- `graph.propose(home, link)` 返回内容寻址 ID，重放不覆盖审阅。`graph.review(home, id, reviewer, decision, expected=0)` 追加带序号的审阅，决定为 accepted 或 rejected，expected 必须等于上次序号。当前无引文的候选不可接受。accept 表示认可标注，否定观察仍为否定，提及不构成支持。审阅人和提出人均由可信本地所有者声明。
- `graph.inspect(home, id)` 和 `graph.reverse(home, ref)` 供所有者复查及按任一端点反查，包含历史版本的身份和审阅记录。版本失效时不返回引文、替换正文或旧条件。

## 书目定位

文本导入已在 heads 保留截断前的原始字节。引用候选可指定 bibliography=True，在 UTF-8 去 BOM、CRLF 转 LF 后，以独占一行的首个 References 或参考文献标题结束处为偏移零点，保留随后的换行。记录区域名、来源身份、范围和摘要，读取时重新核对原始对象。目标仍须在库中有可核验正文引用。书目不进入 FTS。PDF 书目暂不接受，后续可在逐页切分前另存页号、页内范围、提取器版本和摘要。

## G04 · 授权读取与复核

所有者先用 `access.grant` 创建单域读授权，再显式调用 `graph_view.enable(home, grant["id"])`。已有令牌不会自动开通。撤销沿用 `access.revoke`，它会一并撤销原授权，建议单独创建令牌。每次请求使用新的只读连接，在同一事务校验令牌、文档白名单、两端版本、原始对象摘要、段落及引文。仅将受限函数的结果交给读者。能直接访问库文件或执行本地 Python 的人属于可信所有者。

- `graph_view.lookup(home, token, ref=None)` 返回可见、当前、审阅通过的依据。指定 ref 可按任一端查找。relations 按主谓宾、立场、条件及两端定位键摘要去重，links 保留分篇依据。documents 统计来源文献，studies 统计不同的人工研究编号，存在未标注项时为 null。它们不代表独立性已经得到验证。
- `graph_view.register(home, note, keys)` 仅供所有者登记笔记 ID 和当前有效关系 ID，锁定登记事务当时的审阅版次。笔记 ID 不可改绑。每次复用先用 `graph_view.impact(home, ref)` 按任一原始引用反查依赖及仍有效的独立依据。改版、撤回、同字节高版本恢复、审阅改变均可触发 needs_review。状态在查询时计算，没有后台通知。复核通过后用新笔记 ID 登记。

## G05 · 两跳找桥

`graph_explore.explore(home, token, start, goal=None, budget=256, limit=10, timeout_ms=2000)` 按域内标识展开恰好两条有向边。可选 goal 限定终点。每条路径包含两端 wb1、逐跳引文、提出和审阅记录、桥接依据。默认按终点来源文献轮换，同一来源内按稳定 ID 顺序。统计只覆盖展示路径的第二跳。引文和标注只需读一次即可复查。

| 返回项 | 如何使用 |
|---|---|
| paths | 两跳都通过审阅，桥接键原文相同。双 mentions 允许忽略大小写，只说明共享术语。其他类型按逐字相同的标注键连接，需由审阅人核对定义和单位 |
| leads | 缺键、只给出节点名或尚未完成审阅。两键明确不同、无有效引文、审阅拒绝或版本失效时均不连通 |
| contrasts | 对齐的观察按条件并列，分别标明 observed 和 not_observed。不会推导预测能力、因果或直接矛盾。常见否定词会阻止直接接受正向观察，仍需人工审阅整句 |
| status | found 表示有路径，no_path 表示两跳范围内未找到有效路径，exhausted 表示时间或展开次数耗尽，可能只有部分结果 |
| truncated | paths 与 leads 各受 limit 限制。可见扩展次数含被剪枝的环路。超时在候选之间检查，单次 SQLite 操作无法强行中断 |

所有者应当将条件、研究编号及标识限制在两端授权范围内。当前实现信任这些本地标注，无法识别藏在自由文本中的第三方信息。不提供跨域、自由文本问答或大库吞吐保证。

## 复现

```sh
PYTHONPATH=src python3 -B tests/test_graph_explore.py
PYTHONPATH=src python3 -B tests/test_graph_comparison.py
./scripts/check.sh
```

第一条在临时库依次输出 discovery、recheck 和 remaining。A 的谱方法通过含单位的 K 定义连到 B 和 C。D 的单位不同，未连通。B 改版后，登记了 A 和 B 的 memo 进入复核，A 仍有效，C 这条替代路径保留。F01–F08 的行为断言见 [构图](../../tests/test_graph.py)、[授权与依赖](../../tests/test_graph_view.py)和[两跳测试](../../tests/test_graph_explore.py)。

第二条复用 [G01 的 11 篇节选与授权说明](graph-baseline.zh-CN.md)，逐题输出候选桥、排序和耗时。[冻结结果](../../tests/fixtures/graph/comparison.json)不含计时。按本开发集选定的 11 个词或短语，在节选中用整词匹配生成 25 个提及、50 个双向记录，由测试程序接受精确提及。无人工科学主张认证。建图只使用节选与词表。题目用于查询，答案键在排序后才用于评分。

每题最多展示三篇含起点。共享词组按桥的数量降序、文档 ID 升序排列。结合问题的方案在图可达集合内沿用 G01 问题词融合排序，未入榜的按共享词顺序补齐。两组都要求先找到起点。9 道正题共 10 个追加目标配对。

| 方法 | 命中 | 漏掉 | 无答案题 N01 |
|---|---:|---|---|
| 给定提示的两轮检索 | 6 | R04、R05 的 P06、R07、R08 | 空 |
| 问题词融合 | 9 | R05 的 P05 | P03 |
| 共享词图 | 7 | R05 的 P05、R07、R08 | 空 |
| 共享词图结合问题词融合 | 9 | R05 的 P05 | 空 |

后两组对每条可达路径复查两篇文献的精确词形和引用。R05 的 P05 确实通过 acoustic emission 可达，最终 P11 与 P06 占用了两个追加位置。R07 两篇的 calm ratio 单复数不同，当前只经宽泛的 acoustic emission 相连。N01 没有起点，空结果可由起点门槛解释。**相对问题词融合，结合图谱后正题净新增为零。** 这组结果支持逐跳回查的可行性。能否增加研究发现，仍须用未参与设计的文献和更有区分力的关系检验。
