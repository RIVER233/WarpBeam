# 安装、授权与首次入库

[常见问题](faq.zh-CN.md) · [跨会话记忆](guides/agent-memory.md) · [Python 示例](../examples/agent_memory.py)

[返回首页](../README.zh-CN.md) · [English](setup.md)

## 安装 0.3.0

准备带 SQLite FTS5 的全新 Python 3.11–3.13 环境。从 [GitHub Releases](https://github.com/RIVER233/WarpBeam/releases) 或可信离线包取得 **0.3.0** 核心 wheel 和同版 `SHA256SUMS`，先核对摘要。早期本地构建可能使用相同版本号。已有资料库先按[升级与回退](guides/upgrade-0.3.md)验证副本。

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.3.0-py3-none-any.whl
warpbeam --version
```

版本不符时停止。需要 PDF 文字层时，将 `ci-pdf.lock` 指定的依赖放在同一目录，再运行 `python -m pip install --no-index --find-links . "warpbeam[pdf]==0.3.0"`。固定授权的文本读者无需安装桌面依赖或管理包。

## Agent 部署

[首次引用](quickstart.zh-CN.md) · [权限矩阵与分页示例](capabilities.zh-CN.md)

当前主分支可用 `warpbeam --home LIB agent capabilities PROFILE` 查看本地启动配置支持的任务。MCP 客户端直接查 `tools/list`，仅在工具声明 `offset` 和 `listing_id` 时使用分页。已发布的 0.3.0 wheel 尚无此命令和分页参数。

> 确认使用已核验的 0.3.0，先说明访问范围，再创建只读连接。按返回的配置启动客户端，检查工具并回读一条获准引文。未经授权不要导入、上传或修改宿主配置。

负责部署的 Agent 需要可信的本地命令执行权限。只能调用 MCP 的客户端，首次接入需要由可信宿主完成。

**部署 Agent 的完成条件**

1. 确认可用的 Python、客户端和私有库目录。先检查现有安装，保留已有配置和资料。已安装时先运行 `warpbeam agent guide` 获取 JSON 操作清单。
2. 选用最小授权。下面的试用命令只适合新库或允许查看整个 papers 域的读者。分享指定文档请使用下方受限配置。不要自动上传、付费、发布、开通笔记写入或修改客户端设置。
3. 运行 `doctor`，检查 `ok` 为 true。部署后使用实际返回的配置编号执行 `agent check`，再从目标客户端调用工具。若只能探测本地服务，交接时注明客户端尚未验证。
4. 报告版本、授权范围、到期时间、工具与验证结果。配置只在本机交付。对外隐藏凭据、路径与资料内容。

## 创建并检查私有库

下面的试用命令仅适用于新库或已批准的全域访问。只授权指定文档时，跳过试用配置，直接用下一组命令。

```sh
warpbeam agent guide
warpbeam --home "$HOME/warpbeam-data" doctor
warpbeam --home "$HOME/warpbeam-data" agent setup trial --role reader
```

用返回的配置编号执行 `warpbeam --home "$HOME/warpbeam-data" agent check PROFILE`。将 `stdio.command` 与 `stdio.args` 原样注册到获准的客户端。重载后查 `tools/list`，再调 `list_documents`。新库返回空列表属正常。

已有资料库只授权两篇文档时，用下面的 connect **替换**上面的 setup。将文档编号和 PROFILE 分别替换成实际值。检查时沿用相同的库目录。若要跨会话保存判断，见[笔记本权限与参数](guides/agent-memory.md)。

```sh
warpbeam --home "$HOME/warpbeam-data" agent connect analyst --domain papers --doc DOC_A --doc DOC_B
warpbeam --home "$HOME/warpbeam-data" agent check PROFILE
```

**接入 Codex** 时，只有明确授权整个 `papers` 域才可用下方命令替换 `agent setup trial`。它会修改指定的配置文件。限篇授权直接注册 `connect` 返回的 `stdio`，保留 `agent check`。

```sh
warpbeam --home "$HOME/warpbeam-data" agent setup codex --role reader --codex-config "$HOME/.codex/config.toml"
```

**接入 DSH** 时，沿用同一个 `--home`，单独执行 `agent setup dsh --role reader`。用返回的 ID 执行 `agent dsh-patch PROFILE`，在 DSH 应用补丁后实际查一次。若只允许看一篇论文，请改用 `agent connect dsh --domain papers --doc DOC_ID`，避免授予整个资料域的权限。

新建普通读者提供 `describe`、`search`、`resolve`、`read`、`list_documents` 和 `audit_report`。需要图谱或扩展证据工具时，给 `setup` 或 `connect` 加 `--graph`。复用旧图谱配置时保留原工具。`list_documents` 默认返回 20 项，最多 50 项，`count` 只统计本次返回。

## 按客户端分配权限

| 部署角色 | 可用能力 |
| --- | --- |
| `reader`（默认） | 检索、阅读、追溯资料域内的证据，包含以后加入的资料 |
| `reviewer` | 阅读全域并复核其他 Agent 的关系提案 |
| `imports` | 额外允许扫描指定目录、暂存改动、发布已复核的资料 |
| `library` | 还可检查完整性、降低解析额度、管理**覆盖所有资料域的整库快照** |

首次入库时，为另一个可信客户端执行 `warpbeam --home "$HOME/warpbeam-data" agent setup intake --role imports`。每个资料域使用一个收件箱。先用 `library_scan` 预览返回的目录，再[选择暂存](guides/library.zh-CN.md#大目录和混合资料)。逐项确认计划后发布，切回读者检索并回读。

- **授权**　默认资料域为 `papers`，默认一小时有效。相同参数重复部署复用有效授权。遇到 `profile_inactive` 先核对范围，再给原命令加 `--rotate` 换发。用 `agent disconnect PROFILE` 撤销。只有显式启用 `--role library --delegate-readers` 的管理端才能通过 MCP 转授单篇只读权限，接收方不能再转授。
- **解析**　首次部署新库时 MinerU 任务和页数上限均为零。申请付费解析前，先用 `quota status` 检查额度并核对已有成果。详见 [PDF、OCR 与外部解析](guides/document-quality.md)。
- **迁移**　沿用同一个 `--home`，执行 `agent health`、`vault backup NEW_DIRECTORY` 和 `vault verify BACKUP`。用 `warpbeam --home NEW_HOME agent setup trial --restore BACKUP` 恢复到新位置。快照与原库同样敏感。

**权限边界**　能执行所有者命令或直接访问数据库的进程可以绕过 MCP 授权。不可信客户端需要操作系统级隔离。请勿将密钥、资料和快照提交到 Git。

[论文工具](guides/library.md#paper-tools-and-permissions) · [对话内画图](guides/canvas.zh-CN.md) · [配置与权限入口](guides/desktop.md) · [Python SDK](reference/sdk.zh-CN.md) · [支持范围](../SUPPORT.md) · [变更记录](../CHANGELOG.md)

## 从候选关系到可复查的引文

1. 先看 `tools/list`。让只读 Agent 用 `search` 定位、`resolve` 回读。证据不足时[按缺口选工具](guides/projection.zh-CN.md#按证据缺口选工具)补查，逐步核对关系两端的原文。
2. 给需要提交发现的 Agent 单独执行 `agent setup analyst --suggest`。它可通过 `propose_finding` 提交带原句的候选关系。
3. 仅为可信复核方执行 `agent setup curator --role reviewer`。该角色不能导入、备份或恢复资料。先用 `library_findings` 查待审项，核实两端原文，明确确认编号与决定后再调用 `library_review`。旧授权不会自动获得审批权。
4. 让带 `--graph` 的读者重新画图。资料改版后，用 `audit_evidence` 检查引文，`audit_report` 找出受影响的结论，`compare_edition` 对比已固定的版次。

[完整工作流](guides/library.zh-CN.md)包含工具参数和旧版迁移说明。

## 可选的宿主配对与登录服务

Windows 在 0.3.0 源码目录执行 `python -m pip install ".[desktop]"`，运行 `warpbeam --home LIB gui`。动态配对提供搜索、读段和引用核对。按页回读和批量检索需启用相应工具的固定授权。Agent 以当前连接的 `tools/list` 为准。见[桌面配置](guides/desktop.md)。

1. 点击「连接宿主」，核对实际启动 MCP 的程序，选择项目标识、知识域和文档。使用 Node 的 DSH 必须同时选择 node 和入口脚本。转授默认关闭。确需转授时再核对接收程序与脚本。
2. 确认后选择「注册到 Codex」或「复制配置」。重载宿主。首次配对时核对「登录时启动」。确认后代理独立运行，关闭窗口不影响访问。已有配对可在面板点「开启登录自启」。未勾选时只启动本次后台服务。
3. 只读范围限定为 1–128 个文档 ID，涵盖这些文档的新版本。配对最长 30 天，连续 7 天未使用需重新配对。十分钟短期凭据按需换发。暂停和修改范围都会中止现有访问并撤销子授权。恢复后请重连。撤销配对后请一并移除宿主端的旧配置。
4. 授权过的主宿主可调用 `library_grant_reader` 向指定接收程序转授单篇只读权限，最长 15 分钟。使用 `agent dsh-patch PROFILE` 导出临时子配置。任务结束调用 `library_revoke_reader`。接收方不能继续转授或扩大范围。

### 管理后台代理

Windows 需要安装 desktop 可选依赖，使用当前账户的任务计划程序。WSL 需要可用的用户级 systemd，先运行 `systemctl --user is-system-running` 检查环境。自启发生在对应 Linux 用户管理器启动时；仅登录 Windows 不保证唤起 WSL，关闭发行版后服务也会停止。请将虚拟环境、程序和库保存在受信的稳定路径，不要在临时目录长期部署。

```sh
warpbeam --home LIB service enable --capacity 32
warpbeam --home LIB service status
warpbeam --home LIB service restart
```

- `enable` 先启动并检查健康状态，再允许登录时启动。`start` 仅启动，不新增登录触发器。`stop` 停止本次运行，保留自启设置。`disable` 停止并移除服务，保留配对和资料。要撤销权限，请单独解除配对。
- 容量按资料库独立配置，默认 32，范围 1–256。满载时拒绝新增会话，管理检查另有保留名额。调整上限需先移除服务再重新启用，现有连接会中断。
- 初次部署可给 `agent setup NAME` 添加 `--enable-service`。它保留原有固定授权语义，动态配对仍需单独确认。若返回 service.error，已完成的客户端配置仍保留。
- 管理器不可用时可在单独终端手动执行 `warpbeam --home LIB broker`。迁移库或更换 Python 环境前，请先从原环境停用旧服务。系统中同名配置不匹配时拒绝接管。

命令行示例中的 CODEX_EXE、NODE_EXE 和 DSH_JS 是本机程序及入口脚本的绝对路径。无需转授时去掉最后三个选项。

```sh
warpbeam --home LIB agent pair Codex --project lab --domain papers --doc A --doc B --host-exe CODEX_EXE --delegate-to DSH --delegate-exe NODE_EXE --delegate-script DSH_JS
warpbeam --home LIB agent pairs
warpbeam --home LIB agent pair-config ID --target Codex
```

以 `agent rescope ID --doc A --doc C` 预览完整替换，确认后追加 `--confirm DIGEST`。另有 `agent pause ID`、`agent resume ID`、`agent unpair ID`。如显示 cleanup_pending，请在原账户重试解除。备份不继承配对。

**信任边界**　Linux 用本机 Unix socket，Windows 用命名管道。代理依据操作系统报告的进程、账户、程序路径和文件摘要核对启动方。更新程序后请重新配对。相同程序的不同项目或不同会话仍属同一程序身份。不要让不可信代理访问所有者终端、数据库、启动器或凭据。Windows 使用系统凭据库，Ubuntu 使用所有者私有的明文文件 `~/.warpbeam-pairs`。旧配对不自动升级，显式 `--trust-local` 仅供完全可信的旧环境使用，跳过程序身份验证。详见[安全边界](../SECURITY.md)。
