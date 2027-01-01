# 全文阅读预算与错误起点 · 冻结协议

[任务清单](../../scripts/reading_tasks.json) · [全文转换](../../scripts/prepare_reading.py) · [评分](../../scripts/bench_reading.py) · [上一轮的两份榜单](acl-paths.zh-CN.md)

基线 3a4e827。先落盘旧版逐题结果、冻结问题、对照与验收条件，后实现候选策略。优化只使用旧 ACL 开发库和合成图。PLOS ONE 是本轮新留出集。只在锁定候选实现后查看其质量指标。两种检索共用相同的题，不能将样本量相加。

## 数据

从 [Europe PMC](https://europepmc.org/RestfulWebService) 取得开放获取的 PLOS ONE 科学计量研究 JATS XML。查询条件如下。

```
(TITLE:citation* OR TITLE:scientometr* OR TITLE:"peer review" OR TITLE:authorship OR TITLE:coauthorship OR TITLE:"open access" OR TITLE:"scientific impact" OR TITLE:"journal impact") AND OPEN_ACCESS:Y AND IN_EPMC:Y AND FIRST_PDATE:[2008-01-01 TO 2025-12-31] AND JOURNAL:"PLoS One"
```

318 个检索条目中取 315 个具有期刊 DOI 前缀的条目。重试后 6 份缺失，11 份投影正文少于 8,000 字符，1 份会触发内置 References 截断。剩余 297 份中选择被这些文章引用或指向目录中其他论文的 177 份。保留正文全文，无长度裁剪。纳入摘要、章节、段落、表和图注的可提取文字。不含图片、外部附件、评审副文和独立文末书目。按正文 bibr 标记的 rid 回查原书目 DOI，或用 PMID 和冻结目录补齐，在原位置附加可检索的 DOI。首段为论文自身 DOI 和标题。字符位置是该投影的坐标，不能代替出版社版面。只有原文已有的引用标记才能生成这条边。自动连接依赖 XML 完整性，并不验证作者的论证。

最终 7,475,465 个投影字符、21,797 个索引段，186 条库内有向引文。固定清单含入库批次、投影 SHA-256、目录映射、异常条目和问题，无论文全文。每道题的材料可由 PMCID 在 Europe PMC 上查阅。获取当前版本如与固定投影摘要不同，复跑会拒绝漂移。

## 问题与对照

沿正文引用取 A→B→C，排除环和 A 对 C 的直引。按三元组哈希顺序选取独立起点与不同的有序目标对。41 组共用 56 篇目标论文，部分中间点或终点重复。根据 B、C 标题手工拟写英文问题，由本轮助手改述，不给 DOI，不将问题插入索引。两个目标主题都在题中，属于已知资料找回任务。未使用真实用户日志，未人工核查每个词义。

错误起点优先取与 A 标题词集最相近且有二跳链的其他论文，同分看出度差与哈希次序。要求给定图的一跳和两跳均到不了 B、C，保持查询和目标不变。共 26 个不同的替换起点。这些起点仍有自己的真实引文。只测路径对指定问题的适用性，不测是否存在物理引文。也不覆盖只有半条链正确的情况。

## 成本与质量

一次处理返回前五篇与至多两条二跳路径。每个引用按完整 ref 去重。只有读取了返回的匹配段才算读到那份文档。只有两步的四个端点全部纳入阅读、原文中 DOI 可复核且方向和文档序列均正确才算核完路径。一次命中两篇且核完金标路径算同时全中。路径的身份段不能自动代替匹配段。单列未受预算限制的排名命中与真正读到的命中。成本为给读者安排的不同原段数及其原文字符总数，不是测得的人类阅读时间、模型 token 或 SDK 内部扫描成本。

| 方法 | 阅读规则 |
|---|---|
| text | 不提供路径，只读问题检索前五，作为错误起点下的文档参照 |
| docs13 | 上一轮 linked，先读五个匹配段，再核验所有返回路径，最坏十三段 |
| docs7、docs9 | 先读文档，剩余预算整条纳入路径 |
| route7、route9 | 先核验第一条路径，再优先读其节点的匹配段，最后按原顺序补文档和能完整放下的路径 |
| linked7、linked9 | 旧关联排名加新阅读计划，用于分离预算分配效果 |
| adaptive7、adaptive9 | 新起点判断加新阅读计划 |

每个候选策略在同一个可见快照上计算，评分器不向实现提供金标。所有读段必须来自返回榜单，单题不能超限。错误起点统计仍建议核验任意路径的题数、文本命中损失和原段成本。正常起点统计被拒绝的正题数，防止全拒绝拿高分。

**预定主比较**为 adaptive9 相对 docs13。分别要求 BM25 和固定 BGE 混合检索的正常题平均段数至少下降 15%，且总字符减少。读到的文档命中、精确路径、同时全中各最多下降 5 个百分点，分别允许少 4 份、2 题、2 题。错误起点建议复核路径的题数至少减半，文档命中不低于 docs13。另列七段压力测试、同预算强对照和全部未通过项。这是工程决策线，小样本不作统计等价或普遍有效的声明。

## 复跑

在工作树根目录准备 DATA、RUN 和[固定模型](retrieval.md)。通过下方示例只下载清单内入库的开放论文。必要时重试失败的 XML，不能忽略摘要差异。

```sh
python3 -c 'import json; print(*json.load(open("scripts/reading_tasks.json"))["hashes"], sep="\n")' |
while read -r id
do
  curl -fSL "https://www.ebi.ac.uk/europepmc/webservices/rest/$id/fullTextXML" -o "DATA/$id.xml"
done
python3 -IB scripts/prepare_reading.py DATA
export OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
python3 -B scripts/bench_reading.py DATA > RUN/bm25-old.json
python3 -B scripts/bench_reading.py DATA --model MODEL_DIR > RUN/bge-old.json
```

新策略两条命令分别追加 --trial，输出名改为 bm25-new.json 和 bge-new.json。实测为节省 CPU 编码时间在同一组固定文档索引上依次重开读者。脚本默认每次新建临时库，批次顺序与实测一致。
