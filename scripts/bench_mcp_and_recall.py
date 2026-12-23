"""Persistent MCP stdio latency, DELETE vs WAL concurrency, and bilingual recall ablation (zero network)."""
from __future__ import annotations

from contextlib import closing
import json
from math import ceil
import multiprocessing as mp
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns, sleep

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from reproduce import fingerprint
import systems
from warpbeam import WarpBeam, __version__, access, clients, graph_view
from warpbeam.service import Service
from warpbeam.store import SourceStore, apply_locked


def _pct(samples, p):
    ordered = sorted(samples)
    return round(ordered[ceil(len(ordered) * p / 100) - 1], 3)


def bench_mcp_cold_vs_persistent(doc_count=1000, cold_runs=8, warm_runs=50):
    """Compare cold process-per-call stdio MCP vs a single persistent stdio MCP session."""
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        systems.seed(SourceStore(home), doc_count)
        key = clients.issue(home, "bench-mcp", "manual", "reader", [], 3600, None)
        graph_view.enable(home, key)
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ}
        env.update(PYTHONPATH=str(ROOT / "src"), HOME=str(home), TMPDIR=str(home))
        cmd = [sys.executable, "-B", "-P", "-s", "-m", "warpbeam.cli",
               "--home", str(home), "mcp", "--profile", key, "--graph"]

        init_frames = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "bench", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]

        # 1. Cold process-per-call (matches ace-mcp.json launch pattern)
        cold_ms = []
        for i in range(cold_runs):
            target = systems.doc(doc_count - 1 - (i % 50))
            req = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                   "params": {"name": "search", "arguments": {"query": target, "limit": 5}}}
            payload = "".join(json.dumps(f) + "\n" for f in (*init_frames, req)).encode()
            t0 = perf_counter_ns()
            proc = subprocess.run(cmd, input=payload, capture_output=True, cwd=home, env=env, timeout=20)
            elapsed = (perf_counter_ns() - t0) / 1e6
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
            _, reply = [json.loads(line) for line in proc.stdout.splitlines()]
            assert not reply["result"]["isError"]
            cold_ms.append(elapsed)

        # 2. Persistent stdio MCP session (real Codex / Antigravity / Claude Desktop lifecycle)
        warm_ms = []
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, cwd=home, env=env)
        try:
            for f in init_frames:
                proc.stdin.write((json.dumps(f) + "\n").encode())
            proc.stdin.flush()
            hello = json.loads(proc.stdout.readline())
            assert "serverInfo" in hello["result"]

            # 1 warm-up call + warm_runs timed calls
            for i in range(-1, warm_runs):
                target = systems.doc(doc_count - 1 - (max(i, 0) % 50))
                req = {"jsonrpc": "2.0", "id": i + 10, "method": "tools/call",
                       "params": {"name": "search", "arguments": {"query": target, "limit": 5}}}
                t0 = perf_counter_ns()
                proc.stdin.write((json.dumps(req) + "\n").encode())
                proc.stdin.flush()
                reply = json.loads(proc.stdout.readline())
                elapsed = (perf_counter_ns() - t0) / 1e6
                assert not reply["result"]["isError"]
                assert reply["result"]["structuredContent"]["results"][0]["doc_id"] == target
                if i >= 0:
                    warm_ms.append(elapsed)
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)

    return {
        "documents": doc_count,
        "cold_process_per_call": {"calls": cold_runs, "p50_ms": _pct(cold_ms, 50), "p95_ms": _pct(cold_ms, 95)},
        "persistent_stdio_session": {"calls": warm_runs, "p50_ms": _pct(warm_ms, 50), "p95_ms": _pct(warm_ms, 95)},
        "speedup_p50": round(_pct(cold_ms, 50) / max(_pct(warm_ms, 50), 0.001), 1),
    }


def _mp_reader_worker(home_str, token, worker_id, stop_flag, ready_flag, out_queue):
    """Independent OS process simulating a real MCP client reading concurrently with a writer."""
    home = Path(home_str)
    svc = Service(home, pool=True)
    local_ms = []
    busy_errors = 0
    bad_reads = 0
    i = 0
    try:
        svc.agent_call(token, "search", {"query": systems.doc(0), "limit": 5})
        ready_flag.set()
        while not stop_flag.is_set():
            target = systems.doc((worker_id * 100 + i) % 900)
            t0 = perf_counter_ns()
            body, status, _ = svc.agent_call(token, "search", {"query": target, "limit": 5})
            elapsed = (perf_counter_ns() - t0) / 1e6
            if status == 200 and body["results"] and body["results"][0]["doc_id"] == target:
                local_ms.append(elapsed)
            elif status == 503:
                busy_errors += 1
            else:
                bad_reads += 1
            i += 1
    finally:
        svc.close()
    out_queue.put((local_ms, busy_errors, bad_reads))


