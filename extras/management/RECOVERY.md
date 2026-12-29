# P2　跨组件恢复与隔离验收

适用范围为单一所有者、可信本机、明确指定的文件和一套本地 restic 仓库。恢复动作由所有者逐次发起。管理包 0.3.0 复用核心 0.2.0，不改 Vault 格式、来源库表结构、读者 SDK、MCP 或 agent/1。未安装 restic 时仍可组包、核验及隔离演练。

## 开发顺序与验收标准

| 阶段 | 复用 | 新增 | 正例与阻断条件 |
|---|---|---|---|
| P2.1 确认来源与冻结范围 | [P0 绑定](warpbeam_management/catalog.py) 和 [Vault](../../src/warpbeam/vault.py) 协调原生 DB、队列，清理旧授权与宿主绑定 | 整库能力 `backup_all`、逐件清单、外部固定摘要 | 组包前后来源与代次有效。单域复核权不足。外部库须为可信静态副本，拒绝 SQLite 伴随日志、链接、同名保留设备、摘要变化及冲突批次 |
| P2.2 核验与还原 | Vault 原生 verify、restore，SQLite integrity_check | [recovery.py](warpbeam_management/recovery.py) 核对文件集合、大小和 SHA-256，区分必需件和可重建索引 | 必需件缺失列出标签。原生可读但缺附件、额外文件、摘要不符、清单替换、空间不足、已有目标均阻断。缺索引标待重建，重建核验前不能签权。新目录内再次核对复制结果 |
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

`sqlite`、`attachment`、`record` 必需。只有经确认可重建的投影才能标为 `rebuildable_index`。缺外部索引时可由受信任宿主在隔离副本重建并重新核验。未列出的业务件只能由宿主的业务断言发现。顶层和各组件可带 `batch` 标签。全部声明且相同才记 `declared_match`，有缺项为 `unknown`。标签无法独立证明跨库同一时点。水位来自所有者的裁决源，不能根据文件时间猜测。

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
# 必须先由所有者按下文提供独立的当前水位
warpbeam-recovery drill --bundle ./new/bundle --pin "$PIN" --decisions "$DECISIONS" --head "$HEAD_FILE" --authority "$AUTHORITY"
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

## P2.6–P2.8　脱离原机的恢复计划与验收

0.3.0 管理包继续只依赖同仓核心 0.2.0。复用一份本地 restic 仓库、SQLite FTS5 和受保护的所有者文件。核心及管理目录不迁移。升级后只给旧版 decisions 和 head 会保持隔离，须另接当前权威水位。

| 步骤与依赖 | 复用与新增 | 必须通过 | 失败处理 |
|---|---|---|---|
| P2.6 先固定所有者裁决 | 复用 `decisions/1` 和原审批摘要。[authority.py](warpbeam_management/authority.py) 独立保存当前批准范围、代次、事件前缀摘要、文件摘要和序号 | 初始化显式执行。相同输入重投幂等。旧事件前缀不变才允许前进。旧文件和旧 head 一起回滚被拒绝。签权前、使用前、完成前都重查 | 断号、改写前缀、同代次换内容、换范围、过期、写入未完成或水位不可用均不通过 |
| P2.7 重放后重建索引 | [indexes.py](warpbeam_management/indexes.py) 调用原生 [retrieval](../../src/warpbeam/retrieval.py) 的域级投影和 SQLite FTS5 自检。外部索引由宿主函数负责 | 核对当前域每条分段摘要、分词、投影内容及总行数。新进程重开后正例命中旧引用，撤回项不再命中。外部索引逐字节复核 | 原件和必要记录缺失、Vault 校验失败、一部分行丢失、重建内容与原摘要不符均阻断。没有外部重建器则保持隔离 |
| P2.8 无原机演练 | [rescue](warpbeam_management/drill.py) 组合已有仓库读检、指定快照取回和 drill。用离线双 wheel 启动 | 移除对原目录、目录库、原始盘符和开发工作树的访问。凭独立仓库、成功回执、凭据、裁决源完成检查。复核授权正反例并清除临时库 | 错误凭据、错误快照、缺必要件或无当前裁决均不得开放。物理异机另做 T17，不用同机时延承诺 RTO |

### 所有者端只负责推进

由可信所有者核对批准的决定及摘要，并在恢复介质之外保管水位。指定路径的父目录须存在，单写者使用。恢复端只读挂载整个目录，以便观察未完成写入。不要在恢复机上根据收到的旧资料初始化水位。

