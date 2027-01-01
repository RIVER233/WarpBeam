# WarpBeam 下游管理层

**管理包 0.9.1** 精确依赖核心 0.4.1，回退到核心 0.4.0 时配套使用管理包 0.9.0，回退到核心 0.3.2 时配套使用管理包 0.8.2，回退到核心 0.3.1 时配套使用管理包 0.8.1，回退到核心 0.3.0 时配套使用管理包 0.8.0。两包在同一新环境安装。旧开发版 0.7.1 固定核心 0.2.0，单独保留用于回退。参见[升级与回退](../../docs/guides/upgrade-0.3.md)和[受管恢复](RECOVERY.md)。下面的版本号记录各功能首次引入的阶段。

单机、单所有者、独立目录。首版以一份报告和一个来源域为边界。管理包在正式仓单独构建。基础包不导入此包，原有 SDK、来源库、MCP 和冻结的 agent/1 保持独立。

[P2 跨组件恢复与隔离验收](RECOVERY.md) 在 0.2.0 加入 Vault、可选 restic、逐件核验和裁决重放。0.3.0 增加独立权威水位、索引重建和无原机演练。所有者通过独立命令 `warpbeam-recovery` 操作。旧版仅有裁决和摘要的演练会保持隔离。

[P3 只读 DBA Bot](ADVISOR.md) 在管理包 0.4.0 提供独立的 `warpbeam-advisor`。当时配套核心为 0.2.0。P2 手册记录的是管理包 0.3.0 引入的恢复功能。

[P4 双源分析与复核](ANALYSIS.md) 在管理包 0.5.0 提供 `warpbeam-analysis`。默认使用 SQLite，DuckDB 是可选依赖。PostgreSQL 只接收离线元数据。

[P5 运行血缘与影响](LINEAGE.md) 在管理包 0.6.0 提供 `warpbeam-lineage`。按实际使用的版本和分区反查已登记的下游，分别记录索引失效与记忆待复核通知。

[单表只读对账](PARTITION.md) 在独立所有者授权下核对一份完成删除处理的 Parquet 导出。仅限本机隔离统计，不写入长期记忆。

[P6 湖仓试点](LAKE_TRIAL.md) 仅在源码仓对照 Parquet 清单和 DuckLake。默认安装、生产入口及管理包版本不变。

[P7 有限自动维护](MAINTENANCE.md) 是本轮路线的收尾。管理包 0.7.1 的所有者命令 `warpbeam-maintenance` 仅将已批准的完整恢复集复制到本机新位置。没有常驻任务，Bot 保持只读。后续按实际缺陷和验收结果维护，不再增设编号阶段。

**0.7.1 升级**　先备份私有目录，升级所有写入端，避免新旧版本交替写入。冻结绑定后不能再列出依赖报告。已有历史流按原命令同步到末尾，即使没有新页也会核对已登记的血缘。没有历史流的来源仍需由所有者提供变更或登记新证据。旧双源记录按[分析约定](ANALYSIS.md)核对版本。旧产物取用前仍须按原证据复核，升级不会自动批准或重算。

## P0、P1 开发顺序与验收

| 阶段 | 复用现有能力 | 本包新增 | 通过条件 |
|---|---|---|---|
| P0.1 目录 | Python 标准库 SQLite、[现有标识约束](../../src/warpbeam/contracts/__init__.py) | 独立文件、应用与模式版本、外键、短事务 | 只登记时不访问来源。未知库和更高版本拒绝写入。卸载本包不影响原库 |
| P0.2 认领 | 宿主文件身份、所有者独立提供的部署标识 | 来源、角色、宿主、范围、能力、代次、别名、冻结 | 同一物理对象不能冒充第二个活动实例。换库或证明不一致拒绝复用。旧代次不可复活，克隆须另行认领 |
| P1.1 观察 | 显式文件和冻结 SQLite 副本 | 有界摘要、结构指纹、范围与覆盖、上次完整观测 | 不采集业务行和路径。断联、伴随日志、超预算均不报空库或删除。未知版本只留观测 |
| P1.2 绑定 | [封装记录](../../src/warpbeam/assets.py)、[逐版引用](../../src/warpbeam/contracts/evidence.py) | 实例内的版本键、输入位置、实际使用边、输出版本、运行与规则版本 | 两次相同登记幂等，同一运行换内容、同一输出换依据均拒绝。整份记录先验权，落库无正文和令牌 |
| P1.3 复核 | [读者 SDK](../../src/warpbeam/sdk.py) 的 audit_asset、read、resolve_evidence | 按输入反查、仅返回受影响主张、区分证据变化和规则变化 | A1 重切块只提候选，重复句不自动选择。A2 隐藏集不影响获准视图，撤权、离线、无权、未知报告统一不可用。A4 原件不变而单位解释改变可定位受影响输出 |
| P1.4 可选历史 | [已启用的来源日志](../../docs/guides/history.md) | 分页入账、去重、本地待复核队列 | 51 条回执分两页处理。重复审批只推进游标，同摘要撤回不漏。缺口、换流、失败重试不能跳过未提交项。普通来源永不自动开启历史 |

