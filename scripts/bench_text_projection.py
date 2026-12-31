"""Compare two trusted local WarpBeam import roots (e.g. a wheel and src)."""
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


def run(root, count, length):
    sys.path.insert(0, str(root))
    import warpbeam
    if not Path(warpbeam.__file__).resolve().is_relative_to(root.resolve()):
        raise SystemExit("unexpected import root")
    from warpbeam import WarpBeam
    from warpbeam.store import SourceStore

    def timed(fn):
        start = perf_counter_ns()
        result = fn()
        return (perf_counter_ns()-start)/1e6, result

    def sample(fn):
        values = sorted(timed(fn)[0] for _ in range(60))
        return values[ceil(.95*len(values))-1]

    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        docs = [(f"marker{i} " + "材料的抗压强度保持不变。" * (length//10+1))[:length]
                for i in range(count)]
        elapsed, _ = timed(lambda: [wb.ingest_text("lab", f"d{i}", 1, t) for i,t in enumerate(docs)])
        with SourceStore(Path(tmp)).connect() as db:
            size = db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
            ids = [r[0] for r in db.execute("SELECT chunk_id FROM passages ORDER BY doc_id, ordinal")]
        grant = wb.grant("bench", "lab")
        with wb.reader(grant["token"]) as reader:
            search = lambda: reader.search("marker0")
            cold, result = timed(search)
            ref = result["results"][0]["ref"]
            assert reader.resolve(ref)["text"] == result["results"][0]["snippet"]
            stats = dict(ingest_ms=elapsed, bytes=size, first_ms=cold, search_p95=sample(search),
                         resolve_p95=sample(lambda: reader.resolve(ref)),
                         read_p95=sample(lambda: reader.read(ref, limit=20)))
        stats["replace_ms"], _ = timed(lambda: wb.ingest_text("lab", "d0", 2, docs[0]+" update"))
        if sys.platform.startswith("linux"):
            from resource import RUSAGE_SELF, getrusage
            stats["peak_kib"] = getrusage(RUSAGE_SELF).ru_maxrss
        return dict(stats=stats, windows=len(ids), digest=hashlib.sha256("".join(ids).encode()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path, nargs="+")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--length", type=int, default=10000)
    args = parser.parse_args()
    if min(args.rounds, args.count, args.length) < 1 or args.length < 8:
        parser.error("positive rounds and count, length >= 8 required")
    if len(args.roots) == 1:
        print(json.dumps(run(args.roots[0], args.count, args.length)))
    else:
        rows = [[] for _ in args.roots]
        digests = set()
        for i in range(args.rounds):
            order = list(enumerate(args.roots))
            for j, root in (reversed(order) if i % 2 else order):
                data = json.loads(subprocess.check_output([
                    sys.executable, "-IB", __file__, root, "--length", str(args.length),
                    "--count", str(args.count)]))
                digests.add(data["digest"])
                rows[j].append(data["stats"])
        if len(digests) != 1:
            raise SystemExit("window mismatch")
        print(json.dumps(dict(windows=data["windows"], digest=data["digest"],
                              medians=[{k: median(r[k] for r in group) for k in group[0]}
                                       for group in rows], rounds=rows)))
