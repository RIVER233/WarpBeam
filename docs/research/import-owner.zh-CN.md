# 本地所有者导入实验 · E01–E03

[Research · 研究实验](../README.md#research) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

仅在空目录或停机备份的副本中使用。当前入口为 CLI 和 Python，Agent 令牌不提供复核权限。默认离线。使用可信文件和目录，避免在共享目录处理敏感材料。以下示例从源码运行，也可以将函数体换成已安装的 `warpbeam --home "$HOME_COPY" "$@"`。

## 先预检，再决定是否启用

```sh
WORK=$(mktemp -d)
HOME_COPY="$WORK/copy"
wb() { PYTHONPATH=src python3 -B -m warpbeam.cli --home "$HOME_COPY" "$@"; }
printf 'Blue report\nDOI: 10.1234/one\nObservation A\n' > "$WORK/blue.txt"
printf 'record_key,file,title,doi\nR1,blue.txt,Blue report,10.1234/one\n' > "$WORK/catalog.csv"
wb import preview --domain trial --catalog "$WORK/catalog.csv" "$WORK/blue.txt"
```

预检不创建 home。纸质材料的数字文件默认按 paper 检查。CSV 为 UTF-8，必填 record_key、file，另支持 title、doi、authors、year、edition、rights、study。file 必须是命令显式列出的文件的唯一基本名，逐一对应。每批至多 100 个、合计 128 MiB，每个文件至多 32 MiB。只支持 .txt 和带文字层的 .pdf，后者需要可选 PDF 依赖。扫描件请先在外部识别并人工核对。

文本题名按首个正文行规范化后精确比较。PDF 优先核实内嵌题名能否在首页正文头部完整定位，避免将刊名或引文格式当成题名。内嵌题名无法回读时不得自动放行。DOI 在首面正文的前 1200 字符内检查，截去标准摘要和参考文献标题后面的文字。题名或 DOI 冲突会阻断。缺题名、指定 DOI 未找到、多候选等需补证。不同版面、多栏和非标准分节可能误判。authors、year、rights 等字段只保留供审阅。study 和题名重复仅在同批提示，不自动合并。个人笔记用 `--kind note --key N1` 加单个文件。没有 CSV 或 key 时编号由基本名派生，换名会改变编号，跨次更新请显式指定稳定 ID。

## 启用和发布

**manage 会保护指定域并使之前的计划失效。** 受管域拒绝旧的 ingest、source apply 和 Agent 写入，包括审批旧提案。pause 停止后续发布，保留写保护和当前读权限。重新 manage 后重新暂存。退出实验请切回原 home，不要让其他版本的写入器访问副本。

```sh
wb import manage --domain trial
wb import stage --domain trial --catalog "$WORK/catalog.csv" "$WORK/blue.txt" > "$WORK/plan.json"
item() { python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["items"][0][sys.argv[2]])' "$WORK/plan.json" "$1"; }
ID=$(item id)
PLAN=$(item plan)
wb import inspect "$ID"
# 核对题录、正文样本、授权来源和变更影响后执行
wb import approve "$ID" --plan "$PLAN"
wb import publish "$ID"
wb import receipt "$ID"
wb search Blue --domain trial
```

- `import list` 可加 `--batch`。inspect 可能输出敏感元数据和正文，避免上传日志。预览中的 impact 是当前版本关联记录和登记笔记的计数，不判断语义。ready 表示可以审阅，publication_inactive 说明需要先 manage 再重新规划。
- 错配时用 `import revise ID --plan PLAN --reason "checked cover" --file NEW.txt --title "Correct title"`。也可修订 DOI 或用 `--split NEW_ID` 分配新记录。重试可只给原因。旧项被新计划替代，重新 inspect 和 approve。已绑定文献发生身份冲突时，先核对并显式撤回错误记录，正确记录使用新 ID。
- `import defer ID --plan PLAN` 暂缓或撤销批准。重新参与需 revise。`import discard ID --plan PLAN` 逻辑清除暂存文件内容和元数据。已发布项的暂存副本自动清除。SQLite 页和备份可能保留数据。原件不改写。
- `import publish ID1 ID2` 按项提交。逐项检查 items，部分失败退出 2。中断后以相同 ID 重试，成功回执优先。批准绑定暂存时的题录快照，外部 CSV 的后续修改不会同步。发布重新读取原附件、比对字节并重算投影，写锁内核对受管域状态与基线。文件晚于读取再次变化不会替换已批准的字节。相同内容及绑定重放复用当前修订。
- `import withdraw --domain trial --key R1` 只生成撤回计划，仍需 approve 和 publish。恢复原件也产生新修订。重建图和重新审阅由使用者单独执行。
- 当前未实现自动 OCR、复杂版面修复、完整身份认证、自动清理时限、假设管理或面向不可信文件的解析沙箱。只给本机所有者使用，保管好 home 及暂存文件。参见[目标设计与验收](import-quality.zh-CN.md)。
