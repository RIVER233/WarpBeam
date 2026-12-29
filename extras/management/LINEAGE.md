# P5 运行血缘与影响分析

管理包 0.6.0。由可信所有者在现有本地目录中登记已完成的计算。适用于“这份报告用了哪些版本”“哪次构建消费过它”“更正一月的数据后，要通知哪些下游”。目录只覆盖主动登记的运行。读者仍通过当前授权回源。

## 开发顺序与验收标准

| 阶段 | 复用 | 新增及通过条件 |
|---|---|---|
| P5.1 运行 | [目录与代次](warpbeam_management/catalog.py)、[报告实际引用](warpbeam_management/impact.py)、[双源证据](warpbeam_management/analysis.py) | capture 读取已经提交的 P1/P4 记录。derive 接受宿主已完成的派生运行。保留有序输入、输出版本、规则和摘要。同 ID 同证据幂等，冲突、跨范围、未知父版本、迟到旧结果均拒绝 |
| P5.2 反查 | SQLite 外键、事务及反向索引，标准库 deque | 按单个输出或来源旧版本查直接、间接消费者。相同输出的多条路径合并，兄弟输出不串联。分区相交才精确命中，只有表级证据时保留可能影响 |
| P5.3 传播 | 已有目录写事务，沿用 P1 的本地发件箱做法 | 稳定事件号去重。以事件和确切输出引用为单位生成通知。中途失败或超预算不能有半次发布。两种消费者独立重试、确认，旧通知不改变新代次 |
| P5.4 使用前复查 | [SourceMap](../../src/warpbeam/interop.py)、[记忆读取](../../src/warpbeam/memory.py)、P1 review_output | 漏通知时旧索引命中和旧记忆仍被拦截，撤权后旧凭据不能接力。副本不能充当独立依据。确认消息不使证据重新有效 |

[实现](warpbeam_management/lineage.py)和[合成反例](tests/test_lineage.py)只用现有依赖。核心 0.2.0、P1、P4 生产路径保持独立。管理目录首次写入时按需增加 lineage_run、lineage_output、lineage_edge、lineage_change、lineage_notice 及索引。P1 的发件箱以报告为单位，P5 另按输出版本投递，以免一方确认吞掉另一方的任务。

## 登记与查询

按[管理包安装说明](README.md)准备所有者私有目录。每条命令接收一个 UTF-8 JSON 对象，最多 64 KiB。只填非敏感标识符和摘要。目录中不存凭据、路径、业务行或正文。以下文件名和标识均为示例，先替换本地运行号、绑定及摘要。

```sh
warpbeam-lineage capture --catalog ./catalog.db --plan capture.json
warpbeam-lineage derive --catalog ./catalog.db --plan build.json
warpbeam-lineage inspect --catalog ./catalog.db --plan inspect.json
warpbeam-lineage dependents --catalog ./catalog.db --plan downstream.json
warpbeam-lineage impact --catalog ./catalog.db --plan change.json
warpbeam-lineage pending --catalog ./catalog.db --plan queue.json
warpbeam-lineage ack --catalog ./catalog.db --plan receipt.json
```

- **capture.json**　`{"run":"L1","original":"pair1"}` 导入 P4。P1 示例为 `{"run":"L2","original":"run1","binding":"B"}`。run 是目录内唯一的血缘运行号。original 必须存在。输入保留实际绑定、数据集、旧版本和摘要。P1 保留位置摘要和提取规则，P4 保留分区、投影摘要及完整原记录的摘要。绑定 ID 固定实例代次。P4 的输入格式名作为当前固定投影的数据集标识，输出以原运行号命名，版本固定为 1。
- **build.json**　宿主把上一步实际使用的 `outputs[].ref` 填入 inputs。示例输出对应同一次计算中消费了相同输入的索引和记忆。各输出输入不同则分别登记。digest 必须换成实际产物的 64 位小写十六进制 SHA-256。目录校验引用与唯一性，宿主对回执和分区声明负责。

```json
{
  "run":"build1","transform":"project-v1","inputs":["REF"],
  "outputs":[
    {"kind":"index","name":"lookup","version":"g1","digest":"INDEX_SHA256"},
    {"kind":"memory","name":"study","version":"1","digest":"MEMORY_SHA256"}
  ]
}
```

