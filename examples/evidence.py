"""Replay public excerpts and synthetic withdrawal. Never open a user library."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ("src", "examples", "tests")]

import public_editions
import rfc_fixture
from warpbeam import access, clients, graph_view, report_demo, vault
from warpbeam.library import Library


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def rpc(home, key, tool, **args):
    """One fresh checkout-backed stdio process per request, with a throwaway profile."""
    frames = [
        dict(id=1, method="initialize", params=dict(protocolVersion="2025-11-25",
             clientInfo=dict(name="offline-demo", version="1"), capabilities={})),
        dict(method="notifications/initialized"),
        dict(id=2, method="tools/call", params=dict(name=tool, arguments=args)),
    ]
    lines = "".join(json.dumps(dict(f, jsonrpc="2.0")) + "\n" for f in frames)
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ}
    env.update(PYTHONPATH=str(ROOT / "src"), HOME=str(home), TMPDIR=str(home.parent))
    proc = subprocess.run([sys.executable, "-B", "-P", "-s", "-m", "warpbeam.cli",
                           "--home", str(home), "mcp", "--profile", key, "--graph"],
                          input=lines.encode(), capture_output=True, cwd=home, env=env, timeout=20)
    require(proc.returncode == 0, tool)
    hello, reply = map(json.loads, proc.stdout.splitlines())
    require("serverInfo" in hello["result"] and not reply["result"]["isError"], tool)
    return reply["result"]["structuredContent"]


def profile(home, name, documents=None):
    key = clients.issue(home, name, "standards", "reader", [], 3600, documents)
    graph_view.enable(home, key)
    return key


def routes(root):
    home, inbox = root / "db", root / "inbox"
    inbox.mkdir()
    library = Library(home, "standards", inbox, root)
    rfc_fixture.seed(library)  # Fixture includes explicit owner-reviewed edges.
    visible = [d["id"] for d in library.state()["docs"] if "RFC6750" not in d["title"]]
    full = profile(home, "researcher")
    limited = profile(home, "collaborator", visible)

    def graph(key):
        return rpc(home, key, "evidence_paths", start="Authorization Grant", canvas=True)

    view = graph(full)
    restricted = graph(limited)
    require(len(view["routes"]) == 2 and len(restricted["routes"]) == 1, "path count")
    require("RFC9110" not in str(view) and "RFC6750" not in str(restricted), "visible sources")
    token, = [n["concept_id"] for n in view["nodes"] if n["label"] == "Access Token"]
    expanded = rpc(home, full, "evidence_paths", start=token, canvas=True)
    require(expanded["links"], "expand")
    checked = []
    for edge in view["evidence"].values():
        passage = rpc(home, full, "resolve", ref=edge["source_ref"])
        span = edge["excerpt"]
        require(passage["text"][span["start"]:span["end"]][:240] == span["preview"], "quote")
        checked.append(edge["source_ref"])
    require(len(set(checked)) == 3, "three source passages")

    snapshot, restored = root / "snapshot", root / "restored"
    vault.transfer(home, "backup", snapshot)
    vault.transfer(restored, "restore", snapshot)
    with Library(restored, "standards", None, root).store.connect() as db:
        active = db.execute("SELECT count(*) FROM grants WHERE revoked=0").fetchone()[0]
        require(active == 0, "grants")
    fresh = profile(restored, "restored-reader")
    audit = rpc(restored, fresh, "audit_evidence", items=[dict(ref=r) for r in checked])
    require(audit["status"] == "current" and audit["total"] == len(checked), "restored citations")
    access.revoke(home, limited)
    return dict(full_routes=len(view["routes"]), routes_without_rfc6750=len(restricted["routes"]),
                expanded="Access Token", checked_sources=len(checked), restored=audit["total"],
                inherited_active_grants=active)


def run():
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    with TemporaryDirectory() as folder:
        tracks = public_editions.states(Path(folder))["tracks"]
    with TemporaryDirectory() as folder:
        graph = routes(Path(folder))
    bert = tracks[1]

    def glue(text):
        return re.search(r"GLUE (?:benchmark|score) to ([0-9.]+%)", text).group(1)

    values = [glue(bert["old"][4]), glue(bert["rows"][4]["new"])]
    require(values == ["80.4%", "80.5%"], "BERT abstract")
    changes = {t["id"]: [{k: row[k] for k in ("id", "change", "priority", "numbers_changed")}
                         for row in t["rows"]] for t in tracks}
    report = report_demo.run()
    require([step["current"] for step in report["steps"]] == [4, 2, 2, 4], "claim counts")
    return dict(abstract_glue=values, editions=changes, oauth=graph,
                synthetic=dict(references=len(report_demo.NOTES), claims=len(report_demo.CLAIMS),
                               steps=report["steps"], revoked=report["revoked"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare with the published case results")
    args = parser.parse_args()
    result = run()
    if args.check:
        expected = ROOT / "docs/benchmarks/evidence.json"
        require(result == json.loads(expected.read_text(encoding="utf-8")), "published case results")
        print("Public excerpts and synthetic withdrawal matched.")
    else:
        print(json.dumps(result, indent=2))