P0 对应治理 T01–T03。P1 覆盖 T04、T05、T13、T16 中登记和读取的部分。T06、T14 仅验证本地断点与重试。A1、A2、A4 沿用 DB4AI 的引用、可见范围和规则变更对照。A4 中的记忆采纳、A6 跨组件恢复、外部通知投递和数据库写维护不在本阶段。原生库格式与操作仍按 [原生备份与回放](../../docs/guides/history.md) 处理。

## 模块和数据边界

- [catalog.py](warpbeam_management/catalog.py) 唯一的目录连接和事务入口。使用独立的本地 SQLite 文件，应用标识为 `WBMG`，模式版本为 1。仅在新文件上初始化。每次连接重查标识和版本，更高版本停止写入。第一版没有旧目录可迁移，后续升级前应另存原目录并验证回退。请放在所有者私有目录，单个宿主运行，不让 Windows 与 WSL 共写。
- [observe.py](warpbeam_management/observe.py) 只接受所有者显式选择的单个文件。`file` 算字节摘要，`sqlite` 只允许角色 `backup` 的静态、可信、无伴随日志副本。按表名、列序号、类型、非空、主键、隐藏列标志、索引及键列等计算指纹。视图、虚表、触发器、默认值和索引表达式正文等不在覆盖范围内。默认文件上限 32 MiB，结构检查需要 SQLite 3.37+。目录只存摘要、大小、时间和覆盖状态，不存表名或行。成功状态仅对应指定观测范围。库文件变大或数据行改变不等于结构变更。
- [impact.py](warpbeam_management/impact.py) 在所有者登记的单个 WarpBeam 域内处理 `knowledge/1`、`knowledge/2` 和 `knowledge/3` 的引文与正文锚点记录。`assets.link` 核对封装和摘要，`ranges.source_pin` 解析现有 `wb1` 引文与 `anchor/1` 锚点，`ScopedReader.audit_asset` 在本次授权下复核整份记录。记录里带原位 object 时拒绝登记，原件授权及附件验证仍由原宿主负责。
- [history.py](warpbeam_management/history.py) 只读调用同一版本的 `source_history.log`，适用于已获授权的受管域。未启用时明确失败。适配器只覆盖启用后已发布的回执，不涵盖普通 SDK 写入、其他域或原位文件。没有外发或自动执行任务。
- [cli.py](warpbeam_management/cli.py) 是本地可信所有者入口。只有 `review_output` 的返回值适合交给已提供整份记录的当前读者。所有者的登记、反查、观察、队列和维护命令均不得直接作为读者服务。源码中没有新 HTTP、MCP 路由。

### 实例身份与版本

登记以 `source` 表示逻辑来源，`host` 和 `scope` 为所有者指定的宿主及域。运行、开发、备份、归档、派生与未知分别为 `live/development/backup/archive/derived/unknown`。未知角色只登记，确认后冻结原条目并重登。每个逻辑来源同时最多一个待认领或活动绑定。首版每个物理文件只认领一个活动范围。

认领把宿主、规范位置、独立部署标识、卷与文件号以及可用的创建时间组合核对。只保存指纹。`--instance` 由所有者根据独立部署记录提供，禁止用路径、来源流 ID 或令牌代替。它是本机所有者声明，不能证明哪一个服务正在运行。没有可靠的实例证明时停在待认领。原地覆写且沿用旧部署标识、文件号重用或并发替换后再换回，可能无法只靠文件属性发现。恢复或克隆应主动更换独立部署标识并冻结旧代次。对可疑变化先运行 `check`。它在身份不符时持久冻结，暂时离线返回不可用。普通读者的错误请求只会被拒绝，不能借此冻结别人的绑定。

一个绑定固定来源、代次和作用域。来源版本键为绑定、域、文档 ID、原生修订号，类型固定为 WarpBeam 文档。摘要和操作必须相符。运行 ID 与输出的 ID、修订分别在绑定内唯一。`record` 核对当前授权及证据后，在一个短事务内写输出、输入版本和按封装顺序排列的使用边。相同记录及规则的重复登记返回 `duplicate`，同键换内容或换规则拒绝。新输出应使用带前版关系的新封装和新的运行 ID。位置摘要和逐字摘要用于核对，原始引文与完整记录仍由宿主保管。登记只证明宿主提交了哪份经核验的使用清单，不能独立证明一次外部计算。

### 执行一次复核

