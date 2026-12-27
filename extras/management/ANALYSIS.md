# P4 双源分析与复核

管理包 0.5.0。单机所有者从两个已批准的冻结副本中选择一种比较，得到汇总和可复核的运行 ID。核心、P2 恢复、P3 只读助手保持独立。业务定义、授权发布和恢复仍归各源所有者。

## 开发顺序与验收

| 顺序 | 复用 | 新增与通过条件 |
|---|---|---|
| 1 确定输入 | [P0 认领与代次](warpbeam_management/catalog.py)、[P1 文件摘要及伴随日志检查](warpbeam_management/observe.py) | 独立的 `analyze` 能力限 backup。同一范围、两个不同绑定、固定顺序。仅 observe、跨范围、冻结、错摘要、截断库和 WAL 均停止 |
| 2 比对 | Python sqlite3、可选 DuckDB | [固定投影与双源计划](warpbeam_management/analysis.py) 先验证格式、唯一键、整数范围。两引擎执行[相同聚合](warpbeam_management/_analysis_worker.py)，交集、单边数量、差异数和总量须与手算一致 |
| 3 复核 | 现有 SQLite 目录、短事务和规范化摘要 | 首次成功懒建 analysis_run。相同 ID 同证据幂等，冲突拒绝。复核重新验权、重算，不改原记录。能单独定位输入或规则变化。查询期间换件或撤权不得发布 |
| 4 限额 | 标准库子进程和引擎原生限制 | 文件、行、内存、时间分别压低测试。超限不写成功记录，放宽预算可重试。缺少指定引擎须明确失败 |
| 5 第二种数据库 | PostgreSQL 自带 information_schema 与 psql | [只读导出](pg_columns.sql)仅覆盖当前 schema 可见基表的列数。合成两表与 SQLite 的一表比对，要求一个同名且列数相同、一个仅右侧。逐源保留恢复计划引用 |

合成回归见 [test_analysis.py](tests/test_analysis.py)，默认环境无需 DuckDB 或 PostgreSQL。真实引擎对照另在隔离环境做。每次只处理一对来源，不接受任意 SQL、目录扫描、在线连接或凭据。

## 使用

按[安装说明](README.md)准备私有环境和目录。默认 SQLite 3.37+。仅在需要对照时安装管理包的 `analysis` extra（duckdb==1.5.2），可在已有构建依赖、核心包及本地轮包目录的环境执行 `python -m pip install --no-index --find-links ./wheels --no-build-isolation './extras/management[analysis]'`。分析运行时不会下载组件，也不会在引擎缺失时改用另一引擎。

1. 将可信发布物放在只读目录。仅使用无伴随日志、绝对路径、无链接和通配符的普通文件。所有者须从发布清单独立核对版本、分区、实例、摘要、匹配键的含义和单位。分区标签描述已裁剪文件，不执行行级过滤。以第一份为例，另一份换来源名和实例分别登记认领，PG 导出用 `--kind file`。

```sh
warpbeam-management --catalog ./catalog.db register left --host workstation --role backup --kind sqlite --scope lab --capability analyze
# B 为上一步返回的 id
warpbeam-management --catalog ./catalog.db claim "$B" --path /approved/a.db --instance copy-a
```

2. 准备本地私有 JSON 计划（最多 64 KiB），替换示例路径、绑定和摘要等占位值。标签用非敏感标识。缺省引擎和预算如下。

```json
{
  "inputs": [
    {"binding":"LEFT","path":"/approved/a.db","instance":"copy-a","format":"sqlite_metrics","version":"v1","partition":"p1","sha256":"LEFT_SHA256","recovery_ref":"plan-left"},
    {"binding":"RIGHT","path":"/approved/b.db","instance":"copy-b","format":"sqlite_metrics","version":"v3","partition":"p1","sha256":"RIGHT_SHA256","recovery_ref":"plan-right"}
  ],
  "unit":"items","rule":"count-v1","engine":"sqlite",
  "budget":{"max_bytes":67108864,"max_rows":10000,"memory_mib":32,"timeout_ms":10000}
}
```

