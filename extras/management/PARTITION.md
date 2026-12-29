# 单表 Parquet 隔离对账

[管理包入口](README.md) · [只读适配器](warpbeam_management/partition.py) · [受限计算](warpbeam_management/_partition_worker.py) · [合成对照](tests/test_partition.py)

本入口只核对一次经所有者批准的单表、单分区导出。源端须已完成筛选和删除处理，生成不可变文件，并给出独立对账值。原表、目录查询服务和对象存储不在此读端的访问范围。核对结果只给本机所有者，不会写入管理目录、P5、长期记忆或模型请求。

## 首次读取

1. 所有者指定目录和表身份、原生快照、业务时点、分区、必要列、用途、预算、保留期与停止条件。在独立环境中核准读取和保留范围。现有管理目录绑定须为 `file`、`backup`、`local` 且具有 `analyze` 能力。由所有者另行认领，核对过程只读。无业务对象、独立批准或恢复水位时停止。
2. 只接受一个经发布方按删除记录处理过的 Parquet 文件。提交当前快照的删除处理回执摘要及保留引用。发布方负责原生删除语义和原表到导出的一致性，不能由导出文件自身推断。未物化删除的原始数据文件不可直接交给此入口。
3. 固定投影依次为 `item_key: string`、`partition: string`、`amount: int64`，键为无空白的唯一代号，所有行的分区必须一致。空值计入 unknown，known_sum 只累加已知非负数。单位限 pages、items、units、kg。跨分区、重复键、多余列、表级或列级自定义元数据、负值、溢出、行数或独立预期不符均停止。发布方另须确认键和文件内无业务标识与私有元数据。空分区与全部未知应按三项统计共同判读。
4. 使用 Linux、bubblewrap 与可选的 `partition` 依赖组。只读解释器前缀应专供运行时，不能混放业务文件。工作进程使用独立命名空间、无外网、私有临时目录、内存上限和固定投影。只传入已验证字节、分区及行数上限。默认单次 8 MiB、1 万行、10 秒，最高 32 MiB、10 万行、30 秒。时间限制包含预检与执行，宿主同步回调或文件读取如阻塞，只能返回后拒绝超时结果。工作进程受子进程超时限制。
5. 宿主在独立于导出及恢复副本的授权系统中按绑定、表、分区、运行号读取当前决定。无权、撤回、更正、恢复、过期、缺件或无法核对时返回空值或抛错。许可有效期至多一小时，可在任何时刻停止。跨进程最后核验与显示之间仍有时差。

## 宿主接口

`Partition` 固定目录与表身份、快照、分区、列与类型版本、时点、单位、文件字节和摘要、删除凭证、保留和恢复信息。时间均为 Unix 整秒。独立核得 `Control(rows, unknown, known_sum)` 后创建 `Request`。空分区或全未知时合计必须为零。将 `ticket(request)` 的摘要交给所有者核对，审批方独立保留原请求、准许期限和决定编号。不得在调用过程中从请求自动生成许可。

```python
from warpbeam_management.partition import check_runtime, admit
from warpbeam_management.partition_host import TrialLedger

# read_decision(binding, table_id, partition, run) returns a current Permit or None.
check_runtime()  # no source opened
admit(catalog, target, first, read_decision)  # metadata only
admit(catalog, target, replay, read_decision)
# Once, after approval, in the owner's independent accounting location.
ledger = TrialLedger.create(ledger_path, [(first, first_permit), (replay, replay_permit)],
                            max_calls=2, max_bytes=2*first.source.size, max_ms=20000)
receipt = ledger.compare(catalog, target, first, read_decision)
# For delayed display, verify again immediately before rendering.
display = ledger.verify(catalog, target, first, read_decision, receipt)
# In another process with the separately approved replay request.
second = TrialLedger(ledger_path).compare(catalog, target, replay, read_decision)
```

