# H05 · 从定义段核对结果段

研究者看到「S1 增益在 20–40 °C 升至 1.05 V/V」，还需要确认这份报告如何计算增益。如果同一版本中另有一句「S1 增益为输出与输入之比，单位 V/V」，现在可以把两处证据放到同一张复核卡。两处引文仍只算一条主张、一份研究。

## 体验

在源码根目录运行 `PYTHONPATH=src python3 -B -m warpbeam.cli lab --demo`。打开终端给出的本机私密地址。第一条前提使用 H04 同句证明，第二条观察使用 H05 两段原文。展开「语义复核」，核对高亮、两个引用和对象归属。演示中作出两个可比决定后，可以登记预测、导入独立测量、记录判断。测量也分为定义和结果两段。旧步骤见[工作台](hypotheses.zh-CN.md)。

## 本地接口

保持 [H04](meaning.zh-CN.md) 索引和复核。为规则显式指定两处重复的连续短语，要求同时包含研究对象和测量量。条件、单位及计算方向仍逐字核对。例如在已经启用导入管理的副本中，沿用 H04 示例的 `rule`，将版本 1 升到版本 2。

```python
from dataclasses import replace
from warpbeam import discovery as d, graph, segments
from warpbeam.hypotheses import Journal

revision = replace(rule, revision=2, bridge="S1 增益", measurement_bridge="S1 读数比")
d.publish(home, "lab", revision)
book = Journal(home, "lab", revision.name, "S1")
found = book.suggest("calibration", "observation")
if found["status"] == "proposed":
    draft = segments.link(found["proposal"], study="calibration-study", proposer="owner")
    key = graph.propose(home, draft)
    print(graph.inspect(home, key))
```

1. `book.suggest(doc_id, role)` 只读。角色可取 `premise`、`observation`、`measurement`。受限读者可用 `d.suggest(home, token, name, doc_id, role)`，需现有图权限和该修订的规则授权。不可见文档与缺失文档返回相同。候选查找与图提案目前通过 Python 调用。工作台负责显示已登记进图索引的主张和语义复核。
2. `segments/1` 输出包含规则摘要、桥接短语、状态和可选提案。使用当前文档的 FTS5 命中，不按其他文档的词频排序。最多检查 16 个命中段，超出为 `exhausted`。缺少任一部分为 `missing`。多个定义、多个结果或超过两句提及该短语时返回 `ambiguous`。字面条件不足、重复、证据重叠或命中已有否定拦截规则返回 `insufficient`。不会挑第一个或拼接不相邻的词。
3. `proposed` 允许检查原文并起草图标注。请如实提供研究家族。图审阅者核实后按现有流程调用 `graph.review(home, key, reviewer, "accepted")` 和 `d.index_claim(home, key, review=1, parents=())`，示例适用于首次审阅且确认是原始材料。第二个署名在工作台对前提、观察分别判断。例外、反向观察和图审阅仍走原有路径。检验沿用预定目标与独立性核验，检验人需要检查方案及结果。
4. `graph.Link(..., segmented=True)` 的 `source` 是主张，`target` 是定义。两个键在定义中，唯一结果引文在主张中。要求同域、同文档、同修订、同内容摘要。可来自同段两个不重叠的句子。定义和结果各有一组段内字符坐标，完整引用、位置和引文摘要进入标注身份。图反查及影响分析可从任一端点发起。跨文献连接发生在两条各自复核、研究家族独立的主张之间。
5. 两边都要求原文有共同短语及单位。定义须含计算方法，结果须含条件与措辞。旧规则仍按 H04 核验，未指定桥接短语的规则无法使用两段证明。仅在明示的规则修订启用。无需重导。停用时关闭工作台并使用试验前副本，禁止旧版写入端并用。

## 边界与性能

- 目前不能把没有单位、只有代词的结果自动归到前文，也不能把另一个文档的定义借给本篇。要求同一规则下定义文本严格一致。引文边界使用常见标点，缩写、表格和 PDF 切段可能造成漏检。局部检测不理解代词、比较组或复杂否定。若一个句子提及两组，请核对每个数值的归属。原料若是整理者自写笔记，仍需人工回查真实出处。
- `graph_positions` 仅为跨段标注登记两处 SQLite 行号。定位后仍核查授权、文档版本、字节摘要、段落身份和引文。行号不匹配则按完整引用查找。一次事务中同一版原文只计算一次摘要，内部回读不生成整个域的检索快照。原有公开检索与解析接口不变。
- 候选上限只限制返回后核对的段落数。高频短语、巨大文件、多人写入和大量同目标测量仍有开销。用 `PYTHONPATH=src python3 -B -m unittest discover -s tests -p 'test_segments.py'` 复现同段、跨段、错配、歧义、撤权、位置失效与来源损坏。
