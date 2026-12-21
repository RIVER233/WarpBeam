# discovery/1 · 检查跨文献问题还缺什么

[Research · 研究实验](../README.md#research) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

旧版候选回放。新发现请使用 [H04 语义复核](meaning.zh-CN.md) 和 `require_meaning=True`。本页的 `matched` 仅表示索引字段匹配。

H01 本地 Python 实验。输入是一条经所有者批准的规则和逐条审阅的原文标注。它在同一授权域内寻找一条方法前提、一条独立观察，再单列例外及未观察到预期现象的报告。输出只描述当前可见材料。即使所有前提齐备，用户仍需判断机理和检验价值。[H02 研究记录接口](hypotheses.zh-CN.md)可登记预测、追加检验并实时回放。

## 从一个缺口开始

在源码目录运行以下命令。演示使用临时库和虚构的 S1 传感器记录。输出包含引文、字符范围、定义、单位、研究家族、审阅版本、规则摘要和依赖标识。

```sh
PYTHONPATH=src python3 -B tests/test_discovery.py
PYTHONPATH=src python3 -B -m unittest discover -s tests -p 'test_discovery.py'
```

| 情形 | 状态 | 下一步 |
|---|---|---|
| A 的方法在 20–40 °C 假定增益恒定 | `missing` | 查看 `available.premise`，寻找相同型号、定义、单位和温区的观察 |
| B 报告同一温区增益漂移 | `matched` | 回读两份原文，保留 `pair.pin`。此时尚未检验读数是否偏移 |
| 加入 C 后撤回 B，按旧标识查询 | `needs_review` | 原组合停止返回。循旧标识不会自动选用 C |
| 重新查询，C 为独立标定记录 | `matched` | 复核 A 和 C，获得新标识。旧组合保持失效 |
| 同条件下还存在未观察到漂移的记录 | `contested` | 单列 `counters`，核对精度、试验设计与样本差异 |
| 存在规则列明的自动补偿例外 | `blocked` | 读 `exceptions`，暂停使用这条规则 |
| 任一类候选超过预算 | `exhausted` | 查 `truncated`，缩小问题或提高预算。结果不声称已配齐或确认缺失 |

## 本地调用顺序

1. 先通过现有发布流程导入材料。用 [graph/1](graph-v1.zh-CN.md) 的 `propose` 和 `review` 审阅同段自引用标注。实验约定 `mentions` 表示方法前提，`association` 表示观察，保留 `observed` 与 `not_observed`。只有下一步明确登记过的关系参与此用途。书目、跨段、待审、无研究家族的关系不参与。
2. 所有者按确切审阅版本调用 `discovery.index_claim(home, link_id, review=1, parents=())`。空元组声明原始依据。声明了推导祖先的输入全部拒绝，禁止把本系统的推导作为自身依据。引擎无法识别故意漏报的祖先。标注的 `left` 为变量、`right` 为谓词值，`left_key` 为原文完整定义，`right_key` 是该定义内的单位范围。条件文本必须逐字出现在证据中。复审后需重新登记。
3. 所有者发布版本化规则。定义、单位、条件和变量标识必须完全相同。暂不换算单位、推断温区交集或合并近义词。说明和例外为数据，规则不执行外部代码。

```python
from warpbeam import discovery as d, graph_view

key = d.Alignment("gain", "S1 gain = output/input (V/V)", "V/V", "20-40 C")
rule = d.Rule("gain-test", 1, "analyst", key, "constant", "drift",
              "Check the constant gain premise under fixed input.", ("compensation",))
digest = d.publish(home, "lab", rule)
graph_view.enable(home, grant["id"])
d.enable(home, grant["id"], rule.name, digest)
result = d.check(home, grant["token"], rule.name, per_slot=4)
```

4. `home` 为已有的实验库，`grant` 由 `access.grant` 创建。两次启用都需要所有者操作。规则的全部文本将对指定读者可见，发布前检查其可分享性。授权只覆盖此规则版本。规则递增修订后须重新启用，凭旧授权无法读取新规则。旧版 `agent/1`、CLI 和默认检索均未改变。
5. 复核时传入 `d.check(home, token, name, pinned=pin)`。标识绑定规则摘要和两条关系的身份与审阅版本，关系自身绑定原文版本。它没有授权能力。每次都重算可见例外和反向观察，标识不冻结它们。若返回 `contested`，需连同新反向观察一起审阅。

## 预算、权限与局限

SQLite 索引以域、精确对齐字段、角色和值定位候选。一次读事务内检验令牌、图授权、规则授权和可见文档，随后才扣减候选预算。每类默认核验 4 条，允许 1–16 条，最多 4 类显式例外，另加前提、正向和反向观察。每类最多多看一个索引条目判断截断。预算限制正文核验次数，数据库扫描、历史审阅长度和总耗时仍需单独评测。仅在候选集内枚举有限配对。

两端须有不同研究家族、文档 ID 和来源字节摘要。家族标识由审阅者提供。重复登记同一版本幂等，同一研究的不同报告仍可能占用阅读预算。没有满足独立性要求的配对时报告 `independence`。未对齐或不可见的材料不会被列为候选，也不会通过缺口提示泄露其存在。相同权限下，缺口只描述可见的已登记证据。当前版本的候选若无法核验正文，查询报错，避免损坏的例外被当作不存在。

本实验采用手工角色和精确对齐。它不能验证自然语言与标注是否语义一致，也没有自动发现、跨授权域联合查询、独立科学验证或真实留出收益的结论。回退时停用本地模块或撤销对应授权。