```bash
# 只在首次建立该恢复集的可信基线时执行一次
warpbeam-recovery advance --authority "$AUTHORITY" --decisions "$DECISIONS" --head "$HEAD_FILE" --initialize
# 后续取得新批准的完整事件序列时执行
warpbeam-recovery advance --authority "$AUTHORITY" --decisions "$DECISIONS" --head "$HEAD_FILE"
```

一个水位文件绑定一个 pin、实例、代次、域与开始水位。换集必须由所有者独立确认新的绑定和完整裁决范围。默认 generation 取 through。需要续期或改变批准而事件数量不变时，由所有者在裁决 JSON 内显式增加整数 generation。后续更新仍须递增。through 不能后退。授权复核不会推进水位。写入通过独占创建同目录 .pending、刷盘和替换实现。残留 .pending 时停止，由所有者核实后处理。没有验证物理断电耐久性。

**信任边界**　恢复机从所有者单独提供的受保护位置读取当前水位。旧裁决与摘要同步回滚可以检出。若连独立水位一起回滚、由不可信恢复者重建水位、上游漏发事件或离线水位已经过时，单机无法证明这是全局最新决定。生产使用须通过现有受控分发渠道确认最新水位和有效期。这里没有增加联网授权服务。

### 索引只在临时副本上重建

- `--rebuild-fts` 只处理批准域已有的 indexed、passages 和当前 heads 之上的词法投影。使用合法的未登记投影快照演练。原生清单损坏或元数据指向缺失表时必须先拒绝。已有表执行一致性检查。检查结果在 `fts.rebuilt` 与 `fts.passages`。这一步不会重新解析 PDF 或重建向量。
- `drill(..., rebuild_index=fn, verify_parts=check)` 可为缺少的 `rebuildable_index` 提供受信任的确定性重建器。函数 `fn(parts, name)` 仅向临时 parts 生成指定标签。随后核验所有外部件的集合、长度和摘要。只有原字节可重复生成的外部投影适用。输入源、人工校订和主记录始终必需。宿主另以 check 复核实际查询和引用。CLI 不执行清单传入的代码。restic 返回部分成功时仍拒绝保存，不能用重建掩盖失败。

### 干净目标上的步骤

构建端在已备好构建工具的正式仓运行 `python3 -IB extras/management/verify_install.py --out /private/new-wheels`，只在安装、测试和卸载通过后向全新目录导出两个 wheel。用可信渠道分发并独立确认程序和回执。目标预备兼容的 Python 3.11+、SQLite FTS5 与本地 restic。将只读仓库复制到目标私有临时位置供 restic 加锁，凭据仅放到独立受控路径。

```bash
python3 -m pip install --no-index --find-links "$WHEELS" warpbeam-management==0.3.0
warpbeam-recovery rescue --restic "$RESTIC" --repo "$REPO_COPY" --password-file "$PASSWORD_FILE" \
  --receipt "$RECEIPT" --decisions "$DECISIONS" --head "$HEAD_FILE" --authority "$AUTHORITY" --rebuild-fts
```

检查 `repository_checked`、`through`、`generation`、`fts`、`grant_tested` 和业务验证标记。rescue 只演练，退出时清理取回和还原目录。CLI 不自动完成宿主业务断言。T17 最终验收还要求独立物理主机与介质、原机断联、重新获取当前权威裁决、应用级查询和独立记录的恢复时间。

## P2.9　笔记撤回与恢复时点

**先选恢复语义。** 原生 Vault 还原捕获时点的数据。用旧快照重新授权可能看到后来撤回的笔记。需要核对当前撤回状态时，使用同一开发版本的核心和管理包，按下面步骤做受管恢复。演练不自动开放服务，普通文档授权和 T17 异机要求保持不变。

### 受管演练

1. 在原库用获准的笔记读者调用 `warpbeam.memory.scope_pin(home, token)`，只把返回的范围标识交给所有者。它对应笔记本名、域、来源模式和精确文档白名单。保密保存裁决文件与记录编号。升级所有写入端后，每次首次撤回会在同一 SQLite 事务内追加一条有序记录，重试同一链接不会重复计数。
2. 在原库仍可核对时，由所有者从已认领的实例导出指定范围的完整撤回序列。每次撤回后更新并独立保存。导出只读，不会更新检查点或批准访问。