def bench_delete_vs_wal_concurrency(batches=12, batch_size=80, readers=4):
    """Compare SQLite DELETE vs WAL (synchronous=FULL) across independent OS reader processes during batch writes."""
    ctx = mp.get_context("spawn")
    out = {}
    for mode in ("delete", "wal"):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            with closing(sqlite3.connect(home / "sources.sqlite")) as db:
                actual = db.execute(f"PRAGMA journal_mode={mode}").fetchone()[0].lower()
                assert actual == mode
                db.execute("PRAGMA synchronous=FULL")
            store = SourceStore(home)
            systems.seed(store, 1000)
            token = access.grant(home, "race", "manual")["token"]
            stop_flag = ctx.Event()
            ready_flags = [ctx.Event() for _ in range(readers)]
            out_queue = ctx.Queue()
            write_ms = []
            busy_errors = 0
            bad_reads = 0
            read_ms = []

            procs = [
                ctx.Process(target=_mp_reader_worker,
                            args=(str(home), token, wid, stop_flag, ready_flags[wid], out_queue))
                for wid in range(readers)
            ]
            for p in procs:
                p.start()
            t_wall = perf_counter_ns()
            try:
                for flag in ready_flags:
                    if not flag.wait(timeout=15):
                        raise RuntimeError("reader startup timeout")
                t_wall = perf_counter_ns()
                for b in range(batches):
                    t0 = perf_counter_ns()
                    try:
                        with store.connect() as db:
                            db.execute("BEGIN IMMEDIATE")
                            for j in range(batch_size):
                                idx = 1000 + b * batch_size + j
                                ev, body = systems.record(idx, 1)
                                apply_locked(db, ev, lambda raw=body: raw)
                        write_ms.append((perf_counter_ns() - t0) / 1e6)
                    except sqlite3.OperationalError:
                        busy_errors += 1
                    sleep(0.005)
            finally:
                wall_s = max((perf_counter_ns() - t_wall) / 1e9, 1e-6)
                stop_flag.set()
                for _ in range(readers):
                    lms, berr, bad = out_queue.get(timeout=20)
                    read_ms.extend(lms)
                    busy_errors += berr
                    bad_reads += bad
                for p in procs:
                    p.join(timeout=10)

            out[mode] = {
                "readers": readers,
                "reader_isolation": "separate_os_processes",
                "write_batches": batches,
                "docs_per_batch": batch_size,
                "wall_ms": round(wall_s * 1000, 2),
                "completed_reads": len(read_ms),
                "reads_per_sec": round(len(read_ms) / wall_s, 1),
                "read_p50_ms": _pct(read_ms, 50) if read_ms else None,
                "read_p95_ms": _pct(read_ms, 95) if read_ms else None,
                "read_p99_ms": _pct(read_ms, 99) if read_ms else None,
                "write_batch_p50_ms": _pct(write_ms, 50) if write_ms else None,
                "busy_errors": busy_errors,
                "bad_reads": bad_reads,
            }
    return out


def _legacy_hard_split(text):
    """Pre-optimization hard splitter (no sliding overlap)."""
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + 1000, len(text))
        if end < len(text):
            end = max(text.rfind(" ", start + 500, end), 0) or end
        chunks.append(text[start:end].strip())
        start = end
    return chunks


