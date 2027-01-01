# 第一次引用与换版复核

[English](quickstart.md) · [安装与授权](setup.zh-CN.md) · [按任务选工具](capabilities.zh-CN.md)

在带 SQLite FTS5 的全新 Python 3.11–3.13 环境中，从 PyPI 安装文本核心。核心没有第三方运行时依赖。

```sh
python -m pip install warpbeam==0.4.1
```

**离线安装**　从 [v0.4.1](https://github.com/RIVER233/WarpBeam/releases/tag/v0.4.1) 下载核心 wheel 和 SHA256SUMS。PowerShell 用 `Get-FileHash .\warpbeam-0.4.1-py3-none-any.whl`，Linux 用 `sha256sum warpbeam-0.4.1-py3-none-any.whl`，与清单中同名文件的摘要核对。

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.4.1-py3-none-any.whl
```

安装后运行以下命令。

```sh
warpbeam --version
warpbeam --pretty demo --report
```

找到 `withdraw_south`，应只有 `south` 和 `both` 需要重审。再把下方内容保存为 `trial.py`，运行 `python -IB trial.py`。示例在同一进程内模拟所有者入库、读者查证和规范换版，退出后自动清理临时库。

```python
from tempfile import TemporaryDirectory
from warpbeam import WarpBeam

with TemporaryDirectory() as folder, WarpBeam(folder) as wb:
    wb.ingest_text("lab", "spec", 1, "Latency limit 5 ms.")
    wb.ingest_text("lab", "test", 1, "Measured 4 ms.")
    grant = wb.grant("reader", "lab", documents=["spec", "test"])
    reader = wb.reader(grant["token"])
    refs = [reader.search(q)["results"][0]["ref"] for q in ("limit", "measured")]
    print([reader.resolve(ref)["text"] for ref in refs])
    claims = [{"id": "pass", "requires": [0, 1]}, {"id": "value", "requires": [1]}]
    assert reader.audit_report(refs, claims)["status"] == "current"
    wb.ingest_text("lab", "spec", 2, "Latency limit 3 ms.")
    result = reader.audit_report(refs, claims)
    assert result["status"] == "needs_review"
    assert result["review"] == [{"id": "pass", "indexes": [0]}]
    print(result["review"])
```

结果指向 `pass` 和第 0 条引用。实测 4 ms 的原句依然有效。规范上限由 5 ms 收紧到 3 ms，需要重新核对合规判断。系统只检查提交的依赖，漏记的引用不会自动补齐。

接入自己的资料时，按[预览和批准流程](guides/library.zh-CN.md)入库。所有者终端与 Agent 权限分开，只授权需要的文档。在目标客户端检查 `tools/list`，实际回读一条引文。
