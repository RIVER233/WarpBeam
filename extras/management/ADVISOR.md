# P3　只读 DBA Bot

管理包 0.4.0 增加 `warpbeam-advisor`，核心仍为 0.2.0。由可信宿主一次回答一个受限问题。可以直接看 JSON 或把裁剪后的答复交给允许的客户端。解释采用固定模板，禁用模型后仍可使用。没有新增数据库、模型服务、调度器、代理框架或常驻端口。

## 开发顺序、复用和验收

| 交付顺序 | 复用现有代码或成熟工具 | 管理包新增 | 验收标准 |
|---|---|---|---|
| P3.1 限定谁能问什么 | [目录只读事务、认领与代次](warpbeam_management/catalog.py)、核心 identity 和 unique_keys | 受信策略按主体、宿主、有效期、对象和动作裁剪。只接受 action 与 ref | 无权、未知、过期、停用、换库、冻结、额外参数、重复键均不外泄。交付前再查策略，隐藏集变化不改变可见答复 |
| P3.2 已有报告与解释 | SQLite 的只读连接和现有 observation 表。[P1 整份报告复核](warpbeam_management/impact.py)、原生读者授权及证据审计 | 单对象观测对比、证据变化与规则影响摘要、固定中文解释 | 最新观测完整时与此前最近一次完整观测比较，跨过中间失败记录。缺证显示未知。单域读权不能看到其他项目或请求整库操作。正文、日志或表注释的伪指令不触发维护。复核途中撤权则拒绝交付 |
| P3.3 只读预演 | P1 已登记的运行与输入、宿主批准的保留信息 | 固定目标、计划指纹、预算、期限、失败处置与验收条件 | 只预演一个对象，变更集合恒为空。报告输入在本次授权窗口内到期且有写入者时提示冲突，要求所有者核查正式保留措施。不能自行延长或清除 |
| P3.4 跨宿主查状态 | [P2 的恢复清单](warpbeam_management/recovery.py)和 [restic 适配器](warpbeam_management/restic.py)已有意图、失败记录与成功回执 | 接手宿主以原操作号重新授权，核对清单及独立回执摘要 | 断联重问不创建新操作。无独立摘要继续未决。迟到冲突、换代次、换主体均不能沿用成功结果。见回执不能推断可恢复 |
| P3.5 停用与回归 | 现有 [双包离线验证](verify_install.py) 与所有者 CLI | 一次性入口、停用开关与[反例](tests/test_advisor.py) | 停用后拒绝新查询，所有者独立恢复仍可用。核心不导入管理包，冻结的 agent/1、维护 MCP 和恢复实现不变 |

对应 DB4AI A2、A4、A5 和 A6 中的权限、规则变更、重复执行与恢复状态。覆盖治理 T07、T12、T13、T15、T16 的只读部分。未新增执行、审批、保留策略写入或后台任务。DuckDB 跨库分析留给 P4。当前无需 LangChain、数据库服务器或新的 MCP 路由。

## 宿主配置

可信宿主先认证使用者，再设置下列环境。策略文件只能由所有者更新，放在私有目录内，以原子替换方式分发。模型和非可信调用方不能控制环境、命令行、工作目录、策略或底层文件系统。该 CLI 不隔离拥有本地文件权限的用户。

- `WARPBEAM_ADVISOR_POLICY` 为策略文件绝对路径。仅放引用和授权配置，禁止存储令牌。
- `WARPBEAM_ADVISOR_SUBJECT` 与 `WARPBEAM_ADVISOR_HOST` 由宿主注入。交接时接手者使用自己的配置。
- 仅 review 需要宿主注入现有 `WARPBEAM_TOKEN`。必须是同主体、同域、同授权 ID 的普通读者令牌。复核前后均检查授权，原生 SDK 还会复核整份报告。勿向模型传递令牌、配置、完整记录或环境。其他查询无需任何来源令牌。

策略示意中的 expires 为 Unix 秒，0 表示已过期。替换成可信有效期与真实绑定，路径均为本机绝对路径。各引用必须由宿主预先授权。调用方看不到资源列表。

```json
{
  "schema": "advisor-policy/1",
  "enabled": true,
  "subject": "alice",
  "host": "station",
  "expires": 0,
  "resources": {
    "cold": {
      "kind": "observation",
      "actions": ["report", "explain", "plan"],
      "binding": "<binding>", "epoch": 1, "scope": "lab",
      "catalog": "/private/catalog.db", "path": "/private/frozen.db", "instance": "deployment-1"
    }
  }
}
```

