# WarpBeam MCP

[English](README.md) · [文档索引](docs/index.md) · [安全边界](SECURITY.md) · [Apache-2.0](LICENSE)

[![自动测试](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml)

**让多个 Agent 共享本地资料库，每条引用都能回到对应版本的原文。** WarpBeam 用 SQLite 保存资料、版本和证据，通过同一个 MCP 服务按授权开放工具。对话、画图和撰写报告由你正在用的客户端完成。

> “画出这几篇论文的关系，待核实的边用虚线。展开中间那个节点，再把第二条边对应的原文给我看。”

Agent 调用 `evidence_paths`，传入 `canvas: true`，用返回的节点和连线在对话里画图，再用 `resolve` 追溯引用。新论文还没有已审关系时，Agent 可以用 `preview_relations` 核对候选关系的逐字引文。**引文匹配不代表推断成立。** 原文改版后，旧引用会提示失效，避免悄悄换成新版内容。

## 直接让 Agent 部署

> 请从 https://github.com/RIVER233/WarpBeam-MCP 安装 WarpBeam，使用独立的 Python 环境，在仓库外建私有资料库。先为当前客户端配置只读权限，列出可用工具，用 list_documents 验证连接。不要上传资料或启用付费解析。

负责部署的 Agent 需要可信的本地命令执行权限。只能调用 MCP 的客户端，首次接入需要由可信宿主完成。

## 本地试用

准备 Git 和带 SQLite FTS5 的 Python 3.11–3.13，先激活独立虚拟环境。下面从 `main` 安装预览版。`[pdf]` 用于读取 PDF 文字层，纯文本可改用 `python -m pip install .`，无需第三方运行时依赖。

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python -m pip install ".[pdf]"
warpbeam agent guide
warpbeam --home "$HOME/warpbeam-data" agent setup trial --role reader
```

部署时会实际启动 MCP 探测连接，返回 `profile`、`tools` 和 `stdio`。把 `stdio.command` 与 `stdio.args` 注册到客户端，重新加载后调用 `list_documents`。新库列表为空是正常结果。请保留该虚拟环境。

**接入 Codex** 时，可用下方命令替换上面的最后一行。它会写入指定的配置文件，请先核对你的 Codex 配置路径。

```sh
warpbeam --home "$HOME/warpbeam-data" agent setup codex --role reader --codex-config "$HOME/.codex/config.toml"
```

**接入 DSH** 时，沿用同一个 `--home`，单独执行 `agent setup dsh --role reader`。用返回的 ID 执行 `agent dsh-patch PROFILE`，在 DSH 应用补丁后实际查一次。若只允许看一篇论文，请改用 `agent connect dsh --domain papers --doc DOC_ID --graph`，避免授予整个资料域的权限。

## 按客户端分配权限

| 部署角色 | 可用能力 |
| --- | --- |
| `reader`（默认） | 检索、阅读、追溯资料域内的证据，包含以后加入的资料 |
| `imports` | 额外允许扫描指定目录、暂存改动、发布已复核的资料 |
| `library` | 还可检查完整性、降低解析额度、管理**覆盖所有资料域的整库快照** |

首次入库可给另一个可信客户端执行 `agent setup intake --role imports`。把一份文本放入返回的 `folder`，让它扫描、暂存并展示变更。确认具体方案后再调用 `library_publish`，随后切回只读客户端检索。

- **授权**　默认资料域为 `papers`，授权默认一小时有效。相同参数重复部署复用有效授权，`--rotate` 用于换发，`agent disconnect PROFILE` 用于撤销。只有显式启用 `--role library --delegate-readers` 的管理端才能通过 MCP 转授单篇只读权限，接收方不能再转授。
- **解析**　首次部署新库时 MinerU 任务和页数上限均为零。申请付费解析前，先用 `quota status` 检查额度并核对已有成果。详见 [PDF、OCR 与外部解析](docs/document-quality.md)。
- **迁移**　沿用同一个 `--home`，执行 `agent health`、`vault backup NEW_DIRECTORY` 和 `vault verify BACKUP`。用 `warpbeam --home NEW_HOME agent setup trial --restore BACKUP` 恢复到新位置。快照与原库同样敏感。

**权限边界**　能执行所有者命令或直接访问数据库的进程可以绕过 MCP 授权。不可信客户端需要操作系统级隔离。请勿将密钥、资料和快照提交到 Git。

[论文工具](docs/mcp-paper-schema.md) · [对话内画图](docs/canvas.zh-CN.md) · [可选的本地工作台](docs/library.zh-CN.md) · [Python SDK](docs/sdk.zh-CN.md) · [支持范围](SUPPORT.md) · [变更记录](CHANGELOG.md)
