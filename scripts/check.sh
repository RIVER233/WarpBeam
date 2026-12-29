#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
# The broker starts an isolated (-I) child, which ignores PYTHONPATH.
# Use a disposable interpreter so both processes see this checkout first.
"${PYTHON:-python3}" -IB - <<'PY'
from pathlib import Path
from importlib.util import find_spec
import shutil
import site
import subprocess
import sys
import tempfile
import venv

with tempfile.TemporaryDirectory() as folder:
    env = venv.EnvBuilder(with_pip=False, symlinks=True)
    env.create(folder)
    python = Path(folder) / "bin/python"
    packages = subprocess.check_output(
        [python, "-IBc", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        text=True,
    ).strip()
    paths = [str(Path.cwd() / "src"), *site.getsitepackages()]
    if any("\n" in path or "\r" in path for path in paths):
        raise ValueError("invalid source or package path")
    (Path(packages) / "checkout.pth").write_text("\n".join(paths) + "\n", encoding="utf-8")
    result = subprocess.call([python, "-IB", "scripts/check.py"])
    # Keep the core run independent. Only a full checkout has this optional project.
    companion = Path.cwd() / "extras/management"
    if result == 0 and (companion / "pyproject.toml").is_file():
        # The Parquet worker only mounts this disposable prefix. A .pth pointing
        # outside it works for discovery but cannot supply the isolated engine.
        arrow = find_spec("pyarrow") if sys.platform == "linux" else None
        if arrow is not None:
            source = Path(arrow.origin).parent
            if source.name != "pyarrow" or not arrow.submodule_search_locations:
                raise RuntimeError("expected an installed pyarrow package")
            shutil.copytree(source, Path(packages) / "pyarrow",
                            symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        (Path(packages) / "management.pth").write_text(str(companion) + "\n", encoding="utf-8")
        result = subprocess.call([python, "-IB", Path.cwd() / "scripts/check.py"], cwd=companion)
    raise SystemExit(result)
PY
