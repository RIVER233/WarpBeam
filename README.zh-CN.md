![WarpBeam](docs/images/warpbeam.svg)

[English](README.md) · [安装与授权](docs/setup.zh-CN.md) · [常见问题](docs/faq.zh-CN.md) · [所有指南](docs/README.md) · [路线图](ROADMAP.md) · [Apache-2.0](LICENSE) · [![自动测试](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam/actions/workflows/check.yml)

# 规范改了，报告里哪些判断需要重审？

实测延迟 **4 ms**，原规范上限 **5 ms**，报告写着「符合要求」。新版把上限改成 **3 ms**。下次打开报告，哪些句子还可以引用？

**WarpBeam 是供 Agent 和复核者使用的本地 SQLite 证据库。** 它把判断关联到特定版次的原文段落（`wb1:`）或独立于切片的正文锚点（`anchor/1`）。资料更新、重解析或撤回后，提交报告中各条判断的引文与级联依赖（`depends_on`）清单，就能查出哪些判断需要重审。

[试跑离线示例](#试跑离线示例) · [接入 MCP](docs/setup.zh-CN.md) · [Glama](https://glama.ai/mcp/servers/RIVER233/WarpBeam) · [Python SDK](docs/reference/sdk.zh-CN.md) · [跨会话记忆](docs/guides/agent-memory.md) · [反馈](https://github.com/RIVER233/WarpBeam/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-dark.zh-CN.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/review.zh-CN.svg">
  <img alt="规范换版影响限值判断，实测记录和异议仍可复核" src="docs/images/review.zh-CN.svg">
</picture>

## 试跑离线示例

[从入库到换版复核](docs/quickstart.zh-CN.md) · [Agent 权限与工具](docs/capabilities.zh-CN.md) · [真实版次与变更影响基准](docs/benchmarks/lifecycle.zh-CN.md) · [RFC 五轮复测](docs/benchmarks/rfc-refresh.zh-CN.md) · [中文论文与 HNSW](docs/benchmarks/csl.zh-CN.md)

在带 SQLite FTS5 的全新 Python 3.11–3.13 环境中，从 PyPI 安装文本核心。核心没有第三方运行时依赖。

```sh
python -m pip install warpbeam==0.4.1
```

**离线安装**　从 [GitHub Releases](https://github.com/RIVER233/WarpBeam/releases) 下载 **0.4.1** 核心 wheel，按同版 `SHA256SUMS` 核对摘要。

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.4.1-py3-none-any.whl
```

安装后运行以下命令。

```sh
warpbeam --version
warpbeam --pretty demo --report
```

查看结果里的 `withdraw_south`。南广场调查撤回后，南广场的判断和两地比较都需要复核，北广场的观测仍然有效。

## 接入 Agent

[Agent 短指南](docs/agent-start.zh-CN.md) · [按项目整理](skills/warpbeam-organize/SKILL.md) · [画图](skills/warpbeam-canvas/SKILL.md) · [复核报告](docs/guides/reports.md)

在客户端查 `tools/list`，用 `search` 找候选、`resolve` 核原文。按需启用 `mcp --continuous` 或 Python 读者接口，支持连续正文分页（`read_continuous`）和跨窗口、独立于切片的正文锚点（`locate_evidence`、`resolve_anchor`），更换切片或检索引擎后锚点仍有效，换版、撤回或重解析时严格失效。已有资料按篇授权用 `agent connect ... --doc ...`。默认 `agent setup` 覆盖整个资料域及未来新增文档。

## 适用范围

在单台可信工作站使用。保护所有者终端和数据库。引文有效不保证结论成立，扫描页和表格可能需要[另行解析](docs/guides/document-quality.md)。快照恢复后须核对后续撤回和裁决。可选管理包 0.9.1 精确依赖核心 0.4.1。

[升级与回退](docs/guides/upgrade-0.3.md) · [支持](SUPPORT.md) · [安全](SECURITY.md) · [架构](docs/reference/architecture.md) · [参与开发](CONTRIBUTING.md)
