![WarpBeam MCP](docs/images/warpbeam.svg)

[English](README.md) · [安装与授权](docs/setup.zh-CN.md) · [常见问题](docs/faq.zh-CN.md) · [所有指南](docs/README.md) · [Apache-2.0](LICENSE) · [![自动测试](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml)

# 让下一位接手的人，知道当初为什么这样判断

一篇论文改了数据，一项标准换了版本，或者另一组实验得出了不同的结果。几个月后，换了模型、换了同事，你还能找到当初那句话的依据吗？

**WarpBeam 是面向人和 AI Agent 的本地证据库。** 它把判断连到特定版本的原文，保留条件与异议。依据变化时，你可以查到哪些结论需要重看，哪些证据仍然有效。

你可以独立使用它，也可以让它为已有的搜索引擎、知识图谱和文件库提供证据、权限、版本与审阅服务。Agent 自己决定如何搜索、是否建图、哪些判断值得留下。

[安装与首次导入](docs/setup.zh-CN.md) · [给部署 Agent 的操作指南](docs/setup.zh-CN.md#agent-部署) · [Python SDK](docs/reference/sdk.zh-CN.md) · [跨会话记忆](docs/guides/agent-memory.md)

## 一个数字变了，哪些结论要改？

工程师测得延迟 **4 ms**，低于规范的 **5 ms** 上限。审阅者留下异议，实验只做了一次。后来，规范将上限改为 **3 ms**。

![规范换版影响限值判断，实测记录和异议仍可复核](docs/images/review.zh-CN.svg)

**新会话拿到一份具体的复核清单。** 旧上限和依赖它的判断需要复核。实测记录仍能逐字回读，异议也保留自己的依据。是否适用新规范、是否重做实验，留给研究者和 Agent 判断。

[运行这个例子](examples/agent_memory.py) · [查看记录如何跨宿主复核](examples/portable_asset.py) · [试试论文换版](examples/evidence.py)

## 从检索线索到可复核的判断

| 任务 | WarpBeam 提供的能力 |
| --- | --- |
| **找资料** | 按文档、段落和证据块[批量检索](docs/guides/projection.zh-CN.md)。BM25 可独立运行，宿主可选配本地英文 BGE、倒数排名融合、线性融合与证据块去重。同步前可查看索引缺口和预计编码量。 |
| **核对引文** | 在当前授权下[回读指定版次](docs/guides/agent-records.md)，核对逐字引文，展开上下文。通过 [Paper Schema](docs/guides/library.md#paper-tools-and-permissions) 按需查看章节、表格、图片与资源摘要。 |
| **保留分歧** | [便携知识记录](examples/portable_asset.py) 同时保存多来源依据、条件、单位、异议与依赖。换宿主后，由接收方用自己的授权重新核验。 |
| **审阅关系** | [引文提案](docs/guides/library.zh-CN.md)与发现候选共用队列。评议是否有用和批准入图分别记录，由独立审阅者逐条确认。读者需有权查看全部相关依据。 |
| **追踪变化** | 通过[报告复核](docs/guides/reports.md)、[版次比较](docs/guides/editions.zh-CN.md)和图关系反查定位受影响的判断。[备份恢复](docs/guides/library.zh-CN.md)保留版本身份，恢复后需要重新授权。 |
| **复核交付物** | [固定交付时的证据与审阅版本](docs/guides/history.md)，换版后对照仍有效的依据，用快照和发布增量在隔离目录重建单个受管域的来源。 |

## 怎样接入已有生态

| 现有系统 | 接入方式和边界 |
| --- | --- |
| Codex、Antigravity、DSH 和其他 stdio MCP 宿主 | 按[客户端指南](docs/guides/desktop.md)配置，或使用返回的启动命令。每个客户端独立授权。Agent 可直接[在对话中画证据图](docs/guides/canvas.zh-CN.md)，模型和绘图由宿主提供。 |
| Python 应用与本地自动化 | 用 [SDK](docs/reference/sdk.zh-CN.md) 创建受限读者，用 CLI 执行所有者操作，或通过[本机回环 HTTP](docs/reference/interfaces.md) 调用核心服务。不同接口开放的能力有所区别。 |
| 私有目录、媒体库和版本管理软件 | 在支持的 POSIX 系统上[原位登记指定文件](examples/local_evidence.py)。文本读取时核对，大型原件可登记内容摘要并按独立预算核验。移动、编辑和文件版本管理仍由原有软件负责。 |
| 文献与多模态处理流程 | 可选本地 PDF 文本提取、离线结构化导入，或配置 [MinerU、Docling Serve、Mistral OCR](docs/guides/document-quality.md)。通过派生记录[追溯表格、图片区域和视频片段](examples/derived_evidence.py)。内容摘要可核验字节，提取过程和语义仍需复核。 |
| LightRAG、Microsoft GraphRAG、Neo4j 等外部索引 | [SourceMap](examples/external_hits.py) 将外部命中标识映射回当前授权和版次下的引文。示例使用合成的 LightRAG `/query/data` 响应。其他系统需由宿主提供标识映射，未内置实时同步。 |

## 什么时候值得多查一跳？

在 36 篇 RFC 上，从同一段原文出发，每种方法最多返回另外 5 篇文档。LightRAG 向量检索响应最快。与 WarpBeam 自身的线性检索相比，一跳多找到 6 个目标，第二跳又多找到 2 个。

| 检索方式 | 找到的目标文档 | 找齐全部目标的题数 | 耗时中位数 |
| --- | ---: | ---: | ---: |
| LightRAG naive 向量检索 | 24/37 | 9/18 | 18 毫秒 |
| WarpBeam 线性检索 | 25/37 | 11/18 | 161 毫秒 |
| WarpBeam 一跳 | 31/37 | 13/18 | 395 毫秒 |
| WarpBeam 两跳 | 33/37 | 14/18 | 506 毫秒 |

这是一次本地 CPU 实测，双方均未调用大模型。计时从已知原文段落开始，只衡量找文档的效果。LightRAG 只测了向量检索路径。判断文档能否支持结论，还需核对原文和适用条件。[方法、失败案例与原始结果](docs/benchmarks/retrieval.md) · [交付前核对报告](docs/guides/reports.md)

## 在自己的资料上试一试

文本核心仅需 Python 3.11–3.13 与 SQLite FTS5，无第三方运行时依赖。获取源码后，可先用临时库离线重放论文引文、权限切换和撤回影响。

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python -B examples/evidence.py --check
```

[查看预期输出](docs/benchmarks/evidence.json) · [让 Agent 部署](docs/setup.zh-CN.md#agent-部署) · [连接客户端](docs/guides/desktop.md) · [权限与常见问题](docs/faq.zh-CN.md)

## 我们想把什么留下来

模型会换，检索方法会变。一份值得接手的研究，应该让后来者沿着结论找到原文，看到当时的限制，理解别人为什么反对，再用新的证据修正它。我们希望这些工作能跨过一次对话、一个客户端和一代模型。

[架构与取舍](docs/reference/architecture.md) · [数据库实验与故障恢复](docs/reference/systems.zh-CN.md) · [安全边界](SECURITY.md) · [已知限制](docs/reference/limitations.md) · [参与开发](CONTRIBUTING.md)
