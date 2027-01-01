"""Check both exact distributions on a public index and exercise a clean install."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import urlopen
import venv


def check(index, version, dist):
    base = f"https://{index}"
    wheel = f"warpbeam-{version}-py3-none-any.whl"
    expected = {name: hashlib.sha256((dist / name).read_bytes()).hexdigest()
                for name in (wheel, f"warpbeam-{version}.tar.gz")}
    for attempt in range(12):
        try:
            with urlopen(f"{base}/pypi/warpbeam/{version}/json", timeout=20) as response:
                files = json.load(response)["urls"]
        except HTTPError as error:
            if error.code != 404:
                raise
            files = []
        if len(files) >= 2:
            break
        time.sleep(5)
    if len(files) != 2 or any(f["yanked"] for f in files) or {
        f["filename"]: f["digests"]["sha256"] for f in files
    } != expected:
        raise RuntimeError("Index does not match both release artifacts")
    with tempfile.TemporaryDirectory() as tmp:
        env = Path(tmp) / "venv"
        venv.create(env, with_pip=True)
        bindir = env / ("Scripts" if sys.platform == "win32" else "bin")
        python = bindir / ("python.exe" if sys.platform == "win32" else "python")
        cli = bindir / ("warpbeam.exe" if sys.platform == "win32" else "warpbeam")
        req = Path(tmp) / "requirements.txt"
        req.write_text(f"warpbeam=={version} --hash=sha256:{expected[wheel]}\n", encoding="ascii")
        subprocess.run([python, "-Im", "pip", "--isolated", "install", "--disable-pip-version-check",
                        "--no-cache-dir", "--index-url", base + "/simple/", "--no-deps",
                        "--only-binary=:all:", "--require-hashes", "-r", req],
                       text=True, check=True, cwd=tmp)
        if subprocess.check_output([cli, "--version"], cwd=tmp).strip() != f"warpbeam {version}".encode():
            raise RuntimeError("Unexpected CLI version")
        result = subprocess.check_output([cli, "--pretty", "demo", "--report"], cwd=tmp)
        if b"withdraw_south" not in result or not json.loads(result)["revoked"]:
            raise RuntimeError("Unexpected demo output")
    print(index, version, "checksums, install and withdrawal demo OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("index", choices=("test.pypi.org", "pypi.org"))
    parser.add_argument("version")
    parser.add_argument("dist", type=Path)
    args = parser.parse_args()
    check(args.index, args.version, args.dist)
