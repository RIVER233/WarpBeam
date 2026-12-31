"""Offline CSL paper retrieval and Faiss crossover probe. See docs/benchmarks/csl.zh-CN.md."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

PINS = {
    "csl.gz": "749c758e11b7e4d14f3e0d0a1e2cde4ac876fb155e8cdb8f72d2861398b0814e",
    "model.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
}


def papers(folder, count):
    for name, pin in PINS.items():
        with (folder/name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != pin:
                raise ValueError(name)
    seen, rows = set(), []
    with gzip.open(folder/"csl.gz") as f:
        for line in f:
            row = json.loads(line)
            title = row["title"].strip()
            if title and title not in seen and row["keywords"] and row["abstract"].strip():
                seen.add(title)
                rows.append((title, row["abstract"].strip(), " ".join(row["keywords"])))
                if len(rows) == count:
                    return rows
    raise ValueError("short corpus")


class ChineseBGE:
    dimension = 512
    model = "bge-zh-small-1.5:q8:cls:" + PINS["model.onnx"]

    def __init__(self, folder):
        self.tok = Tokenizer.from_file(str(folder/"tokenizer.json"))
        self.tok.enable_truncation(max_length=512)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 6
        options.inter_op_num_threads = 1
        self.net = ort.InferenceSession(str(folder/"model.onnx"), options, providers=["CPUExecutionProvider"])

    def encode(self, texts, *, role):
        prefix = "为这个句子生成表示以用于检索相关文章：" if role == "query" else ""
        result = []
        for i in range(0, len(texts), 32):
            tokens = self.tok.encode_batch([prefix + t for t in texts[i:i+32]])
            width = max(len(t.ids) for t in tokens)
            x = np.asarray([t.ids + [0]*(width-len(t.ids)) for t in tokens], dtype=np.int64)
            states, = self.net.run(None, dict(input_ids=x, attention_mask=(x != 0).astype(np.int64),
                                               token_type_ids=np.zeros_like(x)))
            result.extend(states[:, 0].tolist())
        return result


def quantiles(times):
    return np.percentile(times, [50, 95]).round(4).tolist()


def ann(args):
    import faiss
    rows = papers(args.folder, 100000)
    encoder = ChineseBGE(args.folder)
    path = args.folder/"titles.npy"
    if not path.exists():
        x = np.empty((len(rows), 512), dtype="float32")
        order = sorted(range(len(rows)), key=lambda i: len(rows[i][0]))
        for i in range(0, len(rows), 1024):
            batch = order[i:i+1024]
            x[batch] = encoder.encode([rows[k][0] for k in batch], role="document")
            if i % 10240 == 0:
                print("encoded", i+len(batch), file=sys.stderr)
        faiss.normalize_L2(x)
        np.save(path, x)
    x = np.load(path, allow_pickle=False)
    if x.shape != (len(rows), 512) or not np.allclose(np.linalg.norm(x, axis=1), 1., atol=1e-5):
        raise ValueError("invalid matrix")
    out = {}
    faiss.omp_set_num_threads(1)
    for n in (1000, 5000, 10000, 25000, 50000, 100000):
        ids = np.random.default_rng(42).choice(n, size=128, replace=False)
        qs = np.asarray(encoder.encode([rows[i][2] for i in ids], role="query"), dtype="float32")
        faiss.normalize_L2(qs)
        flat = faiss.IndexFlatIP(512)
        flat.add(x[:n])
        graph = faiss.IndexHNSWFlat(512, 32, faiss.METRIC_INNER_PRODUCT)
        graph.hnsw.efConstruction = 160
        faiss.omp_set_num_threads(6)
        start = perf_counter()
        graph.add(x[:n])
        build = perf_counter()-start
        faiss.omp_set_num_threads(1)
        result = dict(build_s=round(build, 3), flat_bytes=flat.code_size*n,
                      graph_bytes=len(faiss.serialize_index(graph)))
        truth = []
        timings = {k: [] for k in ("flat", "64", "128", "256")}
        hits = {k: [] for k in timings}
        for i in range(-4, len(ids)):
            q = qs[i:i+1] if i >= 0 else qs[:1]
            methods = list(timings)
            for k in methods[i%4:] + methods[:i%4]:
                index = flat if k == "flat" else graph
                if k != "flat":
                    graph.hnsw.efSearch = int(k)
                start = perf_counter()
                _, labels = index.search(q, 100)
                elapsed = (perf_counter()-start)*1000
                if i >= 0:
                    timings[k].append(elapsed)
                    hits[k].append(labels[0])
        truth = hits["flat"]
        for k, times in timings.items():
            def recall(depth):
                return round(sum(len(set(a[:depth]) & set(b[:depth])) for a, b in zip(truth, hits[k]))
                             / (depth*len(ids)), 4)
            result[k] = dict(ms=quantiles(times), recall10=recall(10), recall100=recall(100),
                             source10=sum(int(doc in row[:10]) for doc, row in zip(ids, hits[k])))
        out[n] = result
        print(n, result, file=sys.stderr)
    return dict(faiss=faiss.__version__, matrix_sha256=hashlib.sha256(x).hexdigest(), sizes=out)


def sdk(args):
    source = args.source or Path(__file__).resolve().parents[1]/"src"
    sys.path.insert(0, str(source.resolve()))
    from warpbeam import WarpBeam
    rows = papers(args.folder, 1000)
    encoder = ChineseBGE(args.folder)
    times = {name: [] for name in ("cold", "warm", "write", "sync", "refresh", "edit_to_result")}
    outputs = []
    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        def write(i, rev):
            title, abstract, keywords = rows[i]
            body = title + "\n\n" + abstract
            if rev == 2:
                body = title + " " + keywords + "\n\n" + abstract
            wb.ingest_text("papers", f"d{i:04}", rev, body)

        for i in range(len(rows)):
            write(i, 1)
        stats = wb.sync_passage_vectors("papers", encoder)
        token = wb.grant("benchmark", "papers")["token"]

        def query(reader, i, stage):
            start = perf_counter()
            result = reader.search_passages([rows[i][2]], encoder, limit=5)
            end = perf_counter()
            times[stage].append((end-start)*1000)
            hits = result["results"][0]["linear"]
            evidence = reader.resolve_evidence([h["ref"] for h in hits])
            if len(hits) != 5 or any(r["status"] != "ok" for r in evidence["results"]):
                raise ValueError("bad evidence")
            outputs.append(hashlib.sha256(json.dumps([result, evidence], sort_keys=True).encode()).hexdigest())
            return end

        for i in range(8):
            with wb.reader(token) as reader:
                query(reader, i, "cold")
        with wb.reader(token) as reader:
            reader.search_passages([rows[5][2]], encoder, limit=5)
            for i in range(24):
                query(reader, i, "warm")
            for i in range(12):
                start = perf_counter()
                write(i, 2)
                mid = perf_counter()
                change = wb.sync_passage_vectors("papers", encoder)
                synced = perf_counter()
                if change["indexed"] != 1:
                    raise ValueError("expected exactly one new passage")
                end = query(reader, i, "refresh")
                times["write"].append((mid-start)*1000)
                times["sync"].append((synced-mid)*1000)
                times["edit_to_result"].append((end-start)*1000)
                with wb.reader(token) as fresh:
                    if reader.search_passages([rows[i][2]], encoder) != fresh.search_passages([rows[i][2]], encoder):
                        raise ValueError("different cold and refreshed results")
    return dict(passages=stats["passages"], ms={k: quantiles(v) for k, v in times.items()},
                checks=outputs, ort=ort.__version__, numpy=np.__version__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--ann", action="store_true")
    parser.add_argument("--source", type=Path, help="trusted checkout src directory or archive")
    args = parser.parse_args()
    print(json.dumps(ann(args) if args.ann else sdk(args), indent=2))
