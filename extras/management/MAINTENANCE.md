# P7 有限自动维护

管理包 0.7.1。当前路线在此收尾。今后按实际故障、安全边界和可测收益维护，无新增编号阶段。

**唯一开放的动作**　把所有者逐次批准的完整 [P2 恢复集](RECOVERY.md)复制到本机私有新目录，核验后发布。适用于单一受信任所有者和同一份本机管理目录。没有后台定时器，宿主可在批准有效期内调用一次 apply。Bot、读者 SDK 和 MCP 不获取执行权。无任意 SQL、外发、覆盖旧副本、清理、切换在线库或自动恢复授权。

**交给 P2**　所有者确认操作状态为 verified 后，可把操作号下的 verified 目录和独立保存的清单摘要直接交给 P2 的 restic 存储入口。P7 不自动调用 restic。P2 只接收完整的 bundle 或 verified，仍按原恢复集操作号防重。取回时只允许一个顶层目录，核验清单与操作号后统一发布到新目标下的 bundle。镜像操作号不能代替恢复集操作号或快照回执。

## 开发顺序及验收

| 顺序 | 复用与新增 | 必须通过 |
|---|---|---|
| 1 预演和批准 | [P0 目录](warpbeam_management/catalog.py)实例与 backup_all，[P2 verify](warpbeam_management/recovery.py)和 Vault。新增固定 mirror/1 计划 | 只认完整恢复集，缺可重建组件也拒绝。核对主体、实例代次、域、固定清单摘要、输入和目标位置、预算与绝对期限。改参数、过期或冻结后不得发布 |
| 2 认领与执行 | SQLite BEGIN IMMEDIATE，新增操作行和同资源互斥 | 先持久化意图才能创建目标。相同绑定或相同目的地的并发操作受阻。竞争者结束后旧计划仍无效。不同操作绝不复用已有目录 |
| 3 独立核验 | 原生 Vault、SQLite integrity_check、逐件摘要、空间检查 | 按批准的文件大小复制，逐件刷盘，重新核对目标与源。最终事务复查授权与停止代次后才发布。意图写入失败不复制，目标盘满不产生成功回执 |
| 4 失联与回滚 | 沿用 P2 意图和回执分离的做法，新增原号核对和失败隔离 | 发布后失联可按原号补记。缺证保持 pending。隔离失败保留 stage 和旧副本，阻断冲突工作，不能自动重试 |
| 5 停止与恢复 | 同一管理目录内持久化停止状态和代次 | 跨进程可见。执行中停止时拦截后续发布。resume 不复活先前批准。状态与历史核对仍可用 |

[执行器](warpbeam_management/maintenance.py)与[合成反例](tests/test_maintenance.py)只依赖现有组件。管理目录按需添加 mirror_gate 和 mirror_job，P2 格式、P3 的只读策略及核心契约保持不变。

## 使用边界

- 由受信任的本地所有者管理目录、工作文件和执行入口。worker 是宿主绑定的非敏感执行者标识。CLI 不提供多租户认证或双人会签。批准入口和目录写权不得授予 Bot，不能将一个命令包装器同时当作不受信任客户端的审批服务。
- 预先创建仅所有者可写的 root，与源库、恢复集和目录文件分开。本机文件系统须支持可靠的文件身份与同目录改名。不能让其他进程任意替换目录、回滚控制库、修改系统时钟或绕开本目录另起执行器。禁止通过网络共享协调多台主机。
- 即使只有一个业务域要恢复，整库镜像也可能包含其他域。要求已认领的 WarpBeam 实例具有 backup_all，指定恢复集及其独立可信摘要。镜像是受保护的明文文件，沿用受控存储权限。需要加密归档仍使用已有的 restic 流程。

## 操作示例

工作文件 job.json 为所有者私有的 UTF-8 JSON，最多 8 KiB。以下是字段示例，须替换为本机已确认的值。expires 使用 Unix 秒，示例 0 故意不可执行，有效窗口最长一小时。max_bytes 缺省 64 MiB，上限 128 MiB，另留 8 MiB 空间。最多 520 个文件，包含清单。预算按文件长度合计，校验会重复读。

```json
{
  "binding":"B","home":"/private/library","instance":"deployment-01",
  "bundle":"/private/recovery/set","pin":"P2_RECOVERY_JSON_SHA256",
  "root":"/private/mirrors","worker":"host01","expires":0,"max_bytes":67108864
}
```

```sh
warpbeam-maintenance --catalog ./catalog.db plan --job job.json
# 所有者对照原工作文件，核对目标、域、清单、文件数、字节、预算和有效期后，单独提供已审阅的 digest。
warpbeam-maintenance --catalog ./catalog.db approve --job job.json --digest "$DIGEST"
# 只用批准返回的 operation 执行一次。执行器不产生新批准。
warpbeam-maintenance --catalog ./catalog.db apply --job job.json --operation "$OP"
warpbeam-maintenance --catalog ./catalog.db status --operation "$OP"
# 仅在需要核对历史效果时使用原工作文件及操作号。
warpbeam-maintenance --catalog ./catalog.db reconcile --job job.json --operation "$OP"
```

plan 不写目录。approve 重新生成计划并比对摘要，重复批准同一未执行计划返回原操作号。计划含工作文件字段摘要、目录身份摘要、停止代次和同资源操作基线。目录记录批准、开始、结束时间和受限原因，不保存业务正文、明文路径或令牌。apply 重读计划，校验当前绑定，提交 pending 意图。操作目录为 root 下的随机操作号，只有校验通过的 stage 才会改名为 verified。仅有目录名不能证明已完成。

| 状态 | 处理方式 |
|---|---|
| approved | 有历史批准记录。执行时仍要重验时限、来源、目的地和开关 |
| pending | 正在执行或结果未知。先查询，禁止另起操作号。reconcile 只核对该操作号下唯一的 verified 和完整恢复集，不能把 stage 提升为成功 |
| verified | 镜像在该次检查中通过。reason 为 reconciled 表示补回执。后续使用前仍须按 P2 重验恢复集、裁决和授权 |
| blocked | 已认领但尚未产生可发布副本，核对失败原因后重新预演 |
| rolled_back | 失败暂存已改名隔离至 quarantine。保留原副本，不会释放隔离占用 |
| rollback_failed | 隔离未成功，保留现场与互斥。停止并人工核对，禁止覆盖现场或自动清锁 |

CLI 成功执行或查询已批准、已核验状态返回 0，阻断或输入错误返回 2，待核对和失败状态返回 5。失联或回执写入失败时以实际持久化状态为准。停止期间、批准过期后可核对过去发生的发布，不得据此重新执行。

## 停止与人工处置

```sh
warpbeam-maintenance --catalog ./catalog.db stop
warpbeam-maintenance --catalog ./catalog.db resume
```

停止作用于该目录。开关切换与最终发布使用同一写事务顺序。每件复制前及最终发布前复核，正在进行的文件复制或完整性检查可能继续到检查点。已完成的发布不会自动撤销。恢复开关后需重新预演并批准。

若控制盘不可写，不能假设 stop 已持久化。先在宿主停调度并隔离执行进程，保留原操作号、目录、旧副本、目标和可信摘要。恢复控制空间后按原号核对。没有完整发布证明的 pending 或 rollback_failed 保持封锁，需由所有者独立取证处置。本版不提供强制解锁、重发或自动删除。文件改名与 SQLite 提交之间存在中断窗口，未承诺物理掉电耐久或跨主机恰好一次执行。
