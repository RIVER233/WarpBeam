# Deliver a claim and revisit its evidence · 交付物复核与来源回放

[Guide directory · 使用指南](../README.md) · [Portable records](agent-records.md) · [Runnable example · 合成示例](../../examples/history.py)

A report quotes 23 ms. A correction changes it to 32 ms. The author wants to know which claims need another look, even if the original is no longer searchable. Run `python examples/history.py` with WarpBeam installed. It creates temporary data, checks the affected claim and rebuilds the corrected source with the same citation.

以下操作仅供可信所有者在私有目录执行。示例把试验耗时从 23 ms 修正为 32 ms，先复核原报告，再从快照和增量重建来源。已安装 WarpBeam 时可运行 `python examples/history.py`，全程使用临时合成资料。三个任务可单独使用。

## 1. Pin and compare · 固定交付依据

Start with a trusted vault backup and a sealed `knowledge/1`, `knowledge/2` or `knowledge/3` file from `pack_asset`. The asset explicitly lists the evidence used. Keep both private. Add the same `--note ID` on both calls to check an existing owner note registered with `graph_view.register`. The note and asset must belong to one domain. The owner chooses the pairing.

```sh
warpbeam --home LIB vault backup DELIVERY
warpbeam history pin DELIVERY claim.json
# Save the returned pin independently with the report.
warpbeam --home LIB history review DELIVERY claim.json --pin PIN
```

The pin binds the vault manifest, asset digest and optional note ID. It cannot authenticate authorship or prove when a report was written. `delivered` and `current` show audit results and review versions without quotations. `current` means the recorded dependencies still check out. Unchecked selectors and derivations remain unchecked. See [edition comparison](editions.md) for project applicability dates.

交付时另存快照、封装记录和返回的 `pin`。记录可以含多来源、条件、单位和异议。若登记了图笔记，两次都传同一 `--note ID`。原引用无法定位或笔记没有固定在已认可的审阅版本时，固定失败。复核返回两侧的核验结果。查看 `current.audit.review` 找受影响主张，`current.audit.current` 找仍可定位的依据，`links` 对照审阅版本。仅改判也会触发复核。退出码 5 表示需要复核，其他错误也不能视为通过。结论是否成立仍由研究者判断。原位外部对象需回到宿主核验，备份不保存其原件。

### A corrected unit and a future edition · 单位修正与新版生效

A report compares a measured delay with a limit extracted from a specification. Start with the delivered record. Check the table, the review decision and the effective date separately. A source replay alone cannot reconstruct an unrecorded interpretation.

一份验收报告引用了规范 A 的表格和独立试验 B。提取器把微秒识别成了毫秒。原 PDF 的摘要没变，审阅人随后撤回了对换算的认可，新版规范将在下月生效。接手时可以逐项复核。

| 变化 | 去哪里查 | 对报告的影响 |
| --- | --- | --- |
| 提取单位改正 | 对照[派生记录](../../examples/derived_evidence.py)、原表位置和旧提取结果 | 重算用到该数值的判断。若旧表未留存，标明无法复现当时的换算。 |
| 审阅意见改变 | 若交付时固定了笔记，比较两侧的审阅版本和异议 | 原句仍可定位。采用该解释的结论需要重新审阅。 |
| 试验 B 没变 | 按当前权限回读试验记录和条件 | 保留测量结果。仅凭测量无法决定是否合规。 |
| 规范 A 发布新版 | 核对[项目采用时间](editions.zh-CN.md)与报告适用日期 | 把下月要复核的判断单列，避免用新标准改写旧报告。 |

这是人工复核示例。系统只能追踪已登记的依赖。仅需回答“交付时用了什么”时，先保存交付记录与固定凭据。确有重建来源的需求且允许留存旧内容时，再启用下节的日志。

## 2. Retain publications · 按需保留发布历史

Only enable this on an existing managed domain where retaining old content is permitted. It stores additional copies of new source payloads, including PDFs, in SQLite. Withdrawal removes the live text from search but retains journal bytes. Backups include that journal. Do not enable it on a domain that requires erasure on withdrawal.

```sh
warpbeam --home LIB history enable --domain trial
warpbeam --home LIB vault backup BASE
# Publish approved changes through the usual managed import workflow.
warpbeam --home LIB history log --domain trial --after 0
warpbeam --home LIB history export BASE DELTA --domain trial
```

Each committed publication receipt has one position in this domain. Retrying the same intent reuses its receipt. A separately approved duplicate has its own receipt at the same document revision. `log` returns up to 50 entries. Continue after the last entry's position. Export writes the interval after BASE up to the observed position. Save the returned `sha256` independently. Each export is cumulative from its specified base. Choose a new backup periodically to shorten the interval.

只在允许留存历史正文的受管域显式启用。首次启用不追补过去，先备份再开始变更。可将启用后的同一份快照同时用作交付依据和回放起点。日志与发布回执同事务写入，位置按域递增，区别于文档版本号和版次生效日。重复启用沿用已有序列。导出包含来源、回执及绑定元数据，可能含文件名和敏感摘要。另存可信摘要和异地副本，在清理前做恢复演练。

## 3. Recover one domain · 隔离恢复单个域

```sh
warpbeam --home RECOVERED history replay BASE DELTA --sha256 SHA256
# Optionally select a position between the exported start and end, inclusive.
warpbeam --home EARLIER history replay BASE DELTA --sha256 SHA256 --until POSITION
```

Use trusted, immutable inputs and a **new directory** each time. The owner CLI verifies the baseline, stream, sequence, payloads used and original import projection. Native PDF extraction needs the optional PDF reader. A different projection stops recovery. A failed run leaves the destination unpublished. Retry from the baseline. No model calls or network requests are required.

恢复仅包括该域的来源版本、撤回水位、导入绑定与回执，重新构建发布时的词法索引。输出域暂停受管发布，没有旧授权、待审队列、图、笔记本、向量、原位文件或后续单独运行的解析结果。完整备份仍用 `vault restore`。旧位置可能含后来撤回的材料。对照当前删除、撤回和权限记录后再决定是否开放，无法确认时保持隔离。不要将旧库直接交给 Agent。

| Result | Owner action · 处理办法 |
| --- | --- |
| `delivery_mismatch` | Check the exact snapshot, asset, note and independent pin. 核对交付时保存的组合。 |
| `history_gap` / `history_fork` / `baseline_mismatch` | Check the stream and base. Never splice branches. 找回配套基线和完整区间。 |
| `delta_mismatch` / `digest_mismatch` / `invalid_object` | Recover intact files from a trusted copy. 从可信副本找回增量清单或原始对象。 |
| `projection_mismatch` / `pdf_unavailable` | Check the original extraction environment. 核对发布时的提取环境，不能用近似分段替代原引用。 |

**Retention · 留存边界** — To stop retention and remove this local journal, use `warpbeam --home LIB history forget --domain trial --stream STREAM` with the exact stream identifier from `history log`. This removes the live journal for that domain, including changes not yet exported. It leaves current sources, receipts, snapshots and exported copies intact. This is a logical deletion. 再次启用将开始新序列，需要新基线。历史入口仅限所有者，普通 SDK 与 MCP 读取仍按当前授权核验，失效引用不会自动改指新版本。
