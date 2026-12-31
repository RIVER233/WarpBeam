"""Optional offline retrieval comparison. Supply the RFC directory and pinned BGE directory."""
import argparse
import asyncio
from hashlib import sha256
from importlib.metadata import version
import json
import logging
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from reproduce import fingerprint
from warpbeam import WarpBeam, __version__
from warpbeam.contracts.evidence import Reference
from warpbeam.local_bge import BGE
from warpbeam.store import SourceStore


def clean_rfc(path: Path, max_chars: int = 16000) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"\n[^\n]*\[Page \d+\]\s*\x0c\s*RFC \d+[^\n]*\n", "\n", text)
    paras = []
    for block in re.split(r"\n\s*\n", text):
        cleaned = re.sub(r"-\n\s+", "-", block)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if len(cleaned) >= 35 and "...." not in cleaned and not cleaned.startswith("Table of Contents"):
            paras.append(cleaned)
        if sum(len(p) for p in paras) >= max_chars:
            break
    return "\n\n".join(paras)


def _first_anchor(home: Path, reader, doc_id: str, query: str) -> tuple[str, str]:
    hits = [r for r in reader.search(query, limit=20)["results"] if r["doc_id"] == doc_id]
    if hits:
        for h in hits:
            txt = reader.resolve(h["ref"])["text"]
            if len(txt) >= 100:
                return h["ref"], txt
        ref = hits[0]["ref"]
        return ref, reader.resolve(ref)["text"]
    with SourceStore(home, readonly=True).connect() as db:
        rev, raw_ev = db.execute(
            "SELECT revision, event FROM heads WHERE source_id='rfcs' AND doc_id=?", (doc_id,)
        ).fetchone()
        sha = json.loads(raw_ev)["sha256"]
        prows = db.execute(
            "SELECT chunk_id, body FROM passages WHERE domain='rfcs' AND doc_id=? AND revision=? ORDER BY ordinal",
            (doc_id, rev),
        ).fetchall()
        chosen = next(((cid, b) for cid, b in prows if len(b) >= 100), prows[0])
        return str(Reference("rfcs", doc_id, rev, sha, chosen[0])), chosen[1]


def _norm_encode(bge: BGE, texts: list[str], role: str) -> np.ndarray:
    arr = np.asarray(bge.encode(texts, role=role), dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms > 0, norms, 1.0)
    return arr / norms


async def compare(root, corpus, bge, *, rounds=5):
    import lightrag
    from lightrag.kg.nano_vector_db_impl import NanoVectorDBStorage
    from lightrag.kg.shared_storage import initialize_share_data
    from lightrag.utils import EmbeddingFunc, logger as lr_logger

    if lightrag.__version__ != "1.5.9rc2":
        raise RuntimeError("Private vector API requires lightrag-hku 1.5.9rc2")
    manifest = json.loads(Path(__file__).with_name("rfc_tasks.json").read_text())
    for name, pin in manifest["files"].items():
        if sha256((corpus / name).read_bytes()).hexdigest() != pin["sha256"]:
            raise ValueError(name)
    lr_logger.setLevel(logging.WARNING)
    initialize_share_data()
    home = root / "wb"
    wb = WarpBeam(home)
    for name in sorted(manifest["files"]):
        wb.ingest_text("rfcs", Path(name).stem, 1, clean_rfc(corpus / name))
    wb.sync_passage_vectors("rfcs", bge)
    wb.sync_candidates("rfcs")
    with SourceStore(home, readonly=True).connect() as db:
        rows = db.execute("SELECT doc_id, body FROM passages WHERE domain='rfcs' ORDER BY doc_id, ordinal").fetchall()

    async def encode(texts, **kwargs):
        return _norm_encode(bge, texts, "document")

    store = NanoVectorDBStorage(
        namespace="chunks", workspace="rfc",
        global_config={"working_dir": str(root / "lr"), "embedding_batch_num": 128,
                       "vector_db_storage_cls_kwargs": {"cosine_better_than_threshold": -1.0}},
        embedding_func=EmbeddingFunc(embedding_dim=384, func=encode, max_token_size=512),
        meta_fields={"content", "file_path", "full_doc_id"})
    await store.initialize()
    await store.upsert({f"chunk-{i:06d}": dict(content=text, file_path=doc, full_doc_id=doc)
                        for i, (doc, text) in enumerate(rows)})
    await store.index_done_callback()
    # Model and reader both stay alive across the replay, including warm-up.
    with wb.reader(wb.grant("bench", "rfcs")["token"]) as reader:
        results, names = await _replay(home, manifest, bge, store, reader, rounds)
    await store.finalize()
    summary = {}
    for name in names:
        times = [r[name]["ms"] for r in results]
        enc_times = [r[name]["encode_ms"] for r in results]
        eng_times = [r[name]["engine_ms"] for r in results]
        summary[name] = dict(
            hits=sum(r[name]["hits"] for r in results),
            complete=sum(bool(t["targets"]) and r[name]["hits"] == len(t["targets"])
                         for r, t in zip(results, manifest["tasks"], strict=True)),
            p50_ms=round(float(np.median(times)), 2),
            p95_ms=round(float(np.percentile(times, 95)), 2),
            encode_p50_ms=round(float(np.median(enc_times)), 2),
            engine_p50_ms=round(float(np.median(eng_times)), 2),
            rounds=rounds,
        )
    return dict(warpbeam=__version__, source_sha256=fingerprint(), python=sys.version.split()[0],
                dependencies={k: version(k) for k in ("lightrag-hku","numpy","tokenizers","onnxruntime","nano-vectordb")},
                passages=len(rows), rounds=rounds, summary=summary, tasks=results)


