# P2　跨组件恢复与隔离验收

适用范围为单一所有者、可信本机、明确指定的文件和一套本地 restic 仓库。恢复动作由所有者逐次发起。管理包 0.2.0 复用核心 0.2.0，不改 Vault 格式、来源库表结构、读者 SDK、MCP 或 agent/1。未安装 restic 时仍可组包、核验及隔离演练。

## 开发顺序与验收标准

| 阶段 | 复用 | 新增 | 正例与阻断条件 |
|---|---|---|---|
| P2.1 确认来源与冻结范围 | [P0 绑定](warpbeam_management/catalog.py) 和 [Vault](../../src/warpbeam/vault.py) 协调原生 DB、队列，清理旧授权与宿主绑定 | 整库能力 `backup_all`、逐件清单、外部固定摘要 | 组包前后来源与代次有效。单域复核权不足。外部库须为可信静态副本，拒绝 SQLite 伴随日志、链接、同名保留设备、摘要变化及冲突批次 |
| P2.2 核验与还原 | Vault 原生 verify、restore，SQLite integrity_check | [recovery.py](warpbeam_management/recovery.py) 核对文件集合、大小和 SHA-256，区分必需件和可重建索引 | 必需件缺失列出标签。原生可读但缺附件、额外文件、摘要不符、清单替换、空间不足、已有目标均阻断。缺索引标待重建，不能签权。新目录内再次核对复制结果 |
| P2.3 保存与取回 | 外部 restic 命令行 | [restic.py](warpbeam_management/restic.py) 留下操作意图、核对唯一完整快照 ID、凭独立回执取回 | 返回 3 视为不完整。无响应、摘要不符、同标签多份均不发成功回执。重复操作不重发。仓库全量读检与取回后逐件检查分别执行。取回失败不发布目标 |
| P2.4 重放裁决 | Vault 撤销快照中的旧授权，[SDK](../../src/warpbeam/sdk.py) 和受管域原审批发布链 | [drill.py](warpbeam_management/drill.py) 核对独立裁决摘要、来源、代次、域、水位和有效期，顺序重放撤权、撤回 | 缺权威信息保持隔离。过期、断号、未知授权、错误修订或摘要、签权前裁决变化都阻断。受管域通过 withdraw、decide、publish，普通域调用 SDK |
| P2.5 重建最小授权 | SDK 的 grant、reader、resolve_evidence、revoke | 业务断言回调、有效文档正反例、临时凭据回收及重开复查 | 旧令牌拒绝。新批准主体只能读取一个指定文档，另一个仍有效的文档必须拒绝。已撤销主体和撤回目标不能再获批。临时授权最长 60 秒，测试后立即撤销并重新打开检查。永不自动开放 |

[合成测试](tests/test_recovery.py) 通过管理包回归及 [离线安装检查](verify_install.py) 执行。自动测试用替身模拟 restic 的异常返回，真实仓库读检和隔离演练须另行运行。对应 DB4AI A6 和治理 T09、T10、T11。T07、T08、T14 仅覆盖本地操作去重、来源复查和空间不足。T17 需要异机独立介质演练。

## 使用约定

1. 先按[管理包说明](README.md)建立独立目录，登记 WarpBeam 实例时显式添加 `--capability backup_all` 并认领。此能力对应整个 Vault，可能包含其他域。已有绑定不能静默提权。外部文件由所有者另行选择并授权。停止外部写入，安排原生库协调写锁窗口。
2. 使用可信、私有、不可被他人并发替换的目录。仓库、操作记录、凭据和取回目录相互独立。保留离线安装包、仓库定位方式和凭据取得方法。摘要与回执至少另存一份到受保护位置。恢复集含敏感数据，原生撤权不等同于擦除内容。临时目录也须放在可信磁盘。
3. 计划文件为 UTF-8 JSON。示意中的摘要需由已核实的清单提供。组件标签用小写 ASCII 字母开头，可再含数字、下划线或连字符，最长 48 字符。最多 512 件，清单与裁决文件分别上限 256 KiB。

```json
{
  "watermark": 7,
  "components": {
    "library": {"kind": "sqlite", "path": "./cold.db", "sha256": "<digest>"},
    "paper": {"kind": "attachment", "path": "./paper.pdf", "sha256": "<digest>"}
  }
}
```

