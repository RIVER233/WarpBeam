# Agent 接入 · Windows 和 Linux

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

使用带 Tk 和 SQLite FTS5 的 Python 3.11–3.13。在运行客户端的系统内安装。
Windows 客户端使用 Windows Python，WSL 内的 DSH 使用 Linux Python。
两个系统各自配置，避免跨系统共享同一个实时数据库。以下命令在源码目录运行。
离线安装从核过摘要的目录执行 `python -m pip install --no-index --find-links . "warpbeam[desktop]==0.4.1"`，Windows 另备 pywin32 和 psutil。

## Windows · PowerShell

```powershell
py -3.12 -m venv "$HOME\.warpbeam-env"
$python = "$HOME\.warpbeam-env\Scripts\python.exe"
& $python -m pip install ".[desktop]"
& $python -m warpbeam.cli --home "$HOME\.warpbeam" gui
```

## Linux · 桌面会话

Ubuntu 可通过 python3-tk 补充 Tk。没有显示服务时使用 [CLI](../reference/access.md)。

```sh
python3 -m venv "$HOME/.warpbeam-env"
"$HOME/.warpbeam-env/bin/python" -m pip install .
"$HOME/.warpbeam-env/bin/warpbeam" --home "$HOME/.warpbeam" gui
```

## 可选的宿主与动态授权

在原有「配置与权限」窗口点「连接宿主」，选取程序、项目和文档。默认不允许转授。可按 ID 筛选，单次最多显示 500 条，筛选时保留已勾选项。选好后核对范围，点击「注册到 Codex」或「复制配置」。转授给 DSH 时同时指定实际 node 和入口脚本。启动器有包装脚本时，请核对真正启动 MCP 的程序。

在「宿主与动态授权」中确认本机服务和并发上限。首次配对可勾选登录自启；已有配对可点「开启登录自启」。关闭面板后仍能访问。点「停止」保留自启，点「移除服务」取消自启并停止代理，两者都不会删除配对。更新程序后可点「检查程序」核对，再重新配对。「刷新」会重新读取配对、子授权和到期状态。暂停、修改范围或撤销后，旧连接停止工作。原有固定时长凭据在「固定授权」中管理。详见[授权流程](../setup.zh-CN.md)。

## 文档解析

在同一 `--home` 下打开 `gui`，选择「文档解析」。支持内置解析、MinerU、Docling Serve 和 Mistral OCR。切换服务后核对地址与模式，按需填写密钥并保存。已有密钥不会回填到输入框。更换地址或服务会清除旧密钥，保存不会上传文件。详见[文件确认与额度](document-quality.md)。

图谱、管理和复核使用 [Agent 配置](library.zh-CN.md)。面板里的 manager 是传统的单次写入申请角色，与 `agent setup --role library` 的整库管理能力不同。

## 固定授权与验收

1. 空库没有可搜索的内容。要使用虚构数据，在首次打开面板前，把最后一条命令的
   `gui` 换成 `demo` 在空目录初始化，然后执行原命令。保留虚拟环境和库的位置。
2. 每个客户端单独授权。选择客户端、Agent 名称和知识域。默认使用 `papers`，演示时改用 `lab`，
   文档 ID 填 `EF-204`。多个 ID 用英文逗号分隔。留空覆盖该域现在和将来的全部文档。
3. 默认 reader 只读 60 分钟，可设 1–1440 分钟。面板签发的 manager
   可提交新增、替换和撤回申请，所有写入都需人工审批。点击「签发并生成配置」并确认范围。
4. 选中已签发的授权后，可执行以下操作：
   - **注册到客户端**：弹窗展示目标配置文件路径与服务名，用户确认后以原子写入方式仅合并单条 `warpbeam_<id>` 记录，不改动原有配置与注释；若检测到符号链接、损坏配置或非标准内联表结构，会中止写入并提示改用手动合并。
   - **检测连接**：直接以本地 stdio 发起真实 MCP `initialize` → `tools/list` 握手（不调用外部模型），验证解释器、包安装、授权有效性与返回工具数。
   - **移除客户端配置**：用户确认后仅删除对应 `warpbeam_<id>` 条目；撤销授权时若检测到默认配置中仍有该条目，也会询问是否同步清理。
   - **复制配置**：随时可用作手动合并的兜底方式。
