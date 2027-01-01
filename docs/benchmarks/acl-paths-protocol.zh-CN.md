# ACL 引文链 · 冻结协议

[设计](../research/retrieval-and-paths.zh-CN.md) · [生成器](../../scripts/prepare_acl_paths.py) · [清单](../../scripts/acl_paths.json) · [评分](../../scripts/bench_acl_paths.py)

基线 7cb875a。开发和留出各自建库，先固定任务、测量旧接口并记录逐题输出指纹。只在开发集检查候选实现。新代码定稿后打开留出结果一次。旧 RFC 与 HotpotQA 只作回归，不能作为本次独立样本。

## 数据来源与重建

采用 Kobayashi、Koyama、Narimatsu、Minami 的 *Dataset Construction for Scientific-Document Writing Support by Extracting Related Work Section and Citations from PDF Papers*（LREC 2022），见[ACL-Citation-Dataset](https://github.com/citation-minami-lab/acl-citation-dataset/tree/2817a40789373ce54e9dbafea64c016290bf105b)。用[ACL Anthology XML](https://github.com/acl-org/acl-anthology/tree/4edf1a2747b6fd54a13beb27fb0b8364843a9967/data/xml)核对标题、摘要和 DOI。仓库仅保存生成脚本、ID、校验值与指标，不再分发原文。准备一个空 DATA 目录，下载下面两类公开文件。

1. 将[固定提交归档](https://codeload.github.com/citation-minami-lab/acl-citation-dataset/zip/2817a40789373ce54e9dbafea64c016290bf105b)保存为 acl.zip。核验其中八份 JSON 的字节摘要，不依赖压缩包是否重新打包。
2. 将生成脚本 VENUES 所列 18 个 XML 保存为同名文件。下方示例从工作树根目录执行，下载后在本地复跑。

```sh
for v in P16 P17 P18 P19 D16 D17 D18 D19 N16 N18 N19 2020.acl 2020.emnlp 2020.findings 2021.acl 2021.naacl 2021.emnlp 2021.findings
do
  curl -fSL "https://raw.githubusercontent.com/acl-org/acl-anthology/4edf1a2747b6fd54a13beb27fb0b8364843a9967/data/xml/$v.xml" -o "DATA/$v.xml"
done
python3 -IB scripts/prepare_acl_paths.py DATA
export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
python3 -B scripts/bench_acl_paths.py DATA dev
python3 -B scripts/bench_acl_paths.py DATA test --model MODEL_DIR
```

dev 和 test 都分别执行无模型 BM25 和固定 [BGE](retrieval.md) 的 linear。上面仅列两个组合。基线不带 --trial，候选加 --trial。实测为了节省编码时间复用同一版次的已建索引，读者分别新建。不可混用不同环境的 SQLite。

## 任务构造与局限

- 仅用 10.18653/v1 下有足够摘要的论文。以 URL 中的论文 ID 和规范化标题同时匹配起点，目标使用集合内唯一规范化标题，剔除自引到同一篇的边。按论文 ID 的 SHA-256 整数奇偶分库，删除跨库边和孤点。开发 3,133 篇、6,077 条有向边，留出 3,129 篇、6,843 条有向边。论文 ID 互斥，主题、作者或不同版本可能相近。
- 每个记录由自身 DOI 与标题、官方摘要、分库后全部抽取引文的 DOI 列表组成。自动生成的记录不是论文全文，DOI 列表由元数据规范化，不保证作者原文写出了 DOI。索引中不加入引文所在句、测试标签或任务专属边。路径真值依赖公开数据的引文抽取和标题连接，存在遗漏、同名与抽取错误。此实验测已知引文图的检索、排序与交付，不独立验收 PDF 抽取、开放域语义相关性或论证正确性。
- 选择 A→B→C，要求 A 和 B 在本库各有至少两条出边，两步各有单篇施引的真实句子，C 不在 A 的直接引文中。按三元组摘要排序，依次取互不共享 A、B、C 的 32 组开发和 96 组留出。每题以 A 首段起步，问题为这两条原始引文句去除标记后拼接，不给论文 ID 提示。自然语句构造的已知资料找回任务，有意同时给出两步的语义线索，难度不同于只给一个开放问题。
- 另给每题换一个分库内两跳出向不可达 B、C 的起点，问题和文档目标不变。用于看错误起点何时损害文本检索。控制起点可以重复，其他路径也可能真实，不能把任意返回的路径都判假。

## 比较与判分

| 方法 | 文档榜 | 路径榜 |
|---|---|---|
| zero | 同问题、同排除起点的零跳 | 无 |
| explore、balanced | 旧接口同问题两跳，limit=5 | 按返回次序取前两条二跳，一跳不占名额 |
| metadata | 给定全部出向元数据，将文本前 100 中两跳内可达的排前，保留组内原序 | 枚举库内所有出向两步链，按两端文本排名倒数和排序，缺失记零。无需提取或定位引文，不计阅读成本 |
| text、linked | 新接口同问题前五，分别保留纯检索和允许路径参与重排 | 相同的两条路径预算，路径排名不读取文档输出的截断列表 |

每个正常起点有两个文档标签、一条有序路径。文档只看前五，不把路径里的篇目补进去。另看前三、两篇全中、第一条路径命中、两条内精确路径及同题同时全中。旧接口和新接口都要逐步回查两个 ref 对应的文档、原段中的 DOI 和元数据方向。只计方向及两端均可核验的 B→C 序列。另记返回路径中实际能验证出向引用的数量。metadata 直接用关系表算序列，属于信息更充分的对照。

先读至多 5 个匹配段，旧接口优先 match_ref，否则读 ref。再按序读每步的两端。每题最多 13 个去重引用，起点需要复核时也计入。另计最多 7 或 9 段时可核完的正确路径。按实际返回计算平均引用数、UTF-8 紧凑 JSON 字节中位数和调用耗时中位数。计时包含编码与 SDK 核验，不含外部评分重读、建库、外部元数据计算。首次建缓存包含在样本内。字节数受是否内嵌原文影响。

**同时改善的判据**。在独立留出集的 BM25 和 BGE 两路，linked 的文档命中、精确路径命中、同题同时全中均须严格高于两种 P0 两跳方案。text 必须逐题保持零跳文档顺序。另报预算缩紧、错误起点损失和与 metadata 的差距，不以主指标通过作为切换默认的充分理由。不得在留出结果揭晓后改权重或替换问题。
