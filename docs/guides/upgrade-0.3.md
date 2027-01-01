# WarpBeam 0.4.1 · Upgrade and rollback / 升级与回退

Keep the previous installation and its data offline and unchanged. Verify the exact wheel digests, especially when replacing an earlier local build with the same version number. Use a new environment and a fresh restore on each OS. The optional 0.9.1 management wheel requires exactly 0.4.1. Keep previous development packages and catalogs as a separate pair. Never open an upgraded database with the older program.

早期本地构建可能使用相同版本号。先核对发布文件摘要。以下命令以激活后的独立环境为例。把大写路径替换为对应系统的本地目录。Windows 和 Linux 分开建库、建环境和测试。保留原环境与完整备份，直到验收结束。

## 1. Freeze and back up / 冻结与备份

Pause writers, clients and any paired broker. Record interpreter paths, version, grants, service settings and current decision checkpoints. Back up client configuration, private catalog, original files and separate decision records independently of the Vault. Use new private destinations.

先用原环境核对版本。停写并退出所有客户端。如 0.3.0 或旧开发安装注册过登录服务，先记录状态，再用**原解释器**对该资料库执行 `warpbeam --home OLD service disable`。正式 0.2.0 没有这项服务命令。停写期间另存管理目录、独立裁决和水位、原位文件、解析设置及客户端配置。目录和备份可能含敏感内容，不放入仓库或发布包。

```sh
warpbeam --version
warpbeam --home OLD vault backup BEFORE
warpbeam --home OLD vault verify BEFORE
```

核对备份清单并在独立位置固定摘要。确认原环境、旧安装包和恢复材料都可用。缺件、摘要异常或裁决不完整时停止切换。保留旧管理包的实际安装文件及源码提交号，历史开发包和公开包可能显示同一核心版本号。

## 2. Prepare a fresh environment / 新环境验收

Verify SHA256SUMS against the trusted local handoff. Install from the unpacked release directory. The second install is optional. Desktop, PDF, OCR and partition engines need their own dependencies. Run the following only on a new trial home.

核对本地交付清单后，在全新 Python 3.11–3.13 环境用解压目录中的 wheel 安装。第二行仅供管理端。Windows 登录服务另需 pywin32 和 psutil，PDF 可选依赖按 ci-pdf.lock 准备。基础包不会安装模型或服务。

```sh
python -m pip install --no-index ./warpbeam-0.4.1-py3-none-any.whl
python -m pip install --no-index --find-links . ./warpbeam_management-0.9.1-py3-none-any.whl
python -m pip check
warpbeam --version
warpbeam --home TRIAL vault verify BEFORE
warpbeam --home TRIAL vault restore BEFORE
warpbeam --home TRIAL doctor
```

Use the new copy only for an isolated trial. Verify source revisions, citation identity, document limits, revocation and current notebook decisions. Restore creates no active grant. Reconnect clients only after the owner approves.

原生 Vault 恢复到备份时点。不得依据旧快照自动重开笔记。管理包可核验由核心 0.2.0、0.3.0rc1、0.3.0rc2、0.3.0、0.3.1、0.3.2、0.4.0 或 0.4.1 生成的 `recovery/1`，仍须使用原 pin。按管理包 RECOVERY.md 核对当前文档及笔记裁决。缺失旧撤回序列时保持待核，不推测空序列。隔离检查通过不代表服务已开放。管理目录原绑定依赖文件身份，换路径或副本后须重新核对身份与授权。不要直接改绑定表。

仅在获准切换后重新签发最小权限、更新客户端命令、重新配对并按需启用登录服务。验证允许和拒绝两类查询、旧授权失效、关窗后的可用性和停启。实际重新登录及重启后的检查需另行记录。

## 3. Roll back / 回退

Stop the trial installation and preserve changes made after the backup separately. If new writes, withdrawals or approvals exist, reconcile them before reopening. Restore BEFORE with the prior interpreter into a new directory. Do not copy the upgraded database or reuse tokens, service definitions or old approvals.

回退触发条件包括引用异常、权限边界异常、恢复验证失败或关键客户端不能工作。先停客户端和试用服务，隔离候选数据并保存新增记录。回到原解释器和原先配套的管理包，在新的空目标路径上执行以下步骤。

```sh
warpbeam --version
warpbeam --home ROLLBACK vault verify BEFORE
warpbeam --home ROLLBACK vault restore BEFORE
warpbeam --home ROLLBACK doctor
```

逐项核对先前引用、未受影响文档、独立裁决和客户端路径。备份之后的新增数据不会自动回流。尤其是撤权、笔记撤回或更正尚未核清时，保持离线，禁止按旧授权重开。按需重新授权。保留试用副本直至所有差异处理完毕。

## 4. Synthetic rehearsal / 合成演练

离线包内有五个旧版核心 wheel。恢复 0.4.0 时使用原管理包 0.9.0。恢复 0.3.2 时使用原管理包 0.8.2，恢复 0.3.1 时使用原管理包 0.8.1，恢复 0.3.0 时使用原管理包 0.8.0。按原版本选择对应命令。演练只使用临时库，不替换现有资料。

From the unpacked bundle, use Python with pip supporting `--python`. Use the matching published rollback wheel for your previous core. Pair core 0.4.0 with management 0.9.0, core 0.3.2 with management 0.8.2, core 0.3.1 with management 0.8.1, or core 0.3.0 with management 0.8.0 when rolling back. Each command creates temporary environments and synthetic data only. It checks the pinned old artifact, fresh grants, stable references, revisions, withdrawal and rollback to an unchanged backup. It never migrates a real home.

```sh
python -IB verify_transition.py rollback/warpbeam-0.4.0-py3-none-any.whl warpbeam-0.4.1-py3-none-any.whl
python -IB verify_transition.py rollback/warpbeam-0.3.2-py3-none-any.whl warpbeam-0.4.1-py3-none-any.whl
python -IB verify_transition.py rollback/warpbeam-0.3.1-py3-none-any.whl warpbeam-0.4.1-py3-none-any.whl
python -IB verify_transition.py rollback/warpbeam-0.3.0-py3-none-any.whl warpbeam-0.4.1-py3-none-any.whl
python -IB verify_transition.py rollback/warpbeam-0.2.0-py3-none-any.whl warpbeam-0.4.1-py3-none-any.whl
```