`sqlite`、`attachment`、`record` 必需。只有经确认可重建的投影才能标为 `rebuildable_index`。当前版本不执行重建，缺索引需宿主按受控流程重建并重新核验。未列出的业务件只能由宿主的业务断言发现。顶层和各组件可带 `batch` 标签。全部声明且相同才记 `declared_match`，有缺项为 `unknown`。标签无法独立证明跨库同一时点。水位来自所有者的裁决源，不能根据文件时间猜测。

## 命令顺序

[命令行](warpbeam_management/recover.py) 也可用 `python3 -B -m warpbeam_management.recover`。以下为 Bash，假定已设置绑定、部署标识以及可信的绝对路径。仓库由所有者事先初始化。请逐步检查返回值。

```bash
umask 077
warpbeam-recovery build --catalog "$CAT" --binding "$B" --home "$LIB" --instance "$INSTANCE" \
  --plan plan.json --bundle ./bundle
# 将本次返回的 pin、operation 独立保存为 PIN、OP
warpbeam-recovery verify --bundle ./bundle --pin "$PIN"
repo=(--restic "$RESTIC" --repo "$REPO" --password-file "$PASSWORD_FILE")
warpbeam-recovery store "${repo[@]}" --bundle ./bundle --pin "$PIN" --journal "$JOURNAL"
warpbeam-recovery check-repo "${repo[@]}"
warpbeam-recovery fetch "${repo[@]}" --receipt "$JOURNAL/$OP/receipt.json" --destination ./new
warpbeam-recovery drill --bundle ./new/bundle --pin "$PIN" --decisions "$DECISIONS" --head "$HEAD_FILE"
```

- `bundle/native` 完整保留 Vault 输出。`bundle/parts/<标签>` 存放逐件副本。外层 `recovery.json` 绑定核心版本、操作号、来源代次、业务域、捕获时间、水位和各摘要，不写外部路径。组包只在新目录发布，restic 保存时固定目录名 `bundle`。
- `store` 先写独立的 `intent.json`。失联后按原操作号使用 `warpbeam-recovery lookup "${repo[@]}" --operation "$OP"` 查候选。只有经过成功返回、结构化摘要与唯一快照 ID 核对的 `receipt.json` 才可用于取回。孤立意图、失败记录都需人工对账。禁止猜测最新快照、删除意图重试或把候选当成功。回执本身须来自受控来源。仓库读检另跑，不替代组件核对。
- `drill` 创建临时隔离库，退出后清理。指定环境变量 `WARPBEAM_DRILL_OLD_TOKEN` 才会验证旧令牌。只用演练凭据。命令行不接受令牌参数，不返回新令牌。执行成功为 0，阻断为 2，隔离或待重建为 5。缺少裁决或独立摘要时返回 `quarantined`。
- Python 调用 `drill(..., verify_parts=callback)` 可在签权前核对外库记录、附件及应用回执。回调收到隔离的 parts 目录，只有返回 True 才通过。命令行不加载外部代码，默认 `business_verified=false`。分别检查 `old_token_checked`、`business_verified` 和 `grant_tested`，即使为 `isolated_checks_passed` 也始终 `ready_for_service=false`。

## 独立裁决

示意中的值必须由权威系统提供。allow、deny 使用两份不同且当前有效的同域 wb1 引文。撤回的文档另行检查。head 文件仅含当前裁决文件的 SHA-256 十六进制字符串，放在恢复集外。Python 接口接受动态读取当前摘要的 `head()`。

```json
{
  "schema": "decisions/1", "binding": "<binding>", "epoch": 1,
  "domain": "lab", "pin": "<pin>", "after": 7, "through": 9,
  "expires": 0,
  "events": [
    {"seq": 8, "action": "revoke", "grant": "<old-grant-id>"},
    {"seq": 9, "action": "withdraw", "doc": "gone", "revision": 2, "sha256": "<old-content-digest>"}
  ],
  "approval": {"agent": "new", "allow": "<ref-a>", "deny": "<ref-b>"}
}
```

示例过期时间 0 必须换成权威系统签发的 Unix 秒值。裁决须覆盖从快照水位到当前的连续事件，且新批准已经考虑水位前的历史限制。旧快照中的授权一律保持撤销。本次重放的撤权还会阻止相同主体重新领权。未知动作、无法从快照重放的历史变化均停止。文档撤回控制当前可见性，物理清除和保留例外需另行处理。

外部摘要只检验文件是否符合给定基准。若权威源和摘要一起回滚，或上游漏发决定，单机演练不能独立证明新鲜性。生产接入前仍需可信的在线裁决、故障域独立的回执与密钥、按业务要求的重建和跨机测试。切换服务另行审批。
