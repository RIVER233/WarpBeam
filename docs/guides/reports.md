# Check a report before sharing it

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

Run `python examples/check_report.py` from an installed checkout. The
[example](../../examples/check_report.py) uses the CLI in a temporary directory
and never prints a bearer token. Update one source. The review list contains
`first` and `comparison`. The second source remains current.

For an offline install, copy a verified wheel to the target machine, activate
a clean Python 3.11–3.13 environment and run
`python -m pip install --no-index ./warpbeam-0.4.1-py3-none-any.whl` for the 0.4.1 build.
Check `warpbeam --pretty doctor` and run `warpbeam --pretty demo --report`.
The wheel contains the demo. The HTML page and example scripts ship in the
checkout and source archive.

## Before sending a draft · 交付前核对

Take one consequential sentence from the draft. For “the measured 4 ms meets the 5 ms limit”, record both the test and the applicable specification. Keep the measured value as a separate claim. If the specification changes, the measurement can still stand while the comparison needs review. Run the [offline example](../../examples/impact.py) with `python -B examples/impact.py` from the repository root.

提交报告前，挑一句一旦写错就会改变决策的话。对“实测 4 ms，符合 5 ms 上限”，把实测和规范分别登记，再让合规判断依赖两者。逐项回答以下问题。

| 问题 | 如何核对 | 可能的结论 |
| --- | --- | --- |
| 原文还能定位吗？ | 用当前读者授权回读原句、单位、表头和版次。外部命中先做[来源映射](../../examples/external_hits.py)。 | 能找到“5 ms”，但它只适用于室温。 |
| 解释获得认可了吗？ | 查[审阅记录](library.md)和适用条件，保留异议。 | 审阅人接受室温解释，对高温外推仍有异议。 |
| 主张成立吗？ | 核对试验条件和独立证据，列出能推翻结论的观察。 | 4 ms 来自室温试验，高温合规仍缺实测。 |

一次性核查可以到此为止。若结果会被复用，再[固定交付依据](history.md)。把文献管理器导出的材料或工程仓库中的规范接入时，保留原系统的稳定标识、版次和原件。可先用[原位读取](../../examples/local_evidence.py)或[受管导入](library.zh-CN.md)。读取许可不自动授予写回、批准关系或向其他服务发送正文的权限。

## Durable quotes and dependencies

WarpBeam 0.4.1 accepts `anchor/1` items in `audit_report`, `audit_evidence` and `pack_asset`. Obtain each anchor from `locate_evidence` using the [reader SDK](../reference/sdk.md) or MCP with `--continuous`. Save the anchor alone in its item. An optional `citation` in the location result belongs to a specific retrieval window.

```python
with wb.reader(token) as reader:
    items = [{"anchor": reader.locate_evidence(ref, quote=quote)["anchor"]}
             for ref, quote in [(spec_ref, "5 ms"), (trial_ref, "4 ms")]]
    claims = [
        {"id": "measurement", "requires": [1]},
        {"id": "fit", "requires": [0], "depends_on": ["measurement"]},
        {"id": "summary", "requires": [], "depends_on": ["fit"]},
    ]
    receipt = reader.audit_report(items, claims)
```

An anchor or a claim dependency selects `report/2`. It adds `basis`, the complete set of evidence indexes per claim. A new specification puts `fit` and `summary` in `review` with index 0. The measurement still has current evidence. Keep the original manifest to reproduce the report digest. Changing search projections can change the snapshot ID without changing the manifest or verdict.

首次核验会读取原件并校验批准的正文。同一授权、同一只读连接可复用最近一篇正文，每次仍核对权限、版次、范围和引文摘要。更换切片或向量空间后锚点继续有效。同版重解析改变正文表示时返回 `representation_changed`。换版或撤回后须复核受影响判断。对已固定的报告，指定生效替代版后，任意范围的引文会标为 `review_anchor`，需人工核对新位置。

## Trace a dependency

Pass `explain={"claim": "summary", "index": 0}` to `reader.audit_report(items, claims, explain=...)`
or include the same object as `explain` in the MCP or CLI request. In the example above,
`explanation.path` is `["summary", "fit"]`. The last claim directly requires item 0.
The index must belong to the selected claim's basis. Ties between shortest paths
follow the declared dependency order. The status describes that item alone.
The report digest and review list stay unchanged. Omit the selector when pinning.