**试点账本。** 示例按获准两次、每次不超过 10 秒计算。实际使用所有者批准的上限。两次请求须为同一所有者、同一发布和同一预期，各有独立运行号与决定编号。宿主为每个任务在恢复集之外独立保留唯一的[账本](warpbeam_management/partition_host.py)，只接受 `isolated-comparison / local-owner / aggregate-only`。账本保存批准摘要、逻辑用量和回执摘要，未保存正文或可复用许可。创建账本需单独授权，不在管理目录、被查副本或源码目录建账。账本遗失、疑似回滚、版本不明时停止，按外部留存的最新裁决处理，不可用另一份新账本或恢复旧账本继续支用原许可。

在实际读前先核对完整当前决定，再用事务预留一次调用、完整文件大小与单次时限。每个请求仅能支用一次。额度按预留扣减，运行失败、中断、重启或并发不得重复支用。可用 `ledger.usage()` 核对剩余额度、每次预留和实际读到的逻辑字节。中断遗留的 `reserved` 记录按用量未知处理并保留扣额。`checked` 仅表示已经得到对账回执，不能证明交付。预检与支用前的拒绝不计数据读取，源端提取、核对、物理 I/O 和外部服务成本另记。

**文件和目录变更。** Linux 读端在单次实际读取期间临时监听目标文件的 inotify 事件，捕获同一时钟粒度内的等长改写。监听不可用时拒绝，不重复读取文件。独立裁决等待期间不持有目录读锁，发现 SQLite 目录提交后仅重核一次，持续变化时停止。文件事件和时间戳无法证明远端文件系统、其他宿主写入或两次调用之间的状态，仍要求本机不可变导出和独立发布水位。

**撤回时点。** `admit` 只核验元数据。每次执行都先探测实际隔离环境，在打开前、首字节读取前、计算完成关闭文件后分别核对目录，随后取独立现行决定。首字节前的决定是本次读授权的截止点，撤回早于该决定时读取零字节。已经开始的读取按实际用量记录，读后核验失效时不交付。账本落盘后再复核文件状态和现行决定。交付截止点为最终独立裁决返回时，延迟显示前须另行 `verify`。后者仅用于已获准且固定的本次回执，不读取原始数据或重新计算。原件变化需重新核准新任务。源端与本机之间不提供分布式原子操作。

试点的裁决回调须是可在线程中调用的无副作用查询。账本在等待回调超时时拒绝返回，已经阻塞的查询线程可能仍在运行。宿主须另设源端超时，无法保证同步本机文件操作及时返回时应配置外部进程时限。实际读取的文件、目录和解释器均须为受信的独立环境。单次执行的实际耗时若超过限额，停止后续试点并核对资源消耗。

**其他用途。** 底层 `partition.compare(catalog, target, request, current, timeout_ms=...)` 只做一次只读比较，不写账本或自动累计用量。可选 `timeout_ms` 只能收紧单次时限。宿主允许本人召回时须按 `owner-recall / local-owner / approved-aggregate` 单独发起请求，重新审批与限额，不可继承隔离对账许可。`require_current(catalog, target, request, current, permit)` 可在登记或召回时确认当前目标和完整许可仍相同，不能替代实际复算。血缘登记和人工批准另受宿主约束。

宿主负责真实性、独立预期、读权、停用裁决、操作留痕和按期清理。源端须在生成导出前独立核对每条附件的归属与删除状态，再核对导出的键、分区、值及空值位置。三项汇总相同不能证明逐行一致。如果只批准导出，验收结论仅覆盖该导出。

## 本机复验

在正式仓根目录用安装 PyArrow 24.0.0 的受信 Python 运行。Linux 基础安装会跳过三个需要可选引擎的测试，真实首读前必须在实际运行环境补跑。

```sh
PYTHONPATH=src:extras/management python3 -B -m unittest discover -s extras/management/tests -p test_partition.py -v
PYTHON="$(command -v python3)" ./scripts/check.sh
```

统一入口会把已安装的 PyArrow 包复制到临时解释器内，退出时一起清理。隔离进程仍只挂载专用运行时和固定脚本。核对日志中 `test_real_parquet`、`test_bad_partitions`、`test_isolated_trial_and_delayed_display` 三项均实际执行。只有发现模块成功无法证明隔离进程能使用引擎。