开发环境可从正式仓根目录设置 `PYTHONPATH=src:extras/management` 后使用 `python3 -B -m warpbeam_management.cli`。Windows 分隔符为分号。安装时在已具备本仓构建依赖的专用环境中运行 `python -m pip install --no-index --no-build-isolation . ./extras/management`。管理包要求同版本的本地核心。

以下命令假定已有受控的 `./library`、宿主按 [便携证据指南](../../docs/guides/agent-records.md) 生成的 `./report.json`，以及可信环境单独注入的 `WARPBEAM_TOKEN`。示例记录含 `lab` 域的 `a`、`b` 两份文档。`--rule` 必须逐一覆盖实际输入，版本由获准的生产流程给出。`--transform` 是生成整份输出的规则版本。

```sh
warpbeam-management --catalog ./catalog.db init
warpbeam-management --catalog ./catalog.db register study --host workstation --role development --kind warpbeam --scope lab --capability review
# 将注册结果的 id 赋给变量 B。只在确认部署身份后执行 claim。
warpbeam-management --catalog ./catalog.db claim "$B" --path ./library --instance deployment-01 --alias study
warpbeam-management --catalog ./catalog.db check "$B" --path ./library --instance deployment-01
warpbeam-management --catalog ./catalog.db record "$B" --path ./library --instance deployment-01 --run run1 --asset ./report.json --transform calc1 --rule a=units1 --rule b=parse1
warpbeam-management --catalog ./catalog.db affected "$B" --doc a --revision 1
warpbeam-management --catalog ./catalog.db review "$B" --path ./library --instance deployment-01 --run run1 --asset ./report.json --transform calc1 --rule a=units2 --rule b=parse1
```

- `review` 在当前授权下读取证据并再次验权。`evidence_status` 与 `current_input_indexes` 只报告原始依据今天能否核对。`rule_claims` 单列受提取或转换变更影响的主张，`review_claims` 是两类影响的并集。逐文档规则变化按依赖传播，整份输出转换规则变化保守复核全部主张。`unchecked_selectors` 和 `unchecked_derivations` 仍需人工核实。`current` 不证明解释正确或适合外发。
- 用途仅限本地记录复核。规则版本来自当前宿主，目录不会自动探知解析器配置变化。`review` 缺少记录、无法核对绑定、无读权或离线统一返回 `{"status":"unavailable"}`。CLI 成功为 0，资料不可用或参数错误为 2，需要复核、身份变化或观测不完整为 5。
- `relocate(reader, citation, anchor, quote)` 是 Python 辅助函数。宿主在独立对照环境给出新分段的有效锚点。函数核对同域、同文档、同修订、同字节摘要及原句摘要，按同一可见快照逐页回读。仅唯一匹配返回候选，重复句返回歧义，预算不足为不完整。跨分段断开的句子不能自动拼接。不会替换旧引文。快照变化或撤权时沿用 SDK 错误。
- 观察静态库时用 `--kind sqlite --role backup --capability observe` 注册，`claim` 与 `observe` 的 `--path` 指向库文件本身。文件摘要使用 `--kind file`。始终只处理选中的文件，明确确认为冻结副本后才可使用 SQLite 观察。
- 需要历史时，首次登记额外授予 `--capability history`。`sync` 逐页运行至 `applied == observed`，每次用 `--path` 与 `--instance` 重查来源。回看上一页尾回执，仅推进实际落库的位置。一次事务提交回执、版本、通知和游标。断流或尾部冲突应暂停、核对基线并按需冻结重登。回看一条无法证明完整前缀。`pending` 列出本地候选，`ack B --run RUN --change CHANGE` 逐条幂等确认已收悉，不会将报告改判为有效。

## 验证

在正式仓根目录运行。`scripts/check.sh` 先验核心，再单独验管理包。独立打包脚本用临时环境构建两个 wheel，安装后执行管理测试，再移除管理包并复查核心和目录仍在。测试使用合成数据。正式仓不附带现场数据或令牌。

```sh
PYTHONPATH=src:extras/management python3 -B -m unittest discover -s extras/management/tests -v
./scripts/check.sh
python3 -IB extras/management/verify_install.py
```

[实例、权限、版本与历史反例](tests/test_management.py) · [命令行全流程](tests/test_cli.py) · [核心安装验证](../../scripts/verify_dist.py)

另有 [A4 合成 PDF 检查](verify_pdf_rules.py)。在已具备本仓可选 pypdf 的环境运行 `python3 -IB extras/management/verify_pdf_rules.py`。它复用核心两页 PDF 夹具，保持 PDF 字节、修订和报告不变，将生产者提供的单位读取规则从毫秒改为微秒。要求原引文仍能定位，仅延迟主张进入复核。此检查不判断单位的科学正确性，也不要求为基本安装添加 PDF 依赖。
