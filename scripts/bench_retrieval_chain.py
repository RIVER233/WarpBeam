"""Offline SDK comparison on pinned RFCs. No generation, network or LightRAG."""
import argparse
from contextlib import ExitStack, contextmanager
import os
import subprocess
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import sqlite3
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from reproduce import fingerprint
from rfc_retrieval import clean_rfc, _first_anchor
from warpbeam import WarpBeam
from warpbeam.local_bge import BGE


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def measure(reader, home, task, encoder, kind):
    prev = encoder.seconds
    start = perf_counter()
    ref, text = _first_anchor(home, reader, task["start"], task["query"])
    anchor = perf_counter()
    if kind == "passages":
        reply = reader.search_passages([task["query"]], encoder, limit=5)
        hits = reply["results"][0]["linear"]
    else:
        reply = reader.investigate(ref, encoder, limit=5, hops=2 if kind == "two_hops" else 0)
        hits = reply["results"]
    stop = perf_counter()
    evidence = reader.resolve_evidence([ref] + [item["ref"] for item in hits])
    end = perf_counter()
    if any(r["status"] != "ok" for r in evidence["results"]) or evidence["results"][0]["text"] != text:
        raise ValueError("unresolved reference")
    if kind != "passages":
        for hit, item in zip(hits, evidence["results"][1:], strict=True):
            if hit["text"] != item["text"]:
                raise ValueError("different passage")
    docs = [r["doc_id"] for r in hits]
    encoded = encoder.seconds - prev
    timings = dict(anchor=anchor-start, sdk=stop-anchor, bge=encoded, engine=stop-anchor-encoded,
                   verify=end-stop, chain=end-start)
    return dict(digest=digest([ref, reply, evidence]), docs=docs, status=reply.get("status"),
                hits=len(set(docs).intersection(task["targets"]))), timings


@contextmanager
def server(home, token, model, src):
    """Use two separate reader processes on one immutable, disposable library."""
    env = dict(os.environ, WARPBEAM_TOKEN=token,
               PYTHONPATH=os.pathsep.join([str(src.resolve()), *sys.path[1:]]))
    cmd = [sys.executable, "-B", "-P", "-m", "warpbeam.cli", "--home", str(home),
           "mcp", "--retrieval", "--discovery", "--bge-dir", str(model.resolve())]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=home, env=env) as proc:
        def request(method, params, *, notify=False):
            msg = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                msg["id"] = 1
            proc.stdin.write((json.dumps(msg) + "\n").encode())
            proc.stdin.flush()
            if not notify:
                return json.loads(proc.stdout.readline())["result"]

        def call(name, **args):
            result = request("tools/call", dict(name=name, arguments=args))
            if result["isError"]:
                raise ValueError(name)
            return result["structuredContent"]

        try:
            request("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                                       clientInfo=dict(name="bench", version="1")))
            request("notifications/initialized", {}, notify=True)
            yield call
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise


def stdio(home, token, tasks, args):
    sources = {"before": args.stdio_baseline, "after": Path(__file__).resolve().parents[1] / "src"}
    samples = {k: [[] for _ in tasks] for k in sources}
    checks = {}
    with ExitStack() as stack:
        clients = {k: stack.enter_context(server(home, token, args.model, path)) for k, path in sources.items()}
        for r in range(-1, args.rounds):
            for i, task in enumerate(tasks):
                for name in (list(clients) if (i+r) % 2 else reversed(clients)):
                    call = clients[name]
                    start = perf_counter()
                    reply = call("search_passages", queries=[task["query"]], mode="linear", limit=5)
                    mid = perf_counter()
                    hits = reply["results"][0]["linear"]
                    evidence = call("resolve_evidence", items=[dict(ref=h["ref"]) for h in hits])
                    stop = perf_counter()
                    if reply["query_vectors"] != 1 or not hits or any(
                            item["status"] != "ok" or item["ref"] != hit["ref"]
                            for item, hit in zip(evidence["results"], hits, strict=True)):
                        raise ValueError("incomplete MCP retrieval")
                    value = digest([reply, evidence])
                    if checks.setdefault(task["id"], value) != value:
                        raise ValueError(f"different MCP results for {task['id']}")
                    if r >= 0:
                        samples[name][i].append([mid-start, stop-mid, stop-start])
    stats = {}
    for name, rows in samples.items():
        times = np.median(np.array(rows), axis=1)*1000
        stats[name] = {key: np.percentile(col, [50, 95]).round(3).tolist()
                       for key, col in zip(("search", "verify", "chain"), times.T, strict=True)}
    return dict(source=fingerprint(), baseline_sha256=sha256(args.stdio_baseline.read_bytes()).hexdigest(),
                rounds=args.rounds, p50_p95_ms=stats, tasks=checks)


def run(home, args):
    data = json.loads(Path(__file__).with_name("rfc_tasks.json").read_text())
    encoder = BGE(args.model)
    wb = WarpBeam(home)
    for name, pin in sorted(data["files"].items()):
        path = args.corpus / name
        if sha256(path.read_bytes()).hexdigest() != pin["sha256"]:
            raise ValueError(name)
        wb.ingest_text("rfcs", path.stem, 1, clean_rfc(path))
    counts = wb.sync_passage_vectors("rfcs", encoder)
    wb.sync_candidates("rfcs")
    token = wb.grant("bench", "rfcs")["token"]
    tasks = data["tasks"]
    if args.stdio_baseline:
        return stdio(home, token, tasks, args)
    methods = ["passages", "linear", "two_hops"]
    cold, summary, results = {}, {}, {}
    for name in methods:
        with wb.reader(token) as reader:
            _, t = measure(reader, home, tasks[0], encoder, name)
            cold[name] = {k: round(v*1000, 3) for k, v in t.items()}
    samples = {name: {t["id"]: [] for t in tasks} for name in methods}
    with wb.reader(token) as reader:
        for r in range(-1, args.rounds):
            for i, task in enumerate(tasks):
                key = task["id"]
                offset = (i+r) % len(methods)
                for name in methods[offset:] + methods[:offset]:
                    value, timings = measure(reader, home, task, encoder, name)
                    if results.setdefault(key, {}).setdefault(name, value) != value:
                        raise ValueError(f"unstable output {key} {name}")
                    if r >= 0:
                        samples[name][key].append(timings)
    for name in methods:
        stats = {}
        for stage in timings:
            values = [median(row[stage] for row in runs)*1000 for runs in samples[name].values()]
            stats[stage] = [round(float(v), 3) for v in np.percentile(values, [50, 95])]
        if name != "passages":
            stats["hits"] = sum(v[name]["hits"] for v in results.values())
            stats["complete"] = sum(bool(t["targets"]) and results[t["id"]][name]["hits"] == len(t["targets"])
                                    for t in tasks)
        summary[name] = stats
    return dict(source=fingerprint(), python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
                deps={k: version(k) for k in ("numpy", "tokenizers", "onnxruntime")},
                passages=counts["passages"], rounds=args.rounds, cold_first_ms=cold,
                p50_p95_ms=summary, tasks=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("--rounds", default=5, type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", type=Path)
    mode.add_argument("--stdio-baseline", type=Path, help="trusted git archive ZIP rooted at src/")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = run(Path(tmp), args)
    if args.baseline and report["tasks"] != json.loads(args.baseline.read_text())["tasks"]:
        raise ValueError("different anchors, rankings, paths, statuses or evidence")
    print(json.dumps(report, indent=2))
