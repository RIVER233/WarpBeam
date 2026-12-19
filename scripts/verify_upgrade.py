"""Replay a trusted, locally archived WarpBeam wheel against a fresh installed CLI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile

from verify_dist import check, ROOT


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


DEV3_SHA256 = "be6d325ff5087ecd7450b6493ec73e1ac9bf37f9f59cae623f5bf200444f4cd0"

# Site packages may contain the candidate itself. Load only the verified archive
# and the standard library, then check where the legacy CLI actually came from.
BOOTSTRAP = """
import importlib.util, runpy, sys
wheel, module = sys.argv[1:3]
del sys.argv[1:3]
sys.path.insert(0, wheel)
spec = importlib.util.find_spec(module)
if getattr(spec.loader, "archive", None) != wheel:
    raise RuntimeError("unexpected legacy module origin")
runpy.run_module(module, run_name="__main__")
"""


def previous_demo(previous, original):
    check(checksum(previous) == DEV3_SHA256, "unexpected dev3 wheel digest")
    with zipfile.ZipFile(previous) as archive:
        entry, = [n for n in archive.namelist() if n.endswith("/cli.py")]
    module = entry[:-3].replace("/", ".")
    init = subprocess.check_output(
        [sys.executable, "-IBS", "-c", BOOTSTRAP, previous.absolute(), module,
         "--home", original, "demo"], cwd=original.parent,
        env={"HOME": str(original.parent), "PATH": os.defpath}, timeout=15)
    demo = json.loads(init)
    check(demo["version"] == "0.1.0.dev3", "unexpected legacy version")
    check(demo["ref"].startswith("ef1:"), "expected a legacy reference")
    return demo


def verify(previous, cli, tmp):
    original = tmp / "original"
    env = {"HOME": str(tmp), "PATH": os.defpath}
    demo = previous_demo(previous, original)
    legacy = demo["ref"]
    # The demo process has exited. This is a closed, disposable SQLite database.
    home = tmp / "copy"
    shutil.copytree(original, home)
    db = home / "sources.sqlite"
    before = checksum(db)

    def run(*args, code=0):
        proc = subprocess.run([cli, "--home", home, *args], cwd=tmp, env=env,
                              capture_output=True, timeout=15)
        check(proc.returncode == code, f"unexpected {args[0]} exit {proc.returncode}")
        return json.loads(proc.stdout)

    candidate = run("describe")["version"]
    expected = runpy.run_path(str(ROOT / "src/warpbeam/__init__.py"))["__version__"]
    check(candidate == expected and candidate != demo["version"], "unexpected candidate version")
    for name in ("resolve", "read"):
        check(run(name, legacy, code=2) == {"schema": name + "/1", "status": "unresolved",
                                            "http_status": 422}, "legacy reference disclosure")
    hit, = run("search", "EF-204")["results"]
    ref = hit["ref"]
    check(ref == "wb1:" + legacy.removeprefix("ef1:"), "changed evidence identity")
    check(run("read", ref)["passages"][0]["ref"] == ref, "page anchor")
    check("42 MPa" in run("resolve", ref)["text"], "old quote")
    check(run("resolve", "broken", code=2)["status"] == "unresolved", "malformed")
    check(checksum(db) == before, "read changed the legacy database")
    grant = run("access", "grant", "reader", "--domain", "lab")
    check(run("access", "list")[0]["id"] == grant["id"], "initialize grant tables")
    run("ingest", ROOT / "examples/2-upsert.json")
    check(run("resolve", ref, code=5) == {"schema": "resolve/1", "status": "stale",
                                           "http_status": 409}, "replacement disclosure")
    updated = run("search", "EF-204")["results"][0]["ref"]
    check("46 MPa" in run("resolve", updated)["text"], "replacement")
    run("source", "apply", ROOT / "examples/3-withdraw.json")
    for anchor in (ref, updated):
        for name in ("read", "resolve"):
            check(run(name, anchor, code=5) == {"schema": name + "/1", "status": "stale",
                                                 "http_status": 409}, "stale disclosure")
    check(not run("search", "EF-204")["results"], "withdrawal")
    check(checksum(original / db.name) == before, "modified original")
    print(json.dumps({"from": demo["version"], "to": candidate, "legacy_reference": "unresolved",
                      "previous_wheel_sha256": checksum(previous), "upgrade": "passed"}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("previous", type=Path, help="trusted local previous WarpBeam wheel")
    parser.add_argument("cli", type=Path, help="installed candidate executable")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        verify(args.previous.absolute(), args.cli.absolute(), Path(tmp))