async def _replay(home, manifest, bge, store, reader, rounds):
    from lightrag import QueryParam
    from lightrag.operate import _get_vector_context

    names = ["linear", "one_hop", "two_hops", "naive"]
    results = []
    for i, task in enumerate(manifest["tasks"]):
        ref, text = _first_anchor(home, reader, task["start"], task["query"])
        record = dict(id=task["id"], anchor=ref)
        offset = i % len(names)
        for name in names[offset:] + names[:offset]:
            timings = []
            encode_timings = []
            docs = []
            answer = None
            # 1 warm-up + N timed rounds to eliminate single-run CPU scheduling jitter
            for r_idx in range(-1, rounds):
                start = perf_counter()
                enc_ms = 0.0
                if name == "naive":
                    query = text[:4096]
                    t_enc = perf_counter()
                    qvec = _norm_encode(bge, [query], "query")[0]
                    enc_ms = (perf_counter() - t_enc) * 1000
                    hits = await _get_vector_context(query, store, QueryParam(mode="naive", chunk_top_k=50,
                        enable_rerank=False), query_embedding=qvec)
                    docs = list(dict.fromkeys(h["file_path"] for h in hits if h["file_path"] != task["start"]))[:5]
                else:
                    orig_encode = bge.encode
                    def timed_encode(texts, *, role="query"):
                        nonlocal enc_ms
                        t_e = perf_counter()
                        res = orig_encode(texts, role=role)
                        enc_ms += (perf_counter() - t_e) * 1000
                        return res
                    bge.encode = timed_encode
                    try:
                        answer = reader.investigate(ref, bge, limit=5, structural=name!="linear", hops=2 if name=="two_hops" else 1)
                    finally:
                        bge.encode = orig_encode
                    docs = [row["doc_id"] for row in answer["results"]]
                elapsed = (perf_counter() - start) * 1000
                if len(set(docs)) != len(docs) or task["start"] in docs or len(docs) > 5:
                    raise ValueError("inconsistent document budget")
                if r_idx >= 0:
                    timings.append(elapsed)
                    encode_timings.append(enc_ms)
            med_total = round(float(np.median(timings)), 2)
            med_enc = round(float(np.median(encode_timings)), 2)
            record[name] = dict(
                docs=docs, ms=med_total, encode_ms=med_enc,
                engine_ms=round(max(0.0, med_total - med_enc), 2),
                hits=len(set(docs).intersection(task["targets"])),
            )
            if name in ("one_hop", "two_hops"):
                record[name]["status"] = answer["status"]
        results.append(record)
    return results, names


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(asyncio.run(compare(Path(tmp), args.corpus, BGE(args.model), rounds=args.rounds)), indent=2))