## Capture a passage reference

1. Import documents into a trusted home using the [source contract](../reference/source.md).
   Keep the same domain and document ID across revisions. Ingest each update,
   including withdrawals. An edit to a file outside the store has no effect.
2. Obtain `wb1:` references from `search` and confirm their text with `resolve`.
   Record opaque claim IDs next to the corresponding sentences in your draft.
   Keep the manifest alongside the report version in private storage.
3. Replace both placeholders below. Item indexes start at zero. Here the
   comparison depends on both passages. The second claim only needs item 1.

```json
{
  "items": [{"ref": "FIRST_WB1_REFERENCE"}, {"ref": "SECOND_WB1_REFERENCE"}],
  "claims": [
    {"id": "comparison", "requires": [0, 1]},
    {"id": "second", "requires": [1]}
  ]
}
```

For a quote, add `start`, `end` and `sha256` together to its item. In Python,
use `hashlib.sha256(text[start:end].encode("utf-8")).hexdigest()` with the
exact `resolve` text. Use Unicode code point offsets with an exclusive end.
Whitespace-only spans fail. Any revision of the document invalidates the old
reference, even if the cited span is identical.

## Check

Issue a [reader grant](../reference/access.md) for only the documents needed. Pass the
secret to the trusted launcher in `WARPBEAM_TOKEN`. Keep secrets out of
command arguments, repositories, logs and model prompts. From that environment
run the following command on the machine holding the database.

```sh
warpbeam --home ./study --pretty audit-report < report.json
```

New `agent setup` and `agent connect` reader profiles expose `audit_report`
by default. A plain token launch needs `mcp --discovery` or a suitable
`--graph` connection. Check [the live catalog](../capabilities.md) and pass
the same JSON object. A completed check that
needs review is a successful tool call. Inspect `structuredContent.status`
before proceeding. CLI callers should stop on **every nonzero exit**.

| Result | Meaning |
| --- | --- |
| `current` · exit 0 | All submitted references passed for this snapshot. |
| `needs_review` · exit 5 | Inspect `issues` for item index and reason. `review` gives the affected IDs and indexes. |
| Error | No verdict. Out-of-scope items deny the entire request. Check grants and input before retrying. |

For the example above, when only item 0 goes stale the relevant fields are

```json
{"issues":[{"index":0,"status":"stale"}],"review":[{"id":"comparison","indexes":[0]}]}
```

The `report/1` and `report/2` results also include `total` (item count), `claim_count`,
`snapshot_id`, `manifest_sha256` (items) and `report_sha256` (items and
claims). Digests use Python `json.dumps` with sorted keys, ASCII escapes,
compact separators and unchanged list order, then UTF-8. These identify the
supplied data. They provide no signature or binding to your actual draft.
Save the reviewed mapping with every revision. A reader cannot approve claims.
Re-read the new passage and record a new reference only after review.

## Limits and counterexamples

- Send 1–64 items and 1–64 claims. Every item must be used. Each claim
  needs distinct valid indexes in `requires` or an acyclic list of claim IDs in
  `depends_on`. Use `requires: []` for indirect support only. Give each claim a unique ID matching
  `[A-Za-z][A-Za-z0-9_-]{0,47}`. CLI input is one UTF-8 JSON object up to
  65,536 bytes. The MCP envelope also counts toward its frame limit.
- One request reads one authorized snapshot. Separate batches may observe
  different revisions. The check uses only the dependencies you declare.
  Alternative support, semantic entailment and study independence need review.
- A claim that says “both sites were warmer” can pass every version check
  even though the fictional sources say “cooler”. Keep the wording review.
- [impact.py](../../examples/impact.py) builds 27 temporary homes. Each input
  has one short passage per source, so the entire snippet fits. The content
  policy compares each source's live snippet with the original at the same
  document ID. The whole-report policy flags every claim after any change.
  An independent set intersection gives expected results for all seven
  nonempty subsets. The page shows four of those claims. This test cannot
  establish retrieval quality, prevalence of errors in real reports or
  superiority over another project.

Return to the [quick start](../../README.md) or see the [journal workflow in Chinese](../research/hypotheses.zh-CN.md).
