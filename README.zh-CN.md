# WarpBeam MCP

[English](README.md) · [安装与授权](docs/setup.zh-CN.md) · [数据库实验](docs/systems.zh-CN.md) · [文档](docs/index.md) · [Apache-2.0](LICENSE) · [![自动测试](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml)

**为 AI Agent、研究者和现有知识系统提供可追溯的本地证据库。**

WarpBeam 把主张关联到具体版次、原文段落和逐字引文。论文换版、文件离线或有人提出异议后，下一位 Agent 可以重新核对依据，找出需要复审的结论，同时保留不同解释。

你可以把它独立用作轻量知识库，也可以继续使用已有的搜索引擎、知识图谱和文件管理软件，由 WarpBeam 提供引用、授权、审阅历史和依赖追踪。文本核心只需 **Python 3.11–3.13 与 SQLite FTS5**，没有第三方运行时依赖。

[离线体验](#离线体验) · [连接 Agent](docs/setup.zh-CN.md) · [Python SDK](docs/sdk.zh-CN.md) · [跨会话记忆](docs/agent-memory.md) · [架构](docs/architecture.md)

## 换一个会话，还能核对什么？

工程师测得延迟 **4 ms**，当时规范的上限为 **5 ms**。另一位审阅者提醒，实验只做了一次。后来规范将上限改为 **3 ms**。新会话里的 Agent 用自己的授权打开这条记录。

| 原记录 | 复核结果 |
| --- | --- |
| 实测值 | 实验原文仍可定位，可以继续引用。 |
| 旧版上限 | 引用已失效。系统保留原版次，不会把旧引用悄悄指向新版。 |
| “满足延迟要求” | 依赖规范和实测两份材料。即使实测值没变，这个判断也需要复核。 |
| “实验只有一次” | 异议保留自己的依据，仍可单独核对。 |

[运行这个例子](examples/agent_memory.py)，体验保存、找回、修订和撤回。笔记本只保存获授权的写入者主动提交的内容。系统不会自动收集会话、批准图关系或判定主张成立。

## 从检索线索到可复核的判断

| 任务 | WarpBeam 提供的能力 |
| --- | --- |
| **找资料** | 按文档、段落和证据块[批量检索](docs/projection.zh-CN.md)。BM25 可独立运行，宿主可选配本地英文 BGE、倒数排名融合、线性融合与证据块去重。同步前可查看索引缺口和预计编码量。 |
| **核对引文** | 在当前授权下[回读指定版次](docs/agent-records.md)，核对逐字引文，展开上下文。通过 [Paper Schema](docs/mcp-paper-schema.md) 按需查看章节、表格、图片与资源摘要。 |
| **保留分歧** | [便携知识记录](examples/portable_asset.py) 同时保存多来源依据、条件、单位、异议与依赖。换宿主后，由接收方用自己的授权重新核验。 |
| **审阅关系** | [引文提案](docs/library.zh-CN.md)与发现候选共用队列。评议是否有用和批准入图分别记录，由独立审阅者逐条确认。读者需有权查看全部相关依据。 |
| **追踪变化** | 通过[报告复核](docs/reports.md)、[版次比较](docs/editions.zh-CN.md)和图关系反查定位受影响的判断。[备份恢复](docs/library.zh-CN.md)保留版本身份，恢复后需要重新授权。 |

## 怎样接入已有生态

| 现有系统 | 接入方式和边界 |
| --- | --- |
| Codex、Antigravity、DSH 和其他 stdio MCP 宿主 | 按[客户端指南](docs/desktop.md)配置，或使用返回的启动命令。每个客户端独立授权。Agent 可直接[在对话中画证据图](docs/canvas.zh-CN.md)，模型和绘图由宿主提供。 |
| Python 应用与本地自动化 | 用 [SDK](docs/sdk.zh-CN.md) 创建受限读者，用 CLI 执行所有者操作，或通过[本机回环 HTTP](docs/interfaces.md) 调用核心服务。不同接口开放的能力有所区别。 |
| 私有目录、媒体库和版本管理软件 | 在支持的 POSIX 系统上[原位登记指定文件](examples/local_evidence.py)。文本读取时核对，大型原件可登记内容摘要并按独立预算核验。移动、编辑和文件版本管理仍由原有软件负责。 |
| 文献与多模态处理流程 | 可选本地 PDF 文本提取、离线结构化导入，或配置 [MinerU、Docling Serve、Mistral OCR](docs/document-quality.md)。通过派生记录[追溯表格、图片区域和视频片段](examples/derived_evidence.py)。内容摘要可核验字节，提取过程和语义仍需复核。 |
| LightRAG、Microsoft GraphRAG、Neo4j 等外部索引 | [SourceMap](examples/external_hits.py) 将外部命中标识映射回当前授权和版次下的引文。示例使用合成的 LightRAG `/query/data` 响应。其他系统需由宿主提供标识映射，未内置实时同步。 |

## 离线体验

克隆后可直接重放 BERT 论文摘要的五句引文。对照 [v1](https://arxiv.org/abs/1810.04805v1) 与 [v2](https://arxiv.org/abs/1810.04805v2)，其中 GLUE 得分从 **80.4% 改为 80.5%**。样例还会检查不同授权下的图路径，以及撤回依据后哪些判断仍有支撑。

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python -B examples/evidence.py --check
```

样例使用随仓库提供的摘录和临时库。[查看预期输出](docs/benchmarks/evidence.json)。体验笔记本并连接客户端时，请在独立 Python 环境安装，把私有库放到仓库外。

```sh
python -m pip install .
python -B examples/agent_memory.py
warpbeam --home "$HOME/warpbeam-data" agent setup trial --role reader
```

把返回的 `stdio.command` 和 `stdio.args` 配置到客户端，列出工具并调用 `list_documents` 验证连接。新库为空，可以继续[首次导入](docs/setup.zh-CN.md)或[连接两个共享笔记本的客户端](docs/agent-memory.md)。

**权限与数据去向**　默认读者可以看到整个资料域及未来新增文档。只分享指定文档时，用 `agent connect` 逐个指定 `--doc`。笔记写入、向量同步、审阅和库管理分别启用。本地检索无需云服务。外部解析可能将原件发给配置的服务商，新库 MinerU 额度默认为零。请保护资料库、授权凭据和备份。拥有所有者命令执行权限的进程可以绕过 MCP 限制。[安全边界](SECURITY.md) · [已知限制](docs/limitations.md)

## 数据库开发者可以验证什么

一次 `BEGIN IMMEDIATE` 事务更新版本头、FTS5 段落和索引摘要。引用绑定逻辑身份与内容摘要，物理 rowid 范围只用于加速。授权范围影响 BM25 的统计语料，也直接影响延迟。

| 0.2.0rc1+s2.mcp1 · 合成短文档数 | 批量写入，条/秒 | 可读 128 篇，检索 p50 | 全域检索 p50 | 核验 64 条引用 p50 |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 15,956 | 1.74 ms | 3.65 ms | 2.53 ms |
| 10,000 | 13,433 | 1.85 ms | 40.35 ms | 2.40 ms |
| 100,000 | 15,468 | 1.82 ms | 400.86 ms | 2.25 ms |

三轮独立建库，表中取各轮指标的中位数。检索使用唯一编号，计时覆盖进程内服务调用。全域查询要为全部可见文本计算快照并构建临时检索库。长 PDF、OCR、MCP 进程启动和模型推理均未计入。

**故障实测**　写进程在提交前退出，重开仍查到旧版。提交后、应答前退出，新版可查，重复提交返回 `duplicate`。375 次并发读取中未观察到新旧混合，150 次提交后检查均读到新版。

```sh
python -B scripts/reproduce.py --full > results.json
```

[查询计划、分位数与 9 项测试](docs/systems.zh-CN.md) · [逐次计时](docs/benchmarks/mcp1.json) · [架构](docs/architecture.md) · [Python SDK](docs/sdk.zh-CN.md) · [混合检索](docs/projection.zh-CN.md) · [已知限制](docs/limitations.md) · [参与开发](CONTRIBUTING.md)