5. 重载客户端后请 Agent 搜索 EF-204，再调用 `resolve` 核验引用。初始结果应含 42 MPa，限定范围后搜索 EF-2040 应无结果。
6. 在「待审批」刷新并核对完整申请后批准或拒绝。撤销会停止后续请求，过期后重新签发并替换旧条目。

以下是历史宿主验收记录。工具数随版本、授权和启动方式变化，当前连接请按[能力矩阵](../capabilities.zh-CN.md)核对。

| 客户端 | 接入位置 | 自动注册 / 移除 | 历史验证状态 |
| --- | --- | --- | --- |
| [Codex](https://developers.openai.com/codex/mcp/) | `$CODEX_HOME/config.toml` 或 `~/.codex/config.toml` 的 `[mcp_servers.<name>]` | 支持（确认后原子写入，TOML 往返校验） | Windows CLI 0.177.1 在隔离目录识别了新条目；Linux 隔离配置自动注册、探测与撤销清理已验证；待跨平台实机对话调用验收 |
| [Antigravity](https://antigravity.google/docs/cli/mcp/) | `~/.gemini/config/mcp_config.json` 的 `mcpServers` | 支持（确认后原子写入，兼容空文件与保留已有项） | 已在 WSL Antigravity 实机完成自动注册、5 个只读工具发现与对话内 `describe`/`search` 调用验收，并在验收后回滚 |
| DSH | Settings → MCP，添加 `servers` 内的单项到 `config.servers` | 默认手动复制（避免误写多 profile 的 Cordis 状态）；支持显式 JSON 路径 | Linux 0.2.2-rc.2 的 `probeServer` 发现 5 个读工具并确认关闭；待实机完整读写审批流验收 |

## 历史记录 · 0.1.0 Windows 独立安装程序评估

当前 0.4.1 请按本文开头的 PowerShell 步骤安装。Windows 动态配对另需 desktop 依赖。

对于 `0.1.0` 首发，**不建议**额外打包 PyInstaller / Nuitka / MSI 独立安装程序，继续以纯标准库 wheel + PowerShell 虚拟环境脚本为交付形态：

| 方案 | 优点 | 对 WarpBeam 0.1.0 的主要代价 | 结论 |
| --- | --- | --- | --- |
| **Python venv + wheel（当前）** | 零第三方运行时依赖；离线 wheel 可逐字节审计；无杀毒误报与代码签名门槛；跨平台单源维护 | 需本机已装 Python 3.11–3.13（含 Tk 与 FTS5） | **0.1.0 采用** |
| **PyInstaller / Nuitka 单文件或目录包** | 免装 Python | 体积膨胀至 30–60 MB；未签名 EXE 易触发 Windows SmartScreen / Defender 拦截；内置 Python 解释器路径变动增加 MCP 子进程调试成本；破坏现有源码/wheel 逐字节审计链 | 暂不采用 |
| **Briefcase / WiX MSI 安装器** | 标准卸载入口、快捷方式 | 需要 Windows 代码签名证书（持续年度成本）与额外构建管线，且面向开发者首发收益低于维护成本 | 留待 `0.2+` 若出现非开发者用户群再评估 |

## 本机信任边界

面板不开网络端口。配置只包含解释器路径、本机目录和授权编号等启动信息。
为支持重启，明文令牌保存在知识库的 `profiles` 下，POSIX 文件权限为 0600。
Windows 继承目录 ACL，务必使用仅本人可访问的目录。禁止同步、公开或提交该目录。
刷新时面板清理已撤销和过期的凭据，服务仍逐次验证数据库授权。
能执行所有者命令或读取知识库的 Agent 可以绕过工具限制。仅在可信宿主中使用此启动器，
不可信 Agent 需要隔离文件系统及所有者 shell。

安装后可在有显示服务的环境运行 `python -IB scripts/verify_desktop.py`。
脚本用隐藏窗口、临时库和临时客户端配置测试签发、自动注册、连接探测、移除配置、限定检索、撤销、拒绝和批准，不修改真实客户端或调用模型。
