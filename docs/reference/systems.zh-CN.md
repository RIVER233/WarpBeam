# WarpBeam 如何让引用和搜索结果保持一致

[Reference · 接口与架构](../README.md#reference) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

[English](systems.md) · [存储契约](storage.zh-CN.md) · [授权](access.md) · [复现脚本](../../scripts/reproduce.py) · [原始数据](../benchmarks/mcp1.json)

假设一条制度从“每季度检查”改成“每月检查”。发布新版后，搜索要命中新词，旧引文要提示失效，附录的引用仍应有效。如果写进程在清空索引后突然退出，三个结果还能对得上吗？

## 一次事务内提交哪些状态

```mermaid
flowchart LR
    E["可信来源事件"] --> L["BEGIN IMMEDIATE"]
    L --> V{"比较版本号"}
    V -->|更旧| S["拒绝旧事件"]
    V -->|相同| D["核验身份及重放条件"]
    V -->|更新| X["移除旧索引"]
    X --> H["更新版本头或保留撤回标记"]
    H -->|建索引| F["FTS5 段落和有序摘要"]
    F --> R["可选 rowid 范围"]
    R --> C["提交"]
    H -->|撤回或只写原文| C
    C --> Q["下一个读快照"]
```

SQLite 提供锁、日志、主键和 FTS5。WarpBeam 负责事件顺序、重放条件、段落身份、访问范围和引用失效规则。

| 结构 | 作用 |
| --- | --- |
| `heads(source_id, doc_id)` | 当前事件、版本号和有效载荷。撤回后保留版本号，阻止迟到的旧写入 |
| `indexed(domain, doc_id)` | 已建索引的版本和按顺序排列的段落标识的 SHA-256 摘要。只写原文时无此行 |
| `passages` | FTS5 词项、元数据、段落顺序和正文。段落摘要绑定页码、顺序和文本 |
| `passage_ranges(domain, doc_id)` | 连续写入时记录版本及首尾 rowid |
| `temp.permitted`、按权限过滤的 `heads`、`temp.scoped` | 每条连接独立维护的允许列表、可见版本头和用于 BM25 的临时语料库 |

同一版本内容冲突会被拒绝。相同事件重放可为仅存原文的版本补建索引。版本升高后，即使正文逐字相同，原引用仍然失效。调用方保存报告与引用的直接依赖关系，复核时在一个读事务内计算影响范围，写入时无需逐一更新报告。

## 为什么 rowid 能加速，但不能用作引用

FTS5 的文档 ID 列没有索引。若每新增一个文档都先扫描旧段落并尝试删除，建库成本会随文档数呈平方增长。写事务已按主键检查版本头，确认是新文档时可以跳过删除。

替换或限定范围检索时，先用 rowid 区间缩小候选，再核验资料域、文档、版本和有序段落标识摘要。范围缺失、不完整或不匹配时回退到扫描，重建临时语料前先清掉部分复制的词项。`wb1` 引用只依赖逻辑键与摘要。老库只读打开时不会迁移，旧资料仍可能走慢路径。[升级前先备份并停止旧写入端](compatibility.md#upgrading-a-local-home)。

如果只在全域排名后过滤结果，未授权文档仍会影响 BM25 统计。WarpBeam 按可见范围重建临时 FTS5 表。下面是 SQLite 3.45.1 在 1,000 份文档中只允许一份时的 `EXPLAIN QUERY PLAN` 节选。[完整 SQL 和执行计划](../benchmarks/mcp1.json) 位于 `explain` 字段。

```text
SEARCH i USING INDEX sqlite_autoindex_indexed_1 (domain=? AND doc_id=?)
SEARCH h USING INDEX sqlite_autoindex_heads_1 (source_id=? AND doc_id=?)
SEARCH r USING PRIMARY KEY (domain=? AND doc_id=?) LEFT-JOIN
SCAN p VIRTUAL TABLE INDEX 0:>< LEFT-JOIN
USE TEMP B-TREE FOR ORDER BY
```

注意 FTS 虚表这一行的范围约束和最后的临时排序。可见语料越大，复制、计算快照摘要和排序的开销越值得关注。混合检索与多段分页也可能触发较大范围的扫描。

## 离线复现

在可信的源码目录准备 Python 3.11–3.13 和 SQLite FTS5。三条命令依次核对案例、快速试跑 1,000 份文档、运行完整基准。全部使用临时库，无需解析账号和网络。进度写入标准错误流，标准输出只写 JSON 或案例检查结果。

```sh
python -B examples/evidence.py --check
python -B scripts/reproduce.py
python -B scripts/reproduce.py --full > results.json
```

实测版本 `0.2.0rc1+s2.mcp1`，运行时代码与 [377a42a](https://github.com/RIVER233/WarpBeam-MCP/tree/377a42a4516b07c8910b9563a50a1822ff210ba4/src/warpbeam) 一致。复现请使用含脚本和样本的同一提交。环境为 WSL 中的 Ubuntu、Linux 临时目录、Core i7-14700F、CPython 3.12.3、SQLite 3.45.1。写连接实测 `journal_mode=delete`、`synchronous=2`、页大小 4,096 字节。

先核对 `version` 和 `source_sha256`，后者按路径顺序计算 `src/warpbeam` 下规范化 Python 源码的摘要。再核对 `passed` 与同规模下的 `read_sha256`。读取摘要覆盖每种授权范围的一次完整响应，包括排序、原文、引用和快照。本次同规模三轮结果一致。`runs` 和 `races` 保留每次计时。执行计划、调度和耗时会随环境变化。

## 允许读取的范围如何影响延迟

各单元格取三次独立建库所得指标的中位数，各轮样本分开计算。延迟单位均为毫秒。“限读 128”依次为 p50 / p95 / p99，其余延迟均为 p50。

| 文档数 | 写入条/秒 | 库文件字节 | 限读 128 | 全域 | 单篇替换 | 核验 64 条引用 | 64 项结论受影响 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 15,955.6 | 987,136 | 1.7416 / 2.2156 / 2.9264 | 3.6538 | 3.3035 | 2.5290 | 1.0381 |
| 10,000 | 13,432.6 | 9,379,840 | 1.8541 / 2.0204 / 2.6605 | 40.3497 | 3.9397 | 2.3990 | 0.9053 |
| 100,000 | 15,468.2 | 94,171,136 | 1.8238 / 2.2567 / 3.2047 | 400.8553 | 2.6301 | 2.2451 | 0.9877 |

文档数从 1,000 增至 100,000 时，全域检索从 3.65 ms 增至 400.86 ms，限读 128 份的中位数均低于 2 ms。调优时值得先测临时语料复制和快照计算各自的成本。本次只测了整体延迟。部署时按实际需要授权，单独压测需要全域读取的客户端。

### 计时口径

- **装载**　[工作负载](../../scripts/systems.py)给每份虚构制度生成一个短段落。`apply_locked` 每 250 个事件提交一次，包含构造、哈希、提取、索引和提交，排除外部文件读取。每轮每种规模装载一次，授权和更新前记录库文件大小。
- **检索**　通过进程内 `Service.agent_call` 查询靠近末尾的唯一编号，每次检查返回的引用。每轮限读 128 份测 100 次，限读 8 份测 10 次，全域测 5 次。每次只命中一份。
- **替换与复核**　11 次单篇替换分别读取预置文件并提交。在可读 128 份的授权下分别核对 1、8、32、64 条不同的引用。报告测试固定两条引用和 64 项结论，让其中 1、8、32、64 项直接依赖失效引用。每种复核条件测 10 次。
- **采样**　装载后各操作先预热一次，分位数取排序后第 `ceil(n × p)` 个值。包含连接开销与调用内的正确性检查。每轮尾延迟只有 100 个样本，未控制系统页缓存。单机短文本结果不涵盖 MCP 启动、长 PDF、解析服务和模型推理，也无法衡量检索相关性。

## 并发与故障恢复

三轮分别在 128 份文档的库里用 1 个读者和 4 个读者各竞争 25 次写入。每轮读写从同步屏障出发，使用独立连接。一次复核同时检查旧版、拟发布版和无关对照引用，前两条恰好一条失效，对照始终有效。

**实测**　375 次竞争读取中，374 次看到旧版，1 次看到新版。另做的 150 次提交后复核全部看到新版。本机调度明显偏向先读，实验只覆盖实际发生的交错顺序。

脚本包含[六项系统测试](../../tests/integration/test_systems.py)和[三项库管理测试](../../tests/test_vault.py)。需要逐项定位时，在 Linux 下运行以下命令。

```sh
PYTHONPATH=src python -B -m unittest discover -s tests/integration -p test_systems.py -v
PYTHONPATH=src python -B -m unittest discover -s tests -p test_vault.py -v
```

| 注入条件 | 重开或重试后观察到的结果 |
| --- | --- |
| 清空 FTS 后 `os._exit(81)`，或改版并写入额外脏页、提交前以 `82` 退出 | 仍是版本 1，`quarterly` 可查，旧引用有效。`monthly` 和额外数据均查不到 |
| 提交后、应答前以 `83` 退出 | 规则只命中 `monthly`。旧引用失效，重复写版本 2 返回 `duplicate`，重放版本 1 被拒 |
| 把 `max_page_count` 限制到现有页数，再写入大文档 | 触发 `SQLITE_FULL` 并回滚。版本头与索引保持旧状态，重新写入正常大小的版本 2 成功 |
| 两个管理端以 `expected_revision=1` 竞争更新 | 一个 200、一个 409，索引内容属于成功方 |
| 范围缺失、残缺、错误或 rowid 被复用 | 限定检索排名和引用与扫描结果一致。错误范围未误删相邻文档 |
| 改坏快照、尝试覆盖原库、恢复到新目录 | 摘要不符时没有创建目标库，覆盖被拒。新库撤销授权，原库授权不变。导出设置中没有测试用解析密钥 |
| 改名、重扫、修改、再次扫描、删除文件 | 改名保留身份。改稿重复扫描复用同一待审项，批准后发布版本 2。文件消失只报告缺失，版本 2 仍在 |

退出和页数限制实验同时检查 `PRAGMA integrity_check`、FTS5 的 `integrity-check`、检索结果和旧引用。尚未模拟断电、存储设备损坏或宿主文件系统真正写满。

## 公开案例的边界

[案例结果](../benchmarks/evidence.json)取自[公开版次摘录](../../examples/public_editions.py)、[预置的 OAuth 关系](../../tests/rfc_fixture.py)及[模拟撤回](../../src/warpbeam/report_demo.py)。[RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html) 样例对照 8 个旧段落，4 处改变，POST 原文迁移，request-line 在声明范围外，两段注册表说明在所选摘录里未匹配。未匹配时仍需查阅完整标准。章节编号变化也可能触发数字标记。

[rc12](../benchmarks/rc12.json) 和 [rc13](../benchmarks/rc13.json) 是历史单轮样本。[0.1 评估](../history/benchmark.md) 使用另一套工具。上表仅包含本次实测。
