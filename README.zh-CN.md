![WarpBeam](docs/images/warpbeam.svg)

[English](README.md) · [安装与授权](docs/setup.zh-CN.md) · [常见问题](docs/faq.zh-CN.md) · [所有指南](docs/README.md) · [Apache-2.0](LICENSE) · [![自动测试](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml)

# 规范改了，报告里哪些判断需要重审？

实测延迟 **4 ms**，原规范上限 **5 ms**，报告写着「符合要求」。新版把上限改成 **3 ms**。下次打开报告，哪些句子还可以引用？

**WarpBeam 是供 Agent 和复核者使用的本地 SQLite 证据库。** 它把判断关联到特定版次的原文。资料更新或撤回后，提交报告中各条判断依赖的引文清单，就能查出哪些判断需要重审。

[试跑离线示例](#试跑离线示例) · [接入 MCP](docs/setup.zh-CN.md) · [Glama](https://glama.ai/mcp/servers/RIVER233/WarpBeam) · [Python SDK](docs/reference/sdk.zh-CN.md) · [跨会话记忆](docs/guides/agent-memory.md) · [反馈](https://github.com/RIVER233/WarpBeam/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-dark.zh-CN.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/review.zh-CN.svg">
  <img alt="规范换版影响限值判断，实测记录和异议仍可复核" src="docs/images/review.zh-CN.svg">
</picture>

**旧上限和合规判断需要重审。** 实测值仍然能回到原句，审阅者「只测了一次」的异议也保留了出处。引文状态只反映来源是否仍然有效，计算和适用条件仍需单独核对。

[完整换版示例](examples/agent_memory.py) · [跨宿主复核](examples/portable_asset.py) · [论文换版](examples/evidence.py)

## 试跑离线示例

[从入库到换版复核](docs/quickstart.zh-CN.md) · [Agent 权限与工具](docs/capabilities.zh-CN.md) · [0.3.0 RFC 实测](docs/benchmarks/0.3.0.md)

正式版 wheel 可运行下方示例。文档列表分页和 `agent capabilities` 需安装当前主分支源码。

从 [GitHub Releases](https://github.com/RIVER233/WarpBeam/releases) 下载 **0.3.0** 核心 wheel，按同版 `SHA256SUMS` 核对摘要。在带 SQLite FTS5 的全新 Python 3.11–3.13 环境中运行。文本核心没有第三方运行时依赖，示例使用临时资料库。

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.3.0-py3-none-any.whl
warpbeam --version
warpbeam --pretty demo --report
```

查看结果里的 `withdraw_south`。南广场调查撤回后，南广场的判断和两地比较都需要复核，北广场的观测仍然有效。

## 接入 Agent

用 `warpbeam agent guide` 查看所有者命令。[选择读者授权](docs/setup.zh-CN.md#agent-部署)，让客户端按返回的 stdio 命令启动。已有资料库按篇分享用 `agent connect ... --doc ...`。默认 `agent setup` 读者可查看整个资料域，包括以后加入的文档。

1. 先查 `tools/list`。用 `search` 找候选段落，`resolve` 回读原文，`read` 补上下文，保存返回的 `wb1:` 引用。
2. 随报告保存判断编号和所需引文。连接提供 `audit_report` 时，检查[结构化状态和复核清单](docs/guides/reports.md)。重新核对受影响的证据，禁止静默替换为新版。
3. 入库单独使用可信的 [imports 连接](docs/guides/library.zh-CN.md#按项目整理)。每个资料域使用一个逻辑收件箱。先预览，移动需单独确认，发布需逐项批准计划。

## 适用范围

- **单台可信工作站。** MCP 授权约束服务返回的内容。所有者终端和数据库文件需要单独保护。每个目标客户端都要实际调用验证。见[支持范围](SUPPORT.md)和[安全边界](SECURITY.md)。
- **已索引的证据。** 检索可能漏项。扫描页、表格和参考文献可能需要查阅原件或使用[可选解析](docs/guides/document-quality.md)。已复核的关系与[图谱视图](skills/warpbeam-canvas/SKILL.md)可辅助回查来源。
- **恢复。** 原生备份保留创建快照时的状态。重新开放前须核清此后的撤回和裁决。可选管理包 0.8.0 精确依赖核心 0.3.0。见[升级与回退](docs/guides/upgrade-0.3.md)。

[整理资料](skills/warpbeam-organize/SKILL.md) · [历史实测](docs/reference/systems.zh-CN.md) · [检索实验](docs/benchmarks/retrieval.md) · [架构取舍](docs/reference/architecture.md) · [参与开发](CONTRIBUTING.md)