3. 运行和复核。退出 0 表示记录成功、相同重复或复现，5 表示需复核，2 表示阻断。复核使用同一对绑定和原顺序。旧摘要与文件不符先阻断。经所有者重新核准的同实例版本可更新计划后复核。换物理实例须重新认领并使用新运行 ID。

```sh
warpbeam-analysis run --catalog ./catalog.db --run pair1 --plan plan.json
warpbeam-analysis review --catalog ./catalog.db --run pair1 --plan plan.json
```

- 两侧 `sqlite_metrics` 读取普通表 `metrics(item_key TEXT, amount INTEGER)`。键以原字符串精确比较，UTF-8 长度 1–256 字节，禁止重复。值为 0 至 10¹² 的整数。规则和单位标识解释已发布值，程序不代做单位换算。
- 结构比较用 `unit=columns`。左右分别选 `sqlite_columns`（main 普通表的 ncol，排除 sqlite_ 内部表）或 `pg_columns`（最多 1 MiB 的 UTF-8 JSON 数组，如 `[{"name":"metrics","columns":2}]`）。在 PG 所有者环境核实当前 schema 和最小读取权限，用只读会话运行源码仓的 `psql -XAt -v ON_ERROR_STOP=1 -f extras/management/pg_columns.sql > columns.json`。使用 UTF-8 客户端和无转码重定向。PG [可见列](https://www.postgresql.org/docs/current/infoschema-columns.html)受权限限制。表名和列数相同不能证明字段定义或业务语义相同。
- `matched` 为共有键数，`changed` 为共有键中数值不同的数量。单边键仅指所选范围内未匹配。每源可填 `batch`，返回 unknown、different 或 same_label。均保留 `business_consistency=unproven`。相同字节标出 identical_bytes，不能充当独立佐证。
- 同一绑定、输入格式、版本和分区只能对应一个文件摘要，与左右次序无关。all 和 unknown 共用粗粒度键。换内容应换版本，具体分区之间可独立发布。review 仍可按原运行号查看变化，不改历史。
- 0.7.1 首次登记或导入血缘时从既有分析回执建立 SQLite 索引表 analysis_pin。历史同键多摘要只阻止该键继续登记和导入，返回 version_conflict。应核对发布清单，对已登记的旧依赖用 P5 impact 标记失效，按新版本复算。保留原回执，避免混用旧写入端。
- 目录只记运行 ID、时间、输入绑定与代次、格式、版本、分区、批次、可选恢复引用、文件大小及摘要、投影行数及摘要、模板与查询摘要、引擎和版本、规则、单位、输出摘要。明细键、路径和汇总值不入该表。复核的 changed_inputs 从 0 编号，changed_conditions 单列计算条件，output_matches 单列输出。即使结果相同，换规则仍需复核。限额只影响执行，不充当业务版本。

## 运行和恢复边界

- 硬配置上限为两文件合计 128 MiB、两侧合计 20,000 行、引擎 128 MiB、60 秒。最小均为 1 个对应单位。输入字节按文件大小计，前后校验会重复读。父进程在阶段间和 SQLite 扫描中检查时间，子进程到期强制终止。文件系统阻塞和提交时间没有实时保证。
- 子进程只收摘要键、整数、引擎和内存额度。SQLite 用 hard_heap_limit，DuckDB 单线程，禁外部访问、自动装载与安装扩展、临时文件溢写，并锁配置。[引擎内存限制](https://duckdb.org/docs/stable/operations_manual/limits)不覆盖整个进程。处理独立数据时按[安全部署建议](https://duckdb.org/docs/stable/operations_manual/securing_duckdb/overview)在宿主另行限制网络、挂载与总内存。CLI 本身不提供操作系统沙箱。
- 每源的 recovery_ref 指向所有者维护的独立计划，缺省表示未知。SQLite 由源应用恢复冻结库和所需附件，再核版本和摘要。PG 由管理员用原生备份及所需日志恢复至隔离实例，核角色和 schema 后重新导出。派生投影从同版本清单重建。任一源不可用，保留原记录并停止复核。恢复引用和元数据导出都不能代替备份或跨库一致性证明。无需增加共享事务、常驻分析库或第二份权限系统。
