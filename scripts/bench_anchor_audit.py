"""Alternate installed P2/P3 roots and compare the same exact quotes across approved sources."""
import argparse
import hashlib
import json
from math import ceil
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns


def timed(fn):
    start = perf_counter_ns()
    result = fn()
    return (perf_counter_ns() - start) / 1e6, result


def measure(root, length, count, documents, anchored):
    sys.path.insert(0, str(root))
    import warpbeam
    from warpbeam import WarpBeam, assets
    from warpbeam.store import SourceStore

    if not Path(warpbeam.__file__).resolve().is_relative_to(root.resolve()):
        raise SystemExit("unexpected import root")
    quotes = [f"sample{i:02} = {i} ms" for i in range(count)]
    docs = {}
    for i in range(documents):
        start = f"marker{i} " + " ".join(quotes[i::documents]) + " "
        docs[f"trial{i}"] = (start + "材料的抗压强度保持不变。" * (length // 10 + 1))[:length]
    with TemporaryDirectory() as home:
        wb = WarpBeam(home)
        for key, body in docs.items():
            wb.ingest_text("lab", key, 1, body)
        grant = wb.grant("writer", "lab", documents=list(docs), memory="bench", memory_write=True)
        with wb.reader(grant["token"]) as reader:
            hits = []
            for i in range(documents):
                ref = reader.search(f"marker{i}")["results"][0]["ref"]
                hits.extend(reader.locate_evidence(ref, quote=q) for q in quotes[i::documents])
            items = [dict(anchor=h["anchor"]) if anchored else h["citation"] for h in hits]
            claims = [dict(id="result", requires=list(range(count)))]
            asset = reader.pack_asset(dict(id="note", items=items, claims=[
                dict(claims[0], text="Observed", by="lab")]))
            elapsed, saved = timed(lambda: reader.save_memory(asset))
            if saved["status"] != "saved":
                raise SystemExit("save failed")
        with SourceStore(wb.home, readonly=True).connect() as db:
            size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
        stats = dict(save_ms=elapsed, record_bytes=len(assets.dumps(asset)), db_bytes=size)
        for name, check in (
                ("report", lambda r: r.audit_report(items, claims)),
                ("asset", lambda r: r.audit_asset(asset)),
                ("memory", lambda r: r.read_memory("note")["audit"])):
            # Cold reader cache per operation, warm OS cache. Record the first call separately.
            with wb.reader(grant["token"]) as reader:
                samples = []
                for _ in range(21):
                    elapsed, audit = timed(lambda: check(reader))
                    if audit["status"] != "current":
                        raise SystemExit("unexpected review")
                    samples.append(elapsed)
                stats[name + "_first_ms"] = samples.pop(0)
                stats[name + "_median_ms"] = median(samples)
                stats[name + "_p95_ms"] = sorted(samples)[ceil(.95 * len(samples)) - 1]
        if sys.platform.startswith("linux"):
            import resource
            stats["peak_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return dict(source=hashlib.sha256(json.dumps(docs).encode()).hexdigest(), record=asset["sha256"], stats=stats)


def compare(args):
    baseline, candidate = args.roots
    cases = [("baseline", baseline), ("legacy", candidate), ("anchor", candidate)]
    rows = {key: [] for key, _ in cases}
    for i in range(args.rounds):
        for key, root in (reversed(cases) if i % 2 else cases):
            rows[key].append(json.loads(subprocess.check_output([
                sys.executable, "-IB", __file__, root, "--length", str(args.length),
                "--count", str(args.count), "--documents", str(args.documents), *(["--anchor"] if key == "anchor" else [])])))
    if (len({r["source"] for group in rows.values() for r in group}) != 1
            or len({r["record"] for r in rows["legacy"] + rows["baseline"]}) != 1
            or len({r["record"] for r in rows["anchor"]}) != 1):
        raise SystemExit("inconsistent fixture or sealed bytes")
    medians = {case: {k: median(r["stats"][k] for r in group) for k in group[0]["stats"]}
               for case, group in rows.items()}
    return dict(length=args.length, count=args.count, documents=args.documents, medians=medians, rounds=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path, nargs="+")
    parser.add_argument("--length", type=int, default=10000)
    parser.add_argument("--count", type=int, default=16)
    parser.add_argument("--documents", type=int, default=1)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--anchor", action="store_true")
    args = parser.parse_args()
    if len(args.roots) not in (1, 2) or args.length < 1000 or not 1 <= args.documents <= args.count <= 32 or args.rounds < 1:
        parser.error("one or two roots, length >= 1000, 1 <= documents <= count <= 32 and positive rounds required")
    print(json.dumps(compare(args) if len(args.roots) == 2 else
                     measure(args.roots[0], args.length, args.count, args.documents, args.anchor)))
