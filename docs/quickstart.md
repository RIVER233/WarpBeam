# Check your first citation

[中文](quickstart.zh-CN.md) · [Setup](setup.md) · [Tool selection](capabilities.md)

In a fresh Python 3.11–3.13 environment with SQLite FTS5, install the text core from PyPI. It has no third-party runtime dependencies.

```sh
python -m pip install warpbeam==0.4.1
```

**Offline installation** — Download the text wheel and SHA256SUMS from [v0.4.1](https://github.com/RIVER233/WarpBeam/releases/tag/v0.4.1). Match the wheel digest with `Get-FileHash .\warpbeam-0.4.1-py3-none-any.whl` in PowerShell or `sha256sum warpbeam-0.4.1-py3-none-any.whl` on Linux.

```sh
python -m pip install --no-index --no-deps ./warpbeam-0.4.1-py3-none-any.whl
```

After either installation, run the following commands.

```sh
warpbeam --version
warpbeam --pretty demo --report
```

Look for `withdraw_south`. Only `south` and `both` require review. To try your own revision, save the following as `trial.py` and run `python -IB trial.py`. The trusted owner and the reader share one process for this example. All data stays in a temporary library.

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

The result identifies `pass` and item 0. The measurement still resolves. Check the new specification before recording another verdict. WarpBeam checks only the dependencies you supply.

To use your own files, follow [reviewed intake](guides/library.md). Keep the owner shell separate from the agent. Grant just the needed documents, inspect `tools/list` and verify a citation from the actual client.