- **inspect.json**　`{"run":"build1"}` 查看运行、父运行及精确输出引用。派生输出允许 report、index、memory。每次限 256 个输入、16 个输出、64 个来源绑定。父输出必须已登记，禁止前向引用。一个输出版本只能由一个运行登记。
- **downstream.json**　`{"ref":"REF","limit":1000}` 从单个输出查所有已登记的下游。depth 从 0 开始，表示直接消费，1 表示再经过一层。结果按运行去重，保留最短距离。match 表示存在的最强依赖证据，不代表结果值必然改变。
- **change.json**　`{"binding":"B","dataset":"sqlite_metrics","version":"v1","partition":"jan","limit":1000}` 预览旧输入被更正的影响。P1 使用文档 ID 和十进制旧修订号字符串，省略分区。P4 以发布方预裁剪的单一分区为准，保留 all、unknown 表示粗粒度。表级与具体分区相遇时返回 possible，已知不相交的分区不传播。P1 整份文档匹配记为 exact。不能用文件修改时间推断版本。
- **P1 已知修订**　所有者同步受管发布历史或登记含更新修订的报告时，同一事务内对账已导入的旧文档版本。即使撤回前后摘要相同，旧报告和下游也会失效，索引与记忆分别入队。已处理的版本重放不重复通知。整批共享 10,000 条边的预算，超限时连同游标一起回滚。尚未导入的旧报告不能再作为新输入。报告队列的确认不代替两个消费者的确认。
- **确认更正**　在 change.json 增加 `"event":"source1-change17"` 再执行 impact。事件号须在目录内唯一，同号换输入会失败。一次事务中登记更正、标记受影响运行、分别写入索引和记忆通知。单独调用 impact 且不传 event 只做预览。P4 分区更正和目录未获知的外部变化仍需显式登记。已经由 P1 对账的旧版本无需再次手工提交。没有自动订阅或监控进程。
- **queue.json**　`{"kind":"index"}` 或 `{"kind":"memory"}` 读取最多 100 条未确认消息。SDK 消费者可用 `pending(catalog, "memory", ref=output_ref)` 在截取前按实际产物精确筛选，避免其他消费者的积压挡住本机通知。消息仅含 notice、ref 和 action，分别为 invalidate 或 needs_review。冻结的绑定不再对外提供待处理引用。消费者按 ref 对准版本，在自己的同一事务中去重 notice 并标记旧索引失效或旧记忆待复核。提交后才确认。未确认可重复读取。
- **receipt.json**　`{"kind":"memory","notice":"NOTICE"}` 只确认指定通知，重复确认幂等。此操作依赖可信宿主已核对消费回执。不会自动重建索引、删除记忆、撤权或消除 stale。新计算须用获准的新版本和新运行号。

## 单表与失效可见性

隔离对账仅按[单表试点](PARTITION.md)执行。批准范围包含本人召回与汇总保留时才可由宿主调用 `lineage.partition_run(catalog, target, request, current, register=True)`。该入口自行取得当前许可并执行计算，不接受外部计算结果。省略 register 时要求已有同一请求和当前决定，执行只读复算并核对旧输出。目录不存逐行记录、许可、原文和取数路径。初次登记的上游运行不代表本人已经批准写入 Memory。

`lineage.partition_pin(request)` 返回 `impact` 所需的四个定位值。目录和表标识共同区分数据集。同一目录内同一原生版本的分区固定导出、单位、业务时点、删除凭证和绑定。发布变更使用新版本，另行登记对旧版本的更正。通过独立裁决检查当前可用性，即使通知尚未消费也不能继续使用失效版本。

确认更正时在同一事务内停用直接和间接依赖，冻结的后代不能阻断可见分支。对外只返回可见输出，查询冻结项仍会被拒绝。回执和通知不可授予读取权限。预览沿用原有的可见范围，遇到不可读后代不会展示明细。

## 判读边界

- 退出 0 表示本地命令完成。registered_only 只覆盖已登记的消费者，空集不能证明外部无依赖。预算按遍历的边计，包含重复路径，默认 1,000，最大 10,000。预览截断时 coverage 为 incomplete，退出 5。写入截断、身份失效、冲突或参数无效时退出 2。
- 目录检查所有关联绑定的活动状态和范围。它无法授予读权。stale 为 false 只表示尚未登记匹配更正。每次取用前重查原数据和当前授权。报告按原资产执行 review_output，外部索引核索引代次并调用 SourceMap.resolve，记忆调用 read_memory 并检查最新修订及审计结果，P4 按原计划 review。不可用时停止交付。
- 数据流依赖不等于独立佐证。Python 辅助函数 `alternative(catalog, run, changed, other, independent=True)` 的下标从 0 起。仅在业务方独立声明两项原始输入可替代，且未发现同源、同摘要、同投影或另一项也已更正时返回 candidate。其他情况保留 needs_review。候选仍要核当前实测和授权，不能自动采纳。派生链不推断独立性。
- 现阶段仅做所有者本地拉取。未接图数据库、消息中间件、远程血缘平台或后台任务。索引与记忆宿主自行决定重建、审核和保留方式。
