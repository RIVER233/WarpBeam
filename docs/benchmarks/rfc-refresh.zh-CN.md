# RFC 检索复测 · 常驻读者与增量刷新

[逐题结果与计时](rfc-refresh.json) · [任务与标注](../../scripts/rfc_tasks.json) · [中文论文与 HNSW](csl.zh-CN.md) · [上一轮基线和知识库分工](retrieval-chain.zh-CN.md)

本轮在 WSL 上用 36 篇公开 RFC、2,287 段和固定英文 BGE 重跑。**两跳调查命中 33/37 个目标，检索 P50 为 23.05 ms。** 和[已发布的 0.3.0 记录](rfc-0.3.0.json)逐题核对，24 个起始引用、四种方法各自的有序文档列表和调查状态均相同。历史结果使用不同环境和读者生命周期，不用它计算本轮代码的加速比。

## 从已知原段找相关文档

| 方法 | 目标命中 | 全中题 | P50 ms | P95 ms | 编码 P50 ms |
|---|---:|---:|---:|---:|---:|
| LightRAG 1.5.9rc2 naive | 25/37 | 10/18 | 13.10 | 49.98 | 12.57 |
| WarpBeam 混合检索，零跳 | 25/37 | 11/18 | 16.27 | 63.83 | 12.50 |
| WarpBeam 一跳 | 31/37 | 13/18 | 19.12 | 63.04 | 11.70 |
| WarpBeam 两跳 | 33/37 | 14/18 | 23.05 | 67.16 | 11.23 |

同一进程轮换方法，每题每法预热一次、计时五次，合计 480 次计时。先取每题中位数，再对 24 题取分位数。包含编码、召回和文档选择，排除建库、起点定位、模型加载、MCP 传输和生成。四种方法最多返回五篇其他文档。LightRAG 直接查向量候选，未评测它的图生成模式。WarpBeam 使用常驻 SDK 读者，调查中复查授权与引用。

两跳较一跳新增两个目标，多完整命中一道题。六个无标注路径的对照题均保持 `insufficient_evidence`。找到同一篇材料不等于证明材料之间的关系。涉及依赖时逐步核对路径引文，普通寻文可先用零跳。

## 计入回读和进程通信

| 另行计时的热链路 | 原 P50 ms | 本轮 P50 ms | 本轮 P95 ms |
|---|---:|---:|---:|
| 常驻 stdio MCP，短查询 + 证据回读 | 80.06 | 8.01 | 9.41 |
| SDK，定位起点 + 短查询 + 回读 | 68.43 | 6.69 | 7.71 |
| SDK，定位起点 + 原段混合检索 + 回读 | 82.70 | 17.67 | 56.96 |
| SDK，定位起点 + 两跳调查 + 回读 | 138.25 | 24.61 | 68.50 |

原始基线为 `4913941`。MCP 本轮重新启动基线与新版两个常驻进程，交替请求同一临时库，包含两次 JSON-RPC 往返。SDK 原始计时取自[第一轮](retrieval-chain.json)，新计时单独运行。SDK 的 72 组完整响应摘要与 MCP 的 24 组摘要逐一匹配，沿用第一轮的逐题记录。SDK 与 MCP 计时不能相减计算传输耗时。

新建 SDK 读者时，短查询全程首题单次计时从上一轮 `ebea94f` 的 88.58 ms 到 56.07 ms，零跳为 79.35 → 45.90 ms，两跳为 147.29 → 125.27 ms。只取一个首题样本，模型已经加载。更多新读者样本和连续修订实验见[中文论文实验](csl.zh-CN.md)。

## 复现和解释

按[既有离线步骤](retrieval.md#reproduce-offline--离线复现)准备清单匹配的 RFC、BGE-small-en-v1.5 和依赖。Python 3.12.12、NumPy 2.4.1、ONNX Runtime 1.28.0、tokenizers 0.21.4、LightRAG 1.5.9rc2 和 NanoVectorDB 0.0.4.3。代码指纹、冷读者各阶段和工具计时见结果 JSON。版本字段沿用源码版本，不表示已经发布新版安装包。

```sh
export HF_HUB_OFFLINE=1 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
python -B scripts/rfc_retrieval.py RFC_DIR MODEL_DIR --rounds 5 > rfc.json
python -B scripts/bench_retrieval_chain.py RFC_DIR MODEL_DIR --baseline docs/benchmarks/retrieval-chain.json > sdk.json
git archive --format=zip --output=baseline.zip 4913941:src
python -B scripts/bench_retrieval_chain.py RFC_DIR MODEL_DIR --stdio-baseline baseline.zip > stdio.json
```

只使用受信任的本地归档。两种检索程序都在临时资料库执行。复现时先核对起点、排序、状态和证据摘要，再比较时延。
