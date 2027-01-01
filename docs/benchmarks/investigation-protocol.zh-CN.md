# 两跳调查 P0 · 预先固定的比较方法

基线 56c1d67。先固定[文件与任务清单](../../scripts/investigation_holdout.json)、[抽样](../../scripts/prepare_investigation.py)和[评分](../../scripts/bench_investigation.py)。开发只看[原 36 篇](rfc-paths.zh-CN.md)。留出成绩在候选策略固定后查看一次。新策略先作为 Python SDK 显式选项。保留旧默认用于对照。

## 开发与回归

短版、清洗去限长、原始文本各 24 个原段。对每题检查种子和原 SDK 零跳、一跳、两跳的有序文档。沿用 BGE、limit=5 和原分母。新两跳需保留短版两个新增目标，清洗去限长至少达到一跳 31/37，原始共同正例至少达到一跳 34/35。逐项报告损失，不能只报净增益。

## 独立的替代链

从 [RFC Editor XML 索引](https://www.rfc-editor.org/rfc-index.xml) 的 rfc-entry 读取 obsoletes 下的 RFC 文档号，转为不补零的小写 rfc 加十进制数。按起点字符串的 SHA-256 升序，选 A 唯一替代 B、B 唯一替代 C，三者互异且号均不小于 2000。跳过开发文档和已选文档，取前 32 条。索引会更新，固定清单才是复跑依据。按清单从 https://www.rfc-editor.org/rfc/ 下载 96 篇 txt 到 DATA，核对每个文件的 SHA-256。原始输入仍受产品分段和文末处理影响。

- 所有文档共库。起点取首个至少 100 字符的段，缺失则首段。不给任务问题、目标号或关系提示。主指标为 BM25 调查前五的 B、C 命中数与两者全中题，另计精确的 A→B→C 路径。仅算文档与路径顺序，不保证引文表达替代语义。正文可能直接提及 C，故不能把命中 C 一概算作二跳贡献。
- 压力测试用前二。另按文件名升序加递减前缀反转文档排序，保留原文和身份后缀。两次属于同一批题，不合并样本量。另从 C 反查，记录 C→B 的直接反向路径。该关系是真实引文，不能自动当成前代或误报。
- 此组测试无模型入口使用的 BM25。与 BGE 的开发集分开报告。文档互斥并不保证所有主题互斥。

## 自然问题

使用 [HotpotQA distractor 验证集](https://huggingface.co/datasets/hotpotqa/hotpot_qa/resolve/1908d6afbbead072334abe2965f91bd2709910ab/distractor/validation-00000-of-00001.parquet) 保存为 DATA/hotpot.parquet。按题号 SHA-256 升序取 128 题，要求十个不同上下文标题、两个金标标题、标注句非空且可定位、与已选同名文章无正文冲突。合并所选上下文成为共享语料。只使用公开题干、标题和给定段落，答案不参与检索。不是官方全库评测。

- BGE 混合直接检索前五。所有调查方案共用相同第一名，再取四份其他文档。比较种子文本零、一、两跳，新排序两跳，保留问题零跳和保留问题加新排序两跳。固定总共五个位置。零跳也要排除种子，重新检索，与直接前五分别计分。
- 主指标为两篇支持文章全中题数。同时计金标文档命中和每篇只读一个返回段时完整覆盖的标注句数，按标题和空白归一后的原句包含判定。若有 match_ref 则优先读它，否则读 ref。计实际带路径的条数。句子跨段会漏计，不测生成答案。
- 耗时记调查调用的中位数，含查询编码，不含建库、首搜和后续核验。单次顺序运行，仅作观察。

## 何时考虑改默认

同输入的新排序应在开发回归通过后，在两种 ID 顺序的留出替代链前五均有净收益，且完整路径与前二表现不退化，普通问题不损害证据覆盖。保留问题的收益单独归因。若主要改善仅在开发集、变换 ID 后消失或紧预算有损失，则保持显式选择。权限隔离、引用失效、快照并发和原接口均须通过回归。

## 离线重放

BGE 文件同[检索准备](retrieval.md)。仅预处理 HotpotQA 需要 pyarrow。脚本从源码树运行。分别对 short、clean、raw、chains、reverse、qa 执行，开发集传原 RFC 目录。chains 和 reverse 不传模型，并各追加一次 --limit 2。基线使用不带 --trial 的命令。实现候选策略后，在同样的命令后加 --trial。

```sh
python3 -IB scripts/prepare_investigation.py DATA
export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
python3 -B scripts/bench_investigation.py raw RFC_DIR --model MODEL_DIR
python3 -B scripts/bench_investigation.py chains DATA
python3 -B scripts/bench_investigation.py reverse DATA --limit 2
python3 -B scripts/bench_investigation.py qa DATA --model MODEL_DIR
```