| kind | 资源配置 | 输出范围 |
|---|---|---|
| observation | 如上，目录须有 observe 能力。仅对可披露该完整文件大小及变化的主体授权 | 上次观测时间、逻辑字节、指纹类型及与前一条完整观测的比较。最新记录不完整时返回未知。缺少完整基线时不推断相同。不扫描业务行，不新增观测 |
| review | 同样的目录和绑定字段，path 为已认领的 WarpBeam home。另给授权 ID grant、运行 ID run、报告文件绝对路径 asset、transform、extractions。规则同 P1 | 只返回当前登记报告的影响主张数、其中涉及规则的主张数、依据是否仍有效、是否有未核验项。两项计数可能重叠。无主张名、文本或其他报告总数 |
| operation | ref 为 32 位小写十六进制原操作号。给 binding、epoch、scope、pin、manifest 的绝对路径、journal 根目录绝对路径及可选 receipt_digest。基础动作为 status | 仅读指定操作的记录，恢复集校验和演练结果仍未知。无需源实例、密钥、备份数据或 restic 可执行文件 |

review 的可选 `retention` 形如 `{"until": 1800000000, "writer_active": true}`。它表示宿主已核实并授权披露的当前报告输入到期时间和写入者状态。预演按 until 是否早于或等于策略截止时间提示风险。没有这项证据时不推断可清理，不自动发现其他写入者。P3 不检查实际保留措施是否落实。

## 调用与返回

基础权限为 report 或 status。需要解释或预演时还须分别列出 explain、plan。每次调用由可信宿主固定程序和环境，只有标准输入的单个 JSON 对象可由 Bot 构造。

```sh
echo '{"action":"report","ref":"cold"}' | warpbeam-advisor
echo '{"action":"explain","ref":"cold"}' | warpbeam-advisor
echo '{"action":"plan","ref":"cold"}' | warpbeam-advisor
echo '{"action":"status","ref":"0123456789abcdef0123456789abcdef"}' | warpbeam-advisor
```

成功返回 `advisor/1`，进程退出 0 表示完成查询。拒绝或不可用返回 `{"status":"unavailable"}` 并退出 2。状态为 unknown 或 pending 不代表通过。请求上限 1 KiB，策略 64 KiB，意图和失败记录各 8 KiB，报告沿用 P1 上限 48 KiB，清单与回执沿用 P2 上限 256 KiB。Python 宿主调用 [answer](warpbeam_management/advisor.py) 时应先限制输入大小并拒绝重复键。没有自动外发、写审计库或创建会话。若宿主记审计，只保留授权内的动作、结果码和时间，勿记原始输入。撤权不会抹除宿主已经保留的历史内容。

预演 ID 绑定主体、宿主、资源配置、期限与本次可见结论。相同输入重复预演不会创建任务。ID 仅用于比较，没有审批或执行效力。重新行动前应重新核对当前证据。任何日志、表注释、报告正文、数据库名均不能作为动作、参数、路径或模板直接返回。

## 接手宿主的状态语义

所有者通过受控渠道提供 recovery.json、原操作号目录下的 intent.json 和已有的 receipt.json 或 failure.json。独立传递已确认的 pin 和成功回执文件 SHA-256。接收端策略不能由交接资料自动生成。只需这些小文件，不要转交原宿主环境和密码。读端仅报告这一批资料能证明的状态，不保证资料为远端最新，也不能抵抗策略与资料同时被替换。

| status | 可确认的事实 | 下一步 |
|---|---|---|
| pending | 有意图，但无法证明成功。意图可能在实际执行前就已落盘 | 按原号找所有者核对，不重试。即使提供了成功文件，缺独立摘要仍未决 |
| incomplete | 备份器标记副本不完整 | 保留反例，拒绝当作可恢复副本 |
| conflict | 成功和失败记录同时存在 | 暂停并人工查证 |
| receipt_seen | 成功回执匹配独立摘要、原操作号、清单和完整快照 ID 格式 | 仍需所有者独立检查仓库和隔离演练。restore_verified 恒为 null |

交付前再读操作证据。状态变化则拒绝本次交付。所有状态均不调用仓库或执行器。禁用策略时设 enabled 为 false，不影响已经在其他系统执行的动作。
