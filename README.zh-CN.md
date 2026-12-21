# WarpBeam MCP

[English](README.md) · [安装与授权](docs/setup.zh-CN.md) · [数据库实验](docs/systems.zh-CN.md) · [文档](docs/index.md) · [Apache-2.0](LICENSE) · [![自动测试](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/RIVER233/WarpBeam-MCP/actions/workflows/check.yml)

**先锚定证据，再编织联系。**

论文出了新版。上个月写的报告，**哪些结论需要重新核对？**

WarpBeam 是给 AI Agent 用的本地证据数据库。它用 SQLite 保存资料和版本信息，把引用固定到具体版本的原文段落。多个客户端通过同一个 MCP 服务，按各自权限查证、追踪关系、复核报告。你继续在熟悉的对话框里工作。

## 从一个改动看起

假设你的报告引用了 BERT 摘要里的 GLUE 分数。把 [v1](https://arxiv.org/abs/1810.04805v1) 换成 [v2](https://arxiv.org/abs/1810.04805v2)，用仓库里的五句摘要重放，得到这份复核清单。

| 原引用 | 逐句对照 | 复核顺序 |
| --- | --- | --- |
| 第 5 句，实验结果 | GLUE 从 **80.4%** 变为 **80.5%**，触发数字变动标记 | 优先查新版原句 |
| 第 2、3 句，训练和微调 | 措辞有变 | 优先复核 |
| 第 1、4 句 | 逐字相同 | 核对新锚点 |

旧引用不会自动指向新版。Agent 提供结论与引用的对应表，WarpBeam 找出受影响的结论。是否改写报告由你决定。

**离线重放**　准备带 SQLite FTS5 的 Python 3.11–3.13。克隆后直接运行，无需安装依赖、模型或密钥。

```sh
git clone https://github.com/RIVER233/WarpBeam-MCP.git
cd WarpBeam-MCP
python -B examples/evidence.py
```

[查看实际输出](docs/benchmarks/evidence.json) · [检查样例代码](examples/evidence.py) · 加 `--check` 可逐项比对保存的结果。样例使用临时库、公开摘录和预先声明的版次关系与范围。

## 发现遗漏的联系，追踪依据的变化

> “从 Authorization Grant 出发画两跳关系。展开 Access Token，为什么两条边对持有证明的说法不同？把各自的原句给我看。”

```mermaid
flowchart LR
    A["Authorization Grant"] -->|"RFC 6749"| B["Access Token"]
    B -->|"RFC 6750 · Bearer 无需证明"| C["Proof-of-Possession"]
    B -->|"RFC 9700 · DPoP 使用证明"| C
```

两条路径对应不同条件。可以从 [OAuth 2.0](https://www.rfc-editor.org/rfc/rfc6749.html) 分别查到 [Bearer](https://www.rfc-editor.org/rfc/rfc6750.html) 和 [DPoP](https://www.rfc-editor.org/rfc/rfc9700.html) 的依据。样例预置已复核的关系，[HTTP 语法里的 token](https://www.rfc-editor.org/rfc/rfc9110.html) 没有因同名而连进来。

- **切换读者**　每次调用都启动新的 stdio MCP 进程。`evidence_paths` 返回两条路径，读者无权看 RFC 6750 时只返回一条。Agent 用 `canvas: true` 获取节点和边，在对话里画图，用 `resolve` 逐条核对引文。
- **换机器**　把快照恢复到新目录，继承的有效授权为 **0**。重新授权后，`audit_evidence` 核对的 **3 条原引用全部有效**。
- **撤回后重新发布**　另一个模拟案例中，3 条引用支撑 4 项结论。撤回南广场记录后，南广场和两地对比这 2 项待复核。即使重新发布相同字节，仍需重新引用新版。直接恢复原快照会保留版本身份。

[图谱调用约定](docs/canvas.zh-CN.md) · [标准换版与部分替代](docs/editions.zh-CN.md) · [报告依赖](docs/reports.md)

## 如何接入已有工作

| 手边已有的工具或资料 | WarpBeam 可以承担的工作 |
| --- | --- |
| 日常对话中的 Agent | [分别授权读者、审阅者和维护者](docs/setup.zh-CN.md)。客户端调用 MCP 核对原文，直接[在对话中画出证据关系](docs/canvas.zh-CN.md) |
| 现有目录、媒体库和版本管理软件 | 在支持的 POSIX 主机上[原位登记选中的文本与大型原件](docs/agent-records.md)。保留原有文件组织方式，读取时核验 |
| 文献和结构化解析结果 | 结合[文档质量检查](docs/document-quality.md)、解析额度及获准的服务，通过 Paper Schema 回查表格、图片和原文段落 |
| 搜索引擎和外部知识图谱 | [从外部命中标识回查证据](examples/external_hits.py)。示例使用 LightRAG 形状的离线响应，其他系统需提供对应映射 |
| 跨会话的研究判断 | [保存多来源、条件、异议和依赖](examples/agent_memory.py)，换版或[更换宿主](examples/portable_asset.py)后按当前授权复核 |

[可选检索工具](docs/projection.zh-CN.md)支持批量检索文档和段落。BM25 无需模型。宿主可以加上本地 BGE 向量、倒数排名融合和证据块去重，明确授予同步预算后才允许更新。引文核验回答原文说过什么，审阅记录谁认可哪种解释，主张能否成立仍需人和 Agent 结合证据判断。

## 什么时候值得部署

偶尔读几份固定资料，直接交给 Agent 就够了。经常更新文档、跨客户端复用成果，或需要回答“当时依据哪一版”时，持久的共享库才显出价值。

> 请从 https://github.com/RIVER233/WarpBeam-MCP 安装到独立 Python 环境，在仓库外建私有库。先给当前客户端只读权限，列出工具并调用 list_documents 验证。不要上传资料或启用付费解析。

让有本地命令权限的可信 Agent 完成首次部署。默认读者能查看整个资料域及以后新增的文档，单篇分享请用文档白名单。新库 MinerU 额度默认为零，相同资料域、文件内容和解析配置可复用缓存。能直接读库或执行所有者命令的进程可绕过 MCP 授权。

[Codex、DSH 与首次入库](docs/setup.zh-CN.md) · [安装、配置与权限入口](docs/desktop.md) · [备份与日常管理](docs/library.zh-CN.md) · [解析缓存与额度](docs/document-quality.md) · [安全边界](SECURITY.md)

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