def _legacy_zh_def_extract(docs):
    """Pre-optimization greedy Chinese definition regex."""
    import re
    legacy_re = re.compile(
        r"(?:^|(?<=[。！？；\s]))([A-Za-z0-9\u4e00-\u9fff_-]{1,24})\s*(?:是指|指|定义为|表示)([^。！？\n]{4,140}[。！？]?)"
    )
    by_term = {}
    for doc_id, body in docs:
        for m in legacy_re.finditer(body):
            by_term.setdefault(m.group(1).strip(), set()).add(doc_id)
    pairs = sum(len(d) * (len(d) - 1) // 2 for d in by_term.values() if len(d) >= 2)
    return pairs


def bench_bilingual_recall_ablation():
    """Quantify recall improvements by executing both legacy baselines and upgraded paths."""
    results = {}

    # 1. Long-paragraph boundary-crossing phrase recall (6 cases genuinely straddling char 1,000)
    legacy_overlap_hits = 0
    overlap_hits = 0
    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        for i in range(6):
            w1, w2 = f"crossborder{i}", f"marker{i}"
            phrase = f"{w1} {w2}"
            # Place the space between w1 and w2 at index 996 so rfind(" ", 500, 1000) splits phrase in half
            pad_len = 996 - len(w1) - 1
            pad = ("context " * (pad_len // 8)) + ("a" * (pad_len % 8)) + " "
            full_text = pad + phrase + (" trailing" * 50)
            if any(phrase in c for c in _legacy_hard_split(full_text)):
                legacy_overlap_hits += 1
            wb.ingest_text("long", f"d{i}", 1, full_text)
            hits = wb.search(phrase, domain="long")["results"]
            if hits and phrase in wb.resolve(hits[0]["ref"])["text"]:
                overlap_hits += 1
    results["boundary_overlap_recall"] = {
        "before_hard_split": f"{legacy_overlap_hits}/6",
        "after_128char_overlap": f"{overlap_hits}/6",
    }

    # 2. Chinese multi-term precision in projection.search_documents (CJK 2-grams vs single-char noise)
    cn_cases = [
        ("混凝土抗压强度", "高强混凝土抗压强度在标准养护二十八天后达到八十兆帕。", "凝固前土壤含水率与温度对压实度及强风载荷影响。"),
        ("氯离子渗透", "电通量法用于评价混凝土抵抗氯离子渗透的耐久性能。", "实验室采用氯化钠溶液与等离子体清洗仪进行渗漏检测。"),
        ("热失控阈值", "动力电池电芯热失控阈值受正极材料热稳定性制约。", "热电偶失灵导致控温箱触发默认阀值保护告警。"),
        ("稀疏雅可比", "牛顿迭代中仅组装相邻胞元的稀疏雅可比矩阵以降低复杂度。", "稀土元素在粗疏多孔介质中的可比对实验数据。"),
    ]
    cn_hits = 0
    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        for idx, (query, target, distractor) in enumerate(cn_cases):
            dom = f"cn{idx}"
            wb.ingest_text(dom, "target", 1, target)
            wb.ingest_text(dom, "distractor", 1, distractor)
            with wb.reader(wb.grant(f"r{idx}", dom)["token"]) as r:
                res = r.search_documents([query], None, mode="bm25")["results"][0]["bm25"]
            if res and res[0]["doc_id"] == "target":
                cn_hits += 1
    results["cjk_bigram_projection_top1"] = {"cases": len(cn_cases), "top1_hits": f"{cn_hits}/{len(cn_cases)}"}

    # 3. Chinese cross-document definition discovery (executed legacy regex vs upgraded candidates)
    zh_docs = [
        ("p1", "水胶比是指拌合水与胶凝材料的质量比，直接决定硬化浆体孔隙率。"),
        ("p2", "水胶比定义为拌合水与胶凝材料质量之比，显著影响抗压强度。"),
        ("p3", "控制水胶比低于零点三五可有效降低氯离子扩散系数。"),
    ]
    legacy_def_pairs = _legacy_zh_def_extract(zh_docs)
    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        for doc_id, body in zh_docs:
            wb.ingest_text("zhdef", doc_id, 1, body)
        wb.sync_candidates("zhdef")
        with wb.reader(wb.grant("zr", "zhdef")["token"]) as r:
            cands = r.discover_candidates(limit=10)["candidates"]
        def_pairs = [c for c in cands if c["signal"] == "definition"]
    results["cjk_definition_bridges"] = {
        "before_fix": legacy_def_pairs,
        "after_fix": len(def_pairs),
        "discovered_pairs": sorted([c["source_doc"], c["target_doc"]] for c in def_pairs),
    }

    return results


def bench_cold_vs_warm_100k():
    """Measure actual cold first-read (full SHA-256 snapshot) vs warm persistent-session read at 100k docs."""
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        systems.seed(SourceStore(home), 100000)
        token = access.grant(home, "coldwarm", "manual")["token"]
        svc = Service(home, pool=True)
        try:
            t0 = perf_counter_ns()
            r0, s0, _ = svc.agent_call(token, "search", {"query": systems.doc(99999), "limit": 5})
            cold_ms = round((perf_counter_ns() - t0) / 1e6, 2)
            assert s0 == 200 and r0["results"][0]["doc_id"] == systems.doc(99999)
            warm = []
            for i in range(20):
                target = systems.doc(99998 - i)
                t1 = perf_counter_ns()
                ri, si, _ = svc.agent_call(token, "search", {"query": target, "limit": 5})
                warm.append((perf_counter_ns() - t1) / 1e6)
                assert si == 200 and ri["results"][0]["doc_id"] == target
        finally:
            svc.close()
    return {"documents": 100000, "cold_first_read_ms": cold_ms, "warm_p50_ms": _pct(warm, 50), "warm_p95_ms": _pct(warm, 95)}


def run():
    return {
        "schema": "mcp-wal-recall-bench/1",
        "version": __version__,
        "source_sha256": fingerprint(),
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "mcp_latency": bench_mcp_cold_vs_persistent(),
        "delete_vs_wal": bench_delete_vs_wal_concurrency(),
        "cold_vs_warm_100k": bench_cold_vs_warm_100k(),
        "recall_ablation": bench_bilingual_recall_ablation(),
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, ensure_ascii=False))
