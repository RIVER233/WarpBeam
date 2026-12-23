# 安装、授权与首次入库

[下载 v0.2.0 与 SHA256SUMS](https://github.com/RIVER233/WarpBeam/releases/tag/v0.2.0)。离线安装文本核心时，先核对 wheel 摘要，激活独立的 Python 3.11–3.13 环境，然后运行 `python -m pip install --no-index --no-deps ./warpbeam-0.2.0-py3-none-any.whl`。

[常见问题](faq.zh-CN.md) · [跨会话记忆](guides/agent-memory.md) · [Python 示例](../examples/agent_memory.py)

[返回首页](../README.zh-CN.md) · [English](setup.md)

## 可选的本机只读配对（开发版）

已发布的 0.2.0 轮包不含此命令。使用包含本改动的安装版本。在可信的所有者终端执行，先将库路径、项目名和文档 ID 替换为自己的值。日常固定时长的 `agent connect` 和 `agent setup` 不变。

```sh
warpbeam --home LIB agent pair Codex --project lab --domain papers --doc A --doc B --days 30 --delegate-to DSH
warpbeam --home LIB agent pairs
warpbeam --home LIB agent pair-config ID --target Codex
```

将 ID 替换成配对返回的 id。第一次将返回的 stdio 启动参数交给可信宿主，或将 pair-config 返回的 toml 字段合并到 Codex 配置。DSH 自己作为配对方时使用 `--target DSH` 获取补丁。命令不改写宿主配置。不要将凭据粘入对话。

- 只允许清单中的 1–128 个文档 ID，涵盖这些 ID 的新版，不自动包含其他文档。配对最长 30 天，连续 7 天无实际使用需重新配对。进程内凭据最长 10 分钟，有请求且剩余不超过 2 分钟时换发。仅启动、列工具或 ping 不延长空闲期限。
- 不需要转授时去掉 `--delegate-to DSH`。开启后可让 Codex 用 `library_grant_reader` 为 DSH 签发单篇、最长 900 秒的一跳只读 profile。用 `agent dsh-patch PROFILE` 导出该临时启动配置，任务完成后调用 `library_revoke_reader`。配置交接须经可信启动器，接收方名称只限制签发标签。
- 修改清单先运行 `agent rescope ID --doc A --doc C`，核对新增、移除和受影响的会话，再在同一命令后加 `--confirm DIGEST`。清单是完整替换。版次或授权状态改变后重新预览。变更不会延长有效期。
- 使用 `agent pause ID` 暂停、`agent resume ID` 恢复、`agent unpair ID` 永久解除。暂停或变更清单会撤销子授权和存量连接的访问权限。恢复后重连，原子授权保持失效。若显示 cleanup_pending，请在原所有者环境再次解除以清理本机凭据。备份恢复不继承配对。

**边界**　只适用于可信本机宿主。Windows 需要 pywin32 提供的 win32cred，缺失时拒绝配对。Ubuntu 将配对秘密放在所有者私有的 `~/.warpbeam-pairs` 文件中，目录 0700、文件 0600，属于明文，需保护账户及备份。项目和宿主名称用于管理，不能证明调用进程身份。拥有同一账户任意命令执行能力的进程可能使用这些权限。不可信 Agent 需独立系统账户或沙箱，不能访问启动器、配对目录、库和所有者 CLI。配对不开放管理、上传、付费或审阅能力。

## Agent 部署

> 请从 https://github.com/RIVER233/WarpBeam 安装 WarpBeam，使用独立的 Python 环境，在仓库外建私有资料库。先为当前客户端配置只读权限，列出可用工具，用 list_documents 验证连接。不要上传资料或启用付费解析。

负责部署的 Agent 需要可信的本地命令执行权限。只能调用 MCP 的客户端，首次接入需要由可信宿主完成。

**部署 Agent 的完成条件**

1. 确认可用的 Python、客户端和私有库目录。先检查现有安装，保留已有配置和资料。已安装时先运行 `warpbeam agent guide` 获取 JSON 操作清单。
2. 选用最小授权。下面的试用命令只适合新库或允许查看整个 papers 域的读者。分享指定文档请使用下方受限配置。不要自动上传、付费、发布、开通笔记写入或修改客户端设置。
3. 运行 `doctor`，检查 `ok` 为 true。部署后使用实际返回的配置编号执行 `agent check`，再从目标客户端调用工具。若只能探测本地服务，交接时注明客户端尚未验证。
4. 报告版本、授权范围、到期时间、工具与验证结果。配置只在本机交付。对外隐藏凭据、路径与资料内容。

## 选择安装方式

以下命令从公开 main 安装文本预览版。准备 Git 和带 SQLite FTS5 的 Python 3.11–3.13。需要固定环境时在安装前检出已核对的提交。可在本地打开 `docs/index.html` 生成不同平台的安装命令。

**Linux、macOS 或 WSL**

```sh
git clone https://github.com/RIVER233/WarpBeam.git
cd WarpBeam
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

**Windows PowerShell**

```powershell
git clone https://github.com/RIVER233/WarpBeam.git
Set-Location WarpBeam
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install .
```

本地 PDF 文字层用 `python -m pip install ".[pdf]"`。断网环境请在含可信 wheel 和全部依赖的目录执行 `python -m pip install --no-index --pre --find-links . warpbeam`。在源码目录可用 `python -B examples/agent_memory.py` 验证临时库，正常结果含 `needs_review`，因为例子主动修改了一份规范。

## 创建并检查私有库

```sh
warpbeam agent guide
warpbeam --home "$HOME/warpbeam-data" doctor
warpbeam --home "$HOME/warpbeam-data" agent setup trial --role reader
```

部署时会实际启动 MCP 探测连接，返回 `profile`、`tools` 和 `stdio`。把 `stdio.command` 与 `stdio.args` 注册到客户端，重新加载后调用 `list_documents`。新库列表为空是正常结果。请保留该虚拟环境。

已有资料库只授权两篇文档时，用下面的 connect **替换**上面的 setup。将文档编号和 PROFILE 分别替换成实际值。检查时沿用相同的库目录。若要跨会话保存判断，见[笔记本权限与参数](guides/agent-memory.md)。

```sh
warpbeam --home "$HOME/warpbeam-data" agent connect analyst --domain papers --doc DOC_A --doc DOC_B --graph
warpbeam --home "$HOME/warpbeam-data" agent check PROFILE
```

**接入 Codex** 时，可用下方命令替换上面的最后一行。它会写入指定的配置文件，请先核对你的 Codex 配置路径。

```sh
warpbeam --home "$HOME/warpbeam-data" agent setup codex --role reader --codex-config "$HOME/.codex/config.toml"
```

**接入 DSH** 时，沿用同一个 `--home`，单独执行 `agent setup dsh --role reader`。用返回的 ID 执行 `agent dsh-patch PROFILE`，在 DSH 应用补丁后实际查一次。若只允许看一篇论文，请改用 `agent connect dsh --domain papers --doc DOC_ID --graph`，避免授予整个资料域的权限。

## 从候选关系到可复查的引文

1. 让只读 Agent 用 `expand_search`、`investigate_evidence` 找原段，再用 `resolve` 核对。
2. 给需要提交发现的 Agent 单独执行 `agent setup analyst --suggest`。它可通过 `propose_finding` 提交带原句的候选关系。
3. 仅为可信复核方执行 `agent setup curator --role reviewer`。该角色不能导入、备份或恢复资料。先用 `library_findings` 查待审项，核实两端原文，明确确认编号与决定后再调用 `library_review`。旧授权不会自动获得审批权。
4. 让读者重新画图。资料改版后，用 `audit_evidence` 检查引文，`audit_report` 找出受影响的结论，`compare_edition` 对比已固定的版次。

[完整工作流](guides/library.zh-CN.md)包含工具参数和旧版迁移说明。

## 按客户端分配权限

| 部署角色 | 可用能力 |
| --- | --- |
| `reader`（默认） | 检索、阅读、追溯资料域内的证据，包含以后加入的资料 |
| `reviewer` | 阅读全域并复核其他 Agent 的关系提案 |
| `imports` | 额外允许扫描指定目录、暂存改动、发布已复核的资料 |
| `library` | 还可检查完整性、降低解析额度、管理**覆盖所有资料域的整库快照** |

首次入库可给另一个可信客户端执行 `agent setup intake --role imports`。把一份文本放入返回的 `folder`，让它扫描、暂存并展示变更。确认具体方案后再调用 `library_publish`，随后切回只读客户端检索。

- **授权**　默认资料域为 `papers`，授权默认一小时有效。相同参数重复部署复用有效授权，`--rotate` 用于换发，`agent disconnect PROFILE` 用于撤销。只有显式启用 `--role library --delegate-readers` 的管理端才能通过 MCP 转授单篇只读权限，接收方不能再转授。
- **解析**　首次部署新库时 MinerU 任务和页数上限均为零。申请付费解析前，先用 `quota status` 检查额度并核对已有成果。详见 [PDF、OCR 与外部解析](guides/document-quality.md)。
- **迁移**　沿用同一个 `--home`，执行 `agent health`、`vault backup NEW_DIRECTORY` 和 `vault verify BACKUP`。用 `warpbeam --home NEW_HOME agent setup trial --restore BACKUP` 恢复到新位置。快照与原库同样敏感。

**权限边界**　能执行所有者命令或直接访问数据库的进程可以绕过 MCP 授权。不可信客户端需要操作系统级隔离。请勿将密钥、资料和快照提交到 Git。

[论文工具](guides/library.md#paper-tools-and-permissions) · [对话内画图](guides/canvas.zh-CN.md) · [配置与权限入口](guides/desktop.md) · [Python SDK](reference/sdk.zh-CN.md) · [支持范围](../SUPPORT.md) · [变更记录](../CHANGELOG.md)