```bash
warpbeam-recovery notebook --catalog "$CAT" --binding "$B" --home "$LIB" --instance "$INSTANCE" \
  --bundle ./bundle --pin "$PIN" --scope-pin "$SCOPE_PIN"
```

3. 将上面的完整 JSON 对象放在独立裁决的 `notebook` 字段，把顶层 `schema` 改为 `decisions/2`。沿用原文档事件和批准信息，更新有效期和递增的顶层 `generation`。笔记的 `through` 从零独立计数，事件从 1 连续编号，每条包含 `withdraw_memory`、范围、记录 ID、版次与摘要。核对绑定、代次、域和快照 pin，确认当前水位后再按 P2.6–P2.8 更新独立摘要与 `advance` 检查点。不得从旧快照自行推算空序列。裁决仍受 256 KiB 限制，不可截断。
4. 每个检查点对应一个快照和一个精确笔记范围。原文档检查点可在保留历史且代次前进时扩展到该范围，之后不能降级、换范围、回退或替换事件前缀。其他范围另行核对。更新时暂停相关写入，避免独立裁决落后于原库。缺失最新裁决、发现旧版无序列的撤回记录或版本冲突时，停止恢复该笔记范围并人工复核。
5. 执行原有 `drill` 或 `rescue`。报告中的 `captured` 为快照时点，`grant_tested` 对应文档测试。缺少裁决或仅有 `decisions/1` 时，`notebook_status=pending`，受管副本拒绝未核对的笔记授权。`scope_verified` 表示隔离副本已核对到 `notebook_through`，仅该精确范围可在演练中另行申请只读授权。可信宿主可在 `verify_parts` 中验证并撤销临时授权。CLI 不发放笔记凭据。演练退出清理副本，`ready_for_service` 始终为假。

### 历史反例与验收

**最小反例（2026-12-27）。** [笔记本测试](../../tests/test_memory.py)中的原文保持不变。只撤回笔记 N，保留引用同一原文的笔记 K。用 [Vault](../../src/warpbeam/vault.py) 分别恢复撤回前、后的快照，明确重新授予同名、同域、相同来源模式和文档白名单的笔记读权。本机开发线 `83dee1b` 与远端 main `14939eb` 的固定副本结果一致。

| 样本 | 搜索可见 | 直接读 N 第 1 版 | 原文 |
| --- | --- | --- | --- |
| 原库撤回后 | K | 缺失 | 有效 |
| 撤回前快照，重新授权后 | K、N | 返回原记录，依据复核无异常 | 有效 |
| 撤回后快照，重新授权后 | K | 缺失 | 有效 |

重开两份原生恢复库后结果相同。两个快照均拒绝旧令牌和只有文档权限的新读者。差异来自备份时点。文档裁决仍拒绝 `withdraw_memory`，仅在 [独立笔记序列](warpbeam_management/notebooks.py) 中处理该动作。

<details>
<summary>从正式仓根复现快照时点差异（只用临时合成库）</summary>

```bash
PYTHONPATH=src:tests python3 -B - <<'PY'
from test_memory import Memory, WarpBeam, vault, ValidationError
f = Memory()
f.setUp()
try:
    link = f.reader.save_memory(f.record)["link"]
    for stage in ("before", "after"):
        if stage == "after":
            f.reader.withdraw_memory(**link)
        backup = f.root / stage
        vault.transfer(f.wb.home, "backup", backup)
        new = WarpBeam(f.root / ("restored-" + stage))
        vault.transfer(new.home, "restore", backup)
        grant = new.grant("fresh", "lab", documents=["test", "rule"], memory="study")
        with new.reader(grant["token"]) as reader:
            count = len(reader.search_memory("")["items"])
            try:
                print(stage, count, "asset" in reader.read_memory("fit", revision=1))
            except ValidationError as error:
                assert "missing" in str(error)
                print(stage, count, "missing")
finally:
    f.doCleanups()
PY
```

</details>

[笔记本测试](../../tests/test_memory.py)核对事务失败和重试。[恢复演练测试](tests/test_recovery.py)核对撤回前后的快照、重新打开与重复演练。重放后，搜索、当前版和历史版均看不到 N，K 和原文仍可用。另一笔记本的同名记录保留。断号、回退、来源或修订冲突、签权前水位变化都阻断验收。
