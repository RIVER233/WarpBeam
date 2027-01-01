"""Build in a temporary tree, install offline and exercise the installed CLI on Linux."""
import argparse
from email.parser import BytesParser
import hashlib
import http.client
import runpy
import selectors
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import release as privacy


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def anonymize_sdist(archive):
    # tar copies the build account into each member, including directories.
    clean = archive.parent / "clean" / archive.name
    clean.parent.mkdir()
    with tarfile.open(archive) as src, tarfile.open(clean, "w:gz") as dst:
        for member in src:
            check(member.isfile() or member.isdir(), "expected ordinary files and directories")
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            for key in ("uid", "gid", "uname", "gname"):
                member.pax_headers.pop(key, None)
            dst.addfile(member, src.extractfile(member) if member.isfile() else None)
    clean.replace(archive)


def audit(name, data):
    for marker in (b"/" + b"home/", b"/" + b"mnt/", b"zotero" + b"_mcp", b"pymu" + b"pdf",
                   b"import " + b"fitz", b"import " + b"redis",
                   b"evidence" + b"_fabric", b"evidence" + b"-fabric"):
        check(marker not in data.lower(), "review excluded package content")


def verify_server(cli, env, tmp, ref):
    """Exercise the wheel launcher, including automatic loopback port selection."""
    grant = json.loads(subprocess.check_output(
        [cli, "--home", "demo", "access", "grant", "reviewer", "--domain", "lab"],
        cwd=tmp, env=env))
    with subprocess.Popen([cli, "--home", "demo", "serve", "--port", "0"],
                          cwd=tmp, env=env, stdout=subprocess.PIPE) as proc:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                check(selector.select(timeout=10), "server startup timeout")
            address = json.loads(proc.stdout.readline())
            check(address["host"] == "127.0.0.1", "expected loopback")
            conn = http.client.HTTPConnection(address["host"], address["port"], timeout=5)
            try:
                conn.request("POST", "/v1/read", json.dumps({"ref": ref}),
                             {"Content-Type": "application/json", "Authorization": "Bearer " + grant["token"]})
                response = conn.getresponse()
                check(response.status == 200 and json.load(response)["passages"][0]["ref"] == ref,
                      "installed HTTP read")
            finally:
                conn.close()
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def verify(tmp, output, pdf_wheel):
    tree = tmp / "source"
    for path in privacy.source(check_preview=True):
        dest = tree / path.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
    (tree / "scripts/check.sh").chmod(0o755)
    env = {"HOME": str(tmp), "PATH": os.defpath, "PIP_NO_INDEX": "1",
           "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_CONFIG_FILE": os.devnull}

    def run(args, cwd=tmp, expected=0):
        proc = subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=60)
        check(proc.returncode == expected, proc.stderr[-1500:] or proc.stdout[-500:])
        return proc.stdout

    run([sys.executable, "-IBc", "import setuptools.build_meta as b; b.build_sdist('dist')"], tree)
    archive, = (tree / "dist").glob("*.tar.gz")
    anonymize_sdist(archive)
    for name, data in privacy.archive(archive.name, archive.read_bytes()).items():
        audit(name, data)
    with tarfile.open(archive) as tar:
        tar.extractall(tmp / "unpacked", filter="data")
    source, = (tmp / "unpacked").iterdir()
    # Missing test modules must fail the audit even when discovery still
    # finds enough tests to report a green exit code.
    for group in ("tests", "src/warpbeam", "docs", "examples", "scripts", "skills"):
        for path in (tree / group).rglob("*"):
            if path.is_file():
                relative = path.relative_to(tree)
                check((source / relative).read_bytes() == path.read_bytes(),
                      f"sdist differs from source: {relative}")
    check((source / "LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes(), "sdist license")
    release = runpy.run_path(str(tree / "src/warpbeam/__init__.py"))["__version__"]
    check((source / "server.json").read_bytes() == (tree / "server.json").read_bytes()
          and json.loads((source / "server.json").read_bytes())["version"] == release,
          "MCP metadata differs from core version")
    run([sys.executable, "-IBc", "import setuptools.build_meta as b; b.build_wheel('dist')"], source)
    wheel, = (source / "dist").glob("*.whl")
    privacy.archive(wheel.name, wheel.read_bytes())
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            audit(name, z.read(name))
            check(not name.endswith((".html", ".js", ".css")), "unexpected browser asset")
            check(name.startswith("warpbeam/") or ".dist-info/" in name, name)
        package = tree / "src/warpbeam"
        expected = {p.relative_to(package.parent).as_posix(): p.read_bytes()
                    for p in package.rglob("*") if p.is_file()}
        actual = {n: z.read(n) for n in z.namelist() if n.startswith("warpbeam/")}
        check(actual == expected, "wheel differs from source")
        license_name, = [n for n in z.namelist() if n.endswith("/licenses/LICENSE")]
        check(z.read(license_name) == (ROOT / "LICENSE").read_bytes(), "wheel license")
        metadata, = [n for n in z.namelist() if n.endswith("/METADATA")]
        info = BytesParser().parsebytes(z.read(metadata))
        check(info["Name"] == "warpbeam" and info["Version"] == release
              and info["Description-Content-Type"] == "text/markdown"
              and info.get_payload(decode=True).strip() == (ROOT / "PYPI.md").read_bytes().strip()
              and (source / "PYPI.md").read_bytes() == (ROOT / "PYPI.md").read_bytes(),
              "PyPI metadata or description differs from source")
        check(b"License-Expression: Apache-2.0" in z.read(metadata), "license metadata")

    folder = tmp / "clean"
    venv.EnvBuilder(with_pip=False).create(folder)
    python = folder / "bin/python"
    artifacts = [wheel]
    if pdf_wheel:
        check(pdf_wheel.is_file() and pdf_wheel.suffix == ".whl", "expected local PDF wheel")
        artifacts.append(pdf_wheel.resolve())
    run([sys.executable, "-Im", "pip", "--python", python, "install", "--no-index",
         "--no-deps", *artifacts])
    if pdf_wheel:
        installed = run([python, "-IBc", "import importlib.metadata as m; print(m.version('pypdf'))"])
        check(f"pypdf=={installed.strip()}" in (source / "pyproject.toml").read_text(),
              "PDF version differs from pinned extra")
    counts = run([python, "-IB", source / "scripts/check.py"], source).strip()
    print("Installed suite:", counts)
    cli = folder / "bin/warpbeam"
    check("source" in run([cli, "--help"]), "entry point")
    check(run([cli, "--version"]).strip() == f"warpbeam {release}", "version flag")
    doctor = json.loads(run([cli, "doctor"]))
    check(doctor["ok"] and doctor["pypdf_detected"] == bool(pdf_wheel), "installed profile")
    print("Installed profile", "pdf" if pdf_wheel else "basic", sys.version.split()[0])
    # Launch the installed stdio server, including the isolated (-I) child
    # interpreter that mocked profile tests cannot exercise.
    agent = [cli, "--home", tmp / "agent-library", "agent"]
    check(json.loads(run([*agent, "guide", "start"]))["topic"] == "start", "short agent guide")
    setup = [*agent, "setup", "trial", "--role", "reader"]
    reader = json.loads(run(setup))
    basic = {"describe", "search", "resolve", "read", "list_documents", "audit_report"}
    check(set(reader["tools"]) == basic and not reader["graph"], "reader MCP tools")
    capabilities = json.loads(run([*agent, "capabilities", reader["profile"]]))
    check(set(capabilities["tools"]) == basic and capabilities["workflows"]["inventory"]["available"]
          and not capabilities["workflows"]["imports"]["available"], "live reader capabilities")
    brief = json.loads(run([*agent, "capabilities", reader["profile"], "--workflow", "inventory"]))
    check(brief["workflows"] == {"inventory": capabilities["workflows"]["inventory"]}
          and brief["tools"] == ["list_documents"], "focused inventory capabilities")
    again = json.loads(run(setup))
    check(again["reused"] and again["profile"] == reader["profile"], "profile reuse")
    extended = json.loads(run([*setup, "--graph", "--rotate"]))
    check(basic | {"evidence_paths"} <= set(extended["tools"]) and extended["graph"]
          and not {"explore", "library_publish"}.intersection(extended["tools"]), "graph reader MCP tools")
    run([*agent, "disconnect", extended["profile"]])
    author = json.loads(run([*agent, "setup", "author", "--suggest"]))
    reviewer = json.loads(run([*agent, "setup", "curator", "--role", "reviewer"]))
    check("propose_finding" in author["tools"] and "library_review" not in author["tools"]
          and "library_review" in reviewer["tools"] and "propose_finding" not in reviewer["tools"]
          and "library_backup" not in reviewer["tools"] and reviewer["folder"] is None,
          "independent finding submission and review")
    check("audit_report" in reader["tools"] and "library_review" not in reader["tools"],
          "scoped citation checks")
    check(json.loads(run([cli, "review-suggestion"], expected=2))["error"] == "invalid_arguments",
          "reject missing review input")
    # Verify wheel-only lifecycle without touching source/examples.
    walk_raw = run([cli, "--pretty", "demo", "--walkthrough"])
    check("混凝土" in walk_raw and "\n  " in walk_raw, "readable utf-8 pretty walkthrough")
    walk = json.loads(walk_raw)
    check(walk["schema"] == "walkthrough/1" and "han" in walk["ranking"]["pairs"]["h2"]["regressed"],
          "installed wheel walkthrough")
    replay = json.loads(run([cli, "demo", "--report"]))
    check([s["current"] for s in replay["steps"]] == [4, 2, 2, 4] and replay["revoked"], "report demo")
    check(json.loads(run([cli, "demo", "--editions"]))["steps"] == ["pin", "select", "review"], "edition demo")
    check(json.loads(run([cli, "demo", "--falsification"]))["revoked"], "journal demo")
    check(json.loads(run([python, "-IB", source / "examples/check_report.py"]))["revoked"], "report CLI")
    exported = tmp / "wheel-examples"
    check(json.loads(run([cli, "demo", "--export", exported]))["objects"] == 3, "wheel export")
    wheel_demo = json.loads(run([cli, "--home", "wheel-demo", "demo"]))
    run([cli, "--home", "wheel-demo", "ingest", exported / "2-upsert.json"])
    check(json.loads(run([cli, "--home", "wheel-demo", "resolve", wheel_demo["ref"]], expected=5))
          == {"schema": "resolve/1", "status": "stale", "http_status": 409}, "wheel stale")
    run([cli, "--home", "wheel-demo", "source", "apply", exported / "3-withdraw.json"])
    check(not json.loads(run([cli, "--home", "wheel-demo", "search", "EF-204"]))["results"],
          "wheel withdraw")
    check(json.loads(run([cli, "--home", "wheel-demo", "search", "混凝土"]))["results"][0]["doc_id"] == "EF-2040",
          "wheel remaining doc")
    samples = source / "examples"

    def apply(name, expected=0):
        return json.loads(run([cli, "source", "apply", samples / name], expected=expected))

    check(apply("1-upsert.json")["status"] == "applied", "first event")
    check(apply("1-upsert.json")["status"] == "duplicate", "replay")
    check(apply("2-upsert.json")["revision"] == 2, "replace")
    check(apply("3-withdraw.json")["revision"] == 3, "withdraw")
    check(apply("1-upsert.json", 5)["error"] == "stale", "late delivery")
    status = json.loads(run([cli, "source", "status", "lab", "EF-204"]))
    check(status["operation"] == "withdraw", "tombstone")
    # Use the wheel entry point in a different state directory, outside the checkout.
    def command(*args, code=0):
        return json.loads(run([cli, "--home", "indexed", *args], expected=code))

    command("ingest", samples / "1-upsert.json")
    command("ingest", samples / "mixed.json")
    hit, = command("search", "EF-204")["results"]
    check("42 MPa" in command("resolve", hit["ref"])["text"], "initial resolution")
    command("ingest", samples / "2-upsert.json")
    stale = command("resolve", hit["ref"], code=5)
    check(stale == {"schema": "resolve/1", "status": "stale", "http_status": 409},
          "old ref must not leak a replacement")
    current, = command("search", "EF-204")["results"]
    check("46 MPa" in current["snippet"], "updated text")
    command("source", "apply", samples / "3-withdraw.json")
    check(not command("search", "EF-204")["results"], "withdrawal")
    check(command("resolve", current["ref"], code=5)["status"] == "stale", "withdrawn ref")
    check(len(command("search", "混凝土")["results"]) == 1, "unaffected second document")
    demo = json.loads(run([cli, "--home", "demo", "demo"]))
    check("42 MPa" in json.loads(run([cli, "--home", "demo", "resolve", demo["ref"]]))["text"],
          "installed demo")
    summary = json.loads(run([cli, "evaluate"]))["summary"]
    check(summary["answerable"] == 9 and summary["false_hits"] == 0, "benchmark")
    comparison = json.loads(run([cli, "evaluate", "--mode", "all"]))
    check(len(comparison["runs"]) == 6, "installed ranking experiments")
    hits = json.loads(run([cli, "--home", "demo", "search", "moisture uptake", "--mode", "h0"]))
    check(hits["results"][0]["doc_id"] == "FX-7", "installed hybrid search")
    verify_server(cli, env, tmp, demo["ref"])
    if output:
        output.mkdir(parents=True, exist_ok=True)
        check(not any(output.iterdir()), "expected empty output directory")
    for artifact in (archive, wheel):
        if output:
            with (output / artifact.name).open("xb") as dest:
                dest.write(artifact.read_bytes())
        print(artifact.name, hashlib.sha256(artifact.read_bytes()).hexdigest())
    print("OK: package audit, offline installation, installed tests, CLI replay and evidence lifecycle")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, help="copy verified archives to a fresh directory")
    parser.add_argument("--pdf-wheel", type=Path, help="also install the pinned local pypdf wheel")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory), args.out, args.pdf_wheel)
