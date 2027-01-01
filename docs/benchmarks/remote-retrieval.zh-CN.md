# 在 Google AI Pro 远端环境执行 WarpBeam 检索测评

这是一份可单独交给远端助手的任务说明，尚未执行。只用公开源码、公开资料和可公开下载的模型。目标是复核检索质量，比较不同候选策略，找到漏掉的必要证据。Agent 端到端交付、私人知识库和大规模性能实验留给 ACE。

## 选执行环境

| 环境 | 交给它的工作 | 先确认 |
|---|---|---|
| [Antigravity Remote Agents](https://antigravity.google/docs/remote-agents/) | 在 Google 托管的隔离环境准备脚本、跑 CPU 对照、输出结果文件 | 选择 Remote。Remote Control 仍在自己的机器执行。核对终端、网络、下载和导出能力，不假设有 GPU |
| [Google Colab](https://colab.research.google.com/) | CPU 验证通过后，按需开 GPU 做大批向量编码与交叉编码器重排 | 在实际账号查看可用权益、余额、运行时类型和每小时消耗。用 notebook 分批操作，阶段间导出结果 |
| 单独开通的 Cloud VM | 本轮不需要 | 不自动创建项目、绑定计费或开新实例 |

[Google One 套餐页](https://one.google.com/about/google-ai-plans/?hl=en)列出 AI Pro 每月 200 个 Colab 计算单元。地区、订阅资格和实际可用余额以账号为准。计算单元不是 GPU 小时。[Colab FAQ](https://research.google.com/colaboratory/faq.html?hl=en)说明资源、空闲回收和运行时寿命可能变化。Remote Agents 的模型使用另受 [Antigravity 配额和额外用量设置](https://support.google.com/googleone/answer/14534406?hl=en)影响。不要假设远端助手能直接控制用户的 Colab 或自动共享其额度。需要时由远端交付 notebook，交给登录订阅账号的操作者运行。

**预算建议。** 不购买额外额度，不调用收费模型 API。先 CPU，第一轮 GPU 试跑建议上限为可用余额与 20 个计算单元中的较小值。记下启动、十题后及结束时的余额和设备。若当下显示每小时消耗 r 个单元，保留 20% 余量后可排时间约为 0.8 × 试跑上限 ÷ r 小时。实际计费与可用性以界面为准。先估整库编码一次的固定消耗，再估每题重排的增量，不能把十题总开销直接乘三十。缺少额度信息或需额外付费时停在 CPU 结果。当前 [BGE 实现](../../src/warpbeam/local_bge.py)明确使用 CPUExecutionProvider，在 Colab 切换 GPU 不会自动加速它。

## 可以直接复制的交办内容

> 在 Google 托管的远端环境中，只使用 RIVER233/WarpBeam 的公开仓和下面列出的公开输入。固定提交 ad222d9b88e78b4cf7b11b59baca8f177a19d45f。先验证环境，再复跑已存在的 RFC 短版，逐题核对。之后优先建立 SciFact 检索对照，其次做 RFC 完整文本和引文规则消融，最后仅在版本标签可以核查时做 VersionQA 软件子集。新增实验只改独立实验目录，输出补丁或 notebook，不覆盖原基准，不推送，不开 PR，不接入私人资料、其他仓库、凭据或模型 API。不启用付费超额。超预算、原件或依赖不符就保存失败与已完成部分。结果必须附可复跑代码、版本、输入摘要和逐题记录。下文的评分、停止和交付要求同样适用。

## 0 · 远程准备

首轮使用已实查过的公开核心提交。生命周期基准提交 `c3e279c` 没有改检索核心，本说明不依赖它已推到远端。若使用其他版本，另开结果目录并保留实际 HEAD。下列命令用于全新 Linux 工作区。Colab 可将同一阶段放入一个 Bash 单元，每次重新指定工作目录与解释器。

```bash
set -euo pipefail
git clone https://github.com/RIVER233/WarpBeam.git wb-retrieval
cd wb-retrieval
git checkout --detach ad222d9b88e78b4cf7b11b59baca8f177a19d45f
git rev-parse HEAD
git status -sb
python3 -V
python3 -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('CREATE VIRTUAL TABLE t USING fts5(x)'); print(sqlite3.sqlite_version)"
df -h .
nproc
free -h
mkdir -p study/remote/rfc study/remote/model study/remote/out
python3 -m venv study/remote/env
```

建议 Python 3.12。核对容器实际 CPU、内存和磁盘限制。只记录硬件类型与限额，避免导出完整环境变量。若解释器或 FTS5 不可用，说明缺口。独立 GPU 路径另建环境，记录 CUDA、精度、批大小、模型修订与候选差异。

## 1 · 先做已有 RFC 复跑

在仓库根目录运行。安装历史[五轮依赖](rfc-refresh.json)和下载是联网准备阶段。提供的版本只锁定关键包，保存实际完整依赖。模型文件和 36 个原件将由现有入口校验摘要。原文件不做换行转换。无法安装历史私有接口时，单列失败，禁止拿替代版本冒充原方法。

```bash
set -euo pipefail
D=study/remote
P="$D/env/bin/python"
"$P" -m pip install 'lightrag-hku==1.5.9rc2' 'numpy==2.4.1' 'tokenizers==0.21.4' 'onnxruntime==1.28.0' 'nano-vectordb==0.0.4.3'
"$P" -m pip check
"$P" -m pip freeze > "$D/out/packages.txt"
"$P" - <<'PY'
from pathlib import Path
from urllib.request import urlopen
from hashlib import sha256
import json, re
root = Path("study/remote")
files = json.loads(Path("scripts/rfc_tasks.json").read_bytes())["files"]
for name, info in files.items():
    assert re.fullmatch(r"rfc[0-9]+[.]txt", name)
    with urlopen("https://www.rfc-editor.org/rfc/" + name, timeout=60) as response:
        raw = response.read()
    if sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError(name)
    (root / "rfc" / name).write_bytes(raw)
PY
M=https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a
curl -fLsS --retry 2 "$M/onnx/model.onnx" -o "$D/model/bge.onnx"
curl -fLsS --retry 2 "$M/tokenizer.json" -o "$D/model/tokenizer.json"
export HF_HUB_OFFLINE=1 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
"$P" -B scripts/rfc_retrieval.py "$D/rfc" "$D/model" --rounds 5 > "$D/out/rfc.json"
```

与[历史记录](rfc-refresh.zh-CN.md)逐题对比起点、顺序、调查状态、目标与全中题。历史样本为 18 个正例、6 个对照、37 个目标，naive / 零跳 / 一跳 / 两跳命中依次为 25 / 25 / 31 / 33。保存差异，不为对齐成绩调参。旧记录的核心版本和本次提交不同，延迟不可直接横比。现有脚本仅比较 LightRAG 的 naive 向量候选路径，使用给定起点且正文有限长。

## 2 · 新增实验，按价值顺序执行

下列三项都需要新增适配或脚本，仓库没有现成的一键入口。先交一份能在 CPU 上运行的最小实验，再扩展。

1. **[BEIR SciFact](https://github.com/beir-cellar/beir) 自然提问。** 取官方测试集和 qrels，保留完整语料，先按查询 ID 排序取前十题验证管线，再跑全部 300 题。标题和摘要保持原样，严禁把答案词添加到文档。以文档 ID 计分。无给定起点，禁止用金标挑起点。一跳与两跳仅在定义了所有方法均可用的首轮候选策略时另表比较。召回衡量找到相关论文，不代表支持或反驳判定正确。
2. **RFC 全文与规则消融。** 保留原始短版作对照，将原脚本的限长清洗、去限长同规则清洗、完整原文三条路径分开。实查入库后正文与尾部引用的可用范围，记录解析排除部分，未覆盖全文时按实际覆盖命名。固定起始原文，无法一一映射的题另列。分别运行零跳、一跳、两跳，以及禁用 RFC 显式编号提取的一跳、两跳。每组使用新库并重新生成候选，记录关闭规则的代码与候选计数。禁止直接从输入文本抹去 RFC 编号。比较原来的 7 胜 10 平 1 负是否保持，以及第二跳新增哪几题。
3. **[VersionQA-Software](https://huggingface.co/datasets/VersionRAG/VersionQA-Software) 版本定位。** 按[原论文](https://arxiv.org/abs/2510.08109)与数据说明区分单版、跨版、变化类。先确认能取得问题、公开语料和可核对的目标版次。仅有答案、缺少证据标注时不以答案字符串反推相关文档。先取有明确版本目标的约百题。每个版本作为可同时检索的独立文档，另存谱系。若用同一文档 ID 逐次覆盖，会把旧版从候选中删掉。分别报告纯文本和使用问题中显式版次过滤的成绩，禁止用金标构造过滤器。标签不全时以可验证的版本命中率收尾。

## 3 · 比较与交付

- 至少比较 BM25、同一 BGE 的 Dense、两者的 RRF（各取前 50，常数 60）、WarpBeam 原生混合检索。交叉编码器重排作为可选独立行，共用相同 50 个候选与固定模型版本。原生实现若达不到相同候选预算，应记录实际值并单列。推理与评分分离，金标只进入评分器。
- 固定语料、切片、查询、候选与最终上下文预算，记录文档去重规则和并列顺序。自然问题给 Recall@5/10、nDCG@10、全部已标目标命中率。RFC 主表保留排除起始文档后的前五篇，六个无路径对照分列。按主题族或文档族报告差异。保留所有失败、超限和空结果，按实际覆盖解释。
- 先估算可见段数和向量字节。检查当前实现的段数、字节和文档限制，不改上限来跑分。不能容纳时各方法使用同一明确命名的小集，保留干扰文档，禁止只保留相关文档或把子集叫全库。不得把 GPU 上独立近邻候选的成绩标成 WarpBeam 默认路径。
- 交付实验代码或 notebook、实际提交 SHA、模型与原件 SHA-256、依赖与设备、预算消耗、每题输入 ID、排名、耗时与错误、汇总表、失败案例及复现命令。代码与结果分别打包，附 SHA-256。每阶段下载可恢复的结果，避免远端回收。只返回可公开的结果和脚本，排除个人信息、原件缓存、虚拟环境、账号、凭据与本地库。先抽十题按逐题排名独立复算，再接受总分。
