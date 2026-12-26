#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
# The broker starts an isolated (-I) child, which ignores PYTHONPATH.
# Use a disposable interpreter so both processes see this checkout first.
"${PYTHON:-python3}" -IB - <<'PY'
from pathlib import Path
import site
import subprocess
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
        (Path(packages) / "management.pth").write_text(str(companion) + "\n", encoding="utf-8")
        result = subprocess.call([python, "-IB", Path.cwd() / "scripts/check.py"], cwd=companion)
    raise SystemExit(result)
PY
