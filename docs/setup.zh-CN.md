# 安装、授权与首次入库

[下载 RC2 与 SHA256SUMS](https://github.com/RIVER233/WarpBeam-MCP/releases/tag/v0.2.0rc2)。离线安装文本核心时，先核对 wheel 摘要，激活独立的 Python 3.11–3.13 环境，然后运行 `python -m pip install --no-index --no-deps ./warpbeam-0.2.0rc2-py3-none-any.whl`。

[常见问题](faq.zh-CN.md) · [跨会话记忆](guides/agent-memory.md) · [Python 示例](../examples/agent_memory.py)

[返回首页](../README.zh-CN.md) · [English](setup.md)

## Agent 部署

> 请从 https://github.com/RIVER233/WarpBeam-MCP 安装 WarpBeam，使用独立的 Python 环境，在仓库外建私有资料库。先为当前客户端配置只读权限，列出可用工具，用 list_documents 验证连接。不要上传资料或启用付费解析。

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
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

**Windows PowerShell**

```powershell
git clone https://github.com/RIVER233/WarpBeam-MCP.git
Set-Location WarpBeam-MCP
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
