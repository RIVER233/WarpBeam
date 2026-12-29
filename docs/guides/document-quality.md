# 解析配置、证据复核与回退

[Guides · 使用指南](../README.md#guides) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

使用 [Agent 部署](../../README.zh-CN.md) 时指定的同一个 `--home`。以下命令用 LIB 代表绝对库路径。上传与增额属于所有者操作，普通读者和管理型 MCP 都不能读取解析密钥或直接调用付费解析。

## 配置与隐私

运行 `warpbeam --home LIB gui`，进入「文档解析」。内置解析、MinerU、Docling Serve 和 Mistral OCR 共用一个入口。切换服务或地址后需要重新配置凭据。保存不会测试上传。

无桌面的可信 Agent 可执行 `warpbeam --home LIB parser-config docling --base-url http://127.0.0.1:5001`。使用 Windows 凭据管理器中的 `WarpBeam/MinerU` 时，安装 pywin32 后选择 `parser-config mineru --windows-credential`。也可让本地密码管理器直接将密钥通过私有管道交给 `parser-config mineru --key-stdin`。不要把密钥放进对话、命令参数、日志或仓库。直接保存的凭据以明文保存在私有库的 `services.json`，请限制目录访问权限。

## 先查缓存

内置 PDF 解析在同一次读页中提取正文与文字坐标。坐标是近似位置，图例和扫描图中的数字仍需查看原页。
预览和确认会分别校验原件与版本。已知物理页时可用 [read_page](../reference/read-page.zh-CN.md)
取出该页的可引用段落。返回空列表时请先核对封面、参考文献截断和 OCR 状态。

### 看懂原件的逐页诊断

所有者可在文件预览或 `quota inspect` 中查看 `quality.pages[].flags`。普通读者的 `read_page` 只返回授权范围内的索引段，无法从空结果推断失败原因。

| 标记 | 含义与处理 |
| --- | --- |
| `parse_limit` | 原生提取在这一页触及解析器上限。所有者预览停止提取，保留此前可用的段落。 |
| `not_extracted` | 上限触发后的页尚未提取，是否有正文仍未知。可与触发页一起检查原图、显式 OCR 或导入匹配原件摘要的离线结果。 |
| `repeated_text` | 多页文件每页只有同一段非空短文本，可能只有版权行。核对原图。该提示保留原文和覆盖统计，不自动请求 OCR。 |

直接写入的严格入口仍拒收超限 PDF。损坏、加密等错误仍可能阻止所有者导入。确认前请复核覆盖范围，确认时会重新校验附件、正文和版本。对已触发上限的原件，补录时保留外部提供的坐标，缺失坐标留空，避免为推测位置再次触发上限。

在同一所有者会话中，最后确认的待修复 PDF 可为紧接着的结构化导入提供定位数据。仅在文档、版本和原件摘要都相符时复用。数据受大小限制，仅在内存保留一次，超过限制或另开进程会按原流程重新定位。此优化不跨预览与确认复用解析结果。

从 MCP `list_documents` 取出文档 ID、revision、sha256。下文的 DOC、REV、SHA 和 RESULT 均需替换成该文件的实际值。先检查本机预算与缓存，命中后直接复用。

~~~sh
warpbeam --home LIB quota status
warpbeam --home LIB quota cached --domain papers --doc DOC --revision REV --sha256 SHA
warpbeam --home LIB quota apply --domain papers --doc DOC --revision REV --sha256 SHA --result-sha256 RESULT
~~~

`apply` 只使用缓存，需先复核 `result_sha256` 和质量摘要。重复使用相同文件、资料域和解析配置可以命中缓存。切换配置或来源改版后重新核对。不要把未完成的请求当作缓存缺失。已取得可恢复批次的 MinerU 请求用 `quota resume`，保留来源参数和 `--max-pages`。

## 需要重新解析时

新库默认 MinerU 额度为零。用户同意上传具体原件及预算后，所有者才可用 `quota set --jobs JOBS --pages PAGES` 设置累计限额，再对单个文件使用 `quota prepare --domain papers --doc DOC --revision REV --sha256 SHA --max-pages PAGES --confirm-upload`。MinerU 仅允许官方目的地。Docling 或 Mistral OCR 需要在 `quota` 后、子命令前加 `--provider docling` 或 `--provider mistral_ocr`，并在 `prepare` 后显式给出与配置一致的 `--destination URL`。准备结果不会自动替换索引。

## 离线处理

- `quota local --domain papers --doc DOC --revision REV --sha256 SHA --result-file FILE` 预览本地 JSON 或 ZIP，输出包含原文差异，请仅在可信本机查看。也可将 `--result-file FILE` 改为 `--ocr chi_sim+eng`，需要本机 pdftoppm、Tesseract 和相应语言包。
- 人工复核页码、数字、公式和引用后，重复同一命令并附加 `--apply-digest DIGEST`。结果变动时拒绝写入。
- `quota inspect --domain papers --doc DOC --revision REV --sha256 SHA` 返回当前解析 ID 和逐页质量。原生导入或回退到原生文本时 ID 为空，按需从原件复查，缺少可选 PDF 依赖时质量为空。将 `inspect` 换成 `rollback` 并附加 `--parse-id ID` 可回退上一份投影。修改索引可能使旧引文失效，先备份，再用 `audit_report` 核对受影响结论。

### 文件能打开，中文搜不到

1. 在原页选一个能辨认的短词，检查 `quality.pages`。原生 `covered` 统计通过文字层检查的页数，`passages` 才是分段数。参考文献等页面可能有文本但没有索引段。英文能搜到也不能证明中文可读。
2. `unmapped_cid` 表示本页使用了缺少 Unicode 映射的 Adobe-GB1 Identity 字体，字形编号可能被读成无关字符。此标记加入 `ocr` 建议页，保留原生段落供比较，不自动覆盖。检测仅覆盖这类字体，仍需抽查表格、符号与正文。
3. 先预览已有的离线解析结果，或显式用 `--ocr chi_sim+eng` 重识别建议页。OCR 按行合并相邻汉字，保留数字和单位边界。若映射异常页没识别出汉字，预览返回 `ocr_failed`，当前索引不变。检查 `low_confidence`、变化页和关键数字后再确认摘要。应用后用原短词复查物理页和引文，结果不可靠时按当前解析 ID 回退。

### PaddleOCR-VL-1.8

PDF 文字层可用时，优先直接提取。需要视觉识别时，可在本地手动导出整份 PDF。Paddle 是可选组件，普通安装和导入不会拉取权重或启动模型。原有 MinerU 配置不变。按编号引用公式时，参见[四页实测与选型](../research/paddleocr-vl.md)。

**图形界面**　使用安装了可选组件的 Python 环境启动 `warpbeam --home LIB gui`，打开「文档解析」下方的「本地导出」。未安装时点击「安装说明」查看步骤。选择两个模型的共同父目录，点击「选择 PDF 并导出」，选择原件和一个新的 JSON 文件名。导出使用第一张 GPU，不上传 PDF，不修改上方的服务配置或密钥。等界面显示导出成功后，直接执行下方第二条命令预览。模型目录只在当前窗口中保留。

**手动安装和命令行导出**

1. 建议使用独立 Python 环境。先按本机显卡和驱动安装相互兼容的 `torch` 与 `torchvision`，再在包含此功能的 WarpBeam 仓库根目录执行 `python -m pip install '.[paddle]'`。该选项包含 `pypdf` 和用于渲染的 `pypdfium2`，无需另装 Poppler。
2. 预先下载 [PaddleOCR-VL-1.8](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8) 和 [PP-DocLayoutV4_safetensors](https://huggingface.co/PaddlePaddle/PP-DocLayoutV4_safetensors) 的完整模型文件，分别放入 `DIR/PaddleOCR-VL-1.8/` 和 `DIR/PP-DocLayoutV4_safetensors/`。下方 `DIR` 指这两个目录的共同父目录。
3. 将 `INPUT.pdf` 换成与库内版次完全相同的原件，`OUTPUT.json` 换成尚不存在的私有文件路径。示例使用第一张 GPU。导出只写本地文件，随后用同一份 JSON 预览差异。

~~~sh
python -m warpbeam.paddle_vl INPUT.pdf OUTPUT.json --models DIR --device gpu:0
warpbeam --home LIB quota local --domain papers --doc DOC --revision REV --sha256 SHA --result-file OUTPUT.json
~~~

导出器逐页渲染，目标分辨率为 150 dpi，长边最多 4096 像素，以模型的结构块生成 `paper_schema/1`，保留原件摘要、引擎标识、页码和区域坐标，不附图片二进制。请对照原页检查公式编号、上下标和表格列。确认后，在上面的 `quota local` 命令末尾添加 `--apply-digest DIGEST`，把 `DIGEST` 换成预览返回的 `digest`。无需再次运行模型。

### 可选的 vLLM 加速

在「文档解析 → 本地导出」点「启动 vLLM」，等状态显示就绪后点「选择 PDF 并导出」。加速模式直接使用 Linux 环境的固定模型目录，普通模式的模型选择不会变。可以连续导出多个文件。点「停止 vLLM」释放显存，回到普通导出。每次打开 GUI 都默认关闭。启动中可以取消，导出时请等当前文件完成再停止。关闭窗口会通知本窗口的服务退出，正在处理的文件会先完成。异常退出后检查结果文件，重试时用新文件名。

Windows 使用 WSL 的 Ubuntu 发行版。请选择 Ubuntu 能通过 `wslpath` 访问的本地盘绝对路径，避免网络共享。PDF 与输出路径仅传给本机子进程，推理服务使用 Linux 回环地址、随机端口和本次会话的密钥。应用仍需复核 `quota local` 预览。输出标识为 `PaddleOCR-VL-1.8+vllm`。此模式不切换 MinerU 配置，不设置开机服务，不自动安装或下载。

**仅在需要加速时准备以下环境。** 在 Ubuntu 的 WarpBeam 仓库根目录，用 Python 3.12 建立两个独立环境。先确认 `nvidia-smi` 可用。测试使用 GPU 版 PyTorch 2.11.0 + torchvision 0.26.0（CUDA 12.8）做版面分析，vLLM 自行匹配另一套 PyTorch。仅安装常规 WarpBeam 或 `[paddle]` 不会安装 vLLM。

~~~sh
root="$HOME/.local/share/warpbeam"
python3.12 -m venv "$root/paddle"
python3.12 -m venv "$root/vllm"
"$root/paddle/bin/python" -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cu128
"$root/paddle/bin/python" -m pip install '.[paddle]'
"$root/vllm/bin/python" -m pip install vllm==0.19.0
~~~

将上节两份模型放在 `$root/models/` 下，保留两个目录名。vLLM 必须从可信本地目录加载自定义处理器，会执行模型代码。仅使用已核验的 [PaddleOCR-VL-1.8 官方固定版本](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8/tree/7ce6ff8e4aac449e61f6086641912161b09216ae)，包括配置、图像处理和处理器 Python 文件。不要指向文档目录或来自不可信方的模型。Linux 原生 GUI 使用上述 paddle 环境启动。Windows GUI 与 Ubuntu 的 WarpBeam 应来自同一版本。

若启动失败，检查发行版名称、两个环境、模型目录、可用显存和磁盘空间。可以继续使用普通导出。单页和批量选择参见[加速实测](../research/paddleocr-vl.md#vllm)。

## 已有解析的交换格式

将当前 PDF 的 SHA-256 从 `list_documents` 复制到结果清单。仅在能核实文件来源时进行绑定。匹配摘要只能检查声明的原件身份，无法证明内容正确。

~~~json
{
  "schema": "paper_schema/1",
  "source_sha256": "替换成原件的64位小写十六进制摘要",
  "blocks": [
    {"type":"title","page":1,"text":"# Results"},
    {"type":"table","page":1,"text":"<table><tr><th>ID</th><th>Force</th></tr><tr><td>A</td><td>12 N</td></tr></table>"},
    {"type":"formula","page":1,"text":"$$F = 12 N$$","bbox":[0.1,0.5,0.8,0.6]}
  ]
}
~~~

本版接受上述 Paper Schema 子集。块类型为 text、title、table、formula、figure。page 从 1 开始，bbox 为左上、右下相对坐标。可选 headers 为列名数组，image_key 指向顶层 assets 对象的相对路径键，值为图片的 Base64。仅使用 PNG、JPEG 和 WebP。没有唯一图像绑定时同页图片只作为候选。

MinerU ZIP 支持唯一的 `*_content_list_v2.json` 分页数组。外层须与原件页数一致，空页保留空数组。支持段落、标题、行间公式、代码、列表、图片、图表和表格。链接只取文字，图片只读包内相对路径。图注和脚注按原顺序保留。遇到未知块或缺图会报告错误，不猜测页码。V2 的归一化坐标表示页面区域，不能直接当作图片像素。

同时提供两版时沿用唯一的 `*_content_list.json` 旧版数组，保持既有段落引用。page_idx 从 0 开始，bbox 按 0 到 1000 缩放，img_path 相对清单所在目录。支持 text、equation、table_body 和 image_caption 等字段。离线 ZIP 还需唯一的 *_origin.pdf 与原件逐字节一致，或在根目录提供如下清单。存在多种绑定时必须全部一致。在线响应使用本次上传任务绑定，同时核验任何随包原件或清单。

~~~json
{"schema":"mineru/1","source_sha256":"原件摘要"}
~~~

JSON 或 ZIP 最多 12 MiB，ZIP 展开总量最多 48 MiB，最多 2048 项，每图最多 6 MiB。拒绝重复、绝对或上级路径、符号链接、加密项、缺失图片和越界页码。只在内存读取需要的条目。复杂跨行表格保持整块。长公式保留整段，受全文上限约束。解析记录中的版本是本地工具、接口或格式版本，云端模型内部版本可能未知。

### MinerU 本地输出的边界

实测 MinerU 4.4.6 的 mineru-kit 本地 Flash 和 Basic 默认 ZIP 带有 structured_content.json。该文件不能直接改名为 Content List V2。生产端可用同次运行的 middle_json.json 经官方 render_content_list_v2 导出分页清单，保留媒体相对路径和原件绑定。WarpBeam 读取导出的 ZIP，无需安装模型。原件摘要只核对来源身份，不证明选框、提取内容或主张正确。
