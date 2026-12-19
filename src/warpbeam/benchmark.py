"""Rebuild a fictional corpus and score exact evidence in a disposable home."""
import hashlib
import json
import math
import os
import platform
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from time import perf_counter_ns

from . import __version__, hybrid
from .contracts import Event, SourceError
from .store import SourceStore

REVISION_TEXT = "Fictional report EF-204. Specimen strength: 46 MPa.\n"
MIXED_TEXT = "虚构试验 EF-2040，混凝土试件抗压强度为 58 MPa。\n\n参考文献\nEF-204, 2020."


def dataset():
    return json.loads(files(__package__).joinpath("fixture.json").read_text("utf8"))


def example_bundle():
    """Wheel-bundled fictional source/1 events matching examples/ byte for byte."""
    data = dataset()
    payloads = {
        "v1": data["documents"]["EF-204"].encode("utf-8"),
        "v2": REVISION_TEXT.encode("utf-8"),
        "mixed": MIXED_TEXT.encode("utf-8"),
    }
    digests = {k: hashlib.sha256(v).hexdigest() for k, v in payloads.items()}
    events = {
        "1-upsert.json": Event("source/1", "lab", "EF-204", "upsert", 1, "text/plain", digests["v1"]),
        "2-upsert.json": Event("source/1", "lab", "EF-204", "upsert", 2, "text/plain", digests["v2"]),
        "3-withdraw.json": Event("source/1", "lab", "EF-204", "withdraw", 3, "text/plain", digests["v2"]),
        "mixed.json": Event("source/1", "lab", "EF-2040", "upsert", 1, "text/plain", digests["mixed"]),
    }
    order = ("schema", "source_id", "doc_id", "revision", "operation", "media_type", "sha256")
    manifests = {
        name: (json.dumps({k: getattr(ev, k) for k in order}, indent=2) + "\n").encode("utf-8")
        for name, ev in events.items()
    }
    objects = {digests[k]: payloads[k] for k in payloads}
    return events, manifests, objects


def export_examples(dest: Path):
    """Write wheel-bundled source/1 manifests and objects into a fresh or matching directory."""
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        raise SourceError("target_occupied")
    _, manifests, objects = example_bundle()
    obj_dir = dest / "objects"
    if dest.exists():
        expected_top = set(manifests) | {"objects"}
        for entry in dest.iterdir():
            if entry.is_symlink() or entry.name not in expected_top:
                raise SourceError("target_occupied")
            if entry.name == "objects":
                if not entry.is_dir():
                    raise SourceError("target_occupied")
            elif not entry.is_file() or entry.read_bytes() != manifests[entry.name]:
                raise SourceError("target_occupied")
        if obj_dir.exists():
            for entry in obj_dir.iterdir():
                if entry.is_symlink() or entry.name not in objects or not entry.is_file():
                    raise SourceError("target_occupied")
                if entry.read_bytes() != objects[entry.name]:
                    raise SourceError("target_occupied")
    obj_dir.mkdir(parents=True, exist_ok=True)
    for digest, payload in objects.items():
        target = obj_dir / digest
        if not target.exists():
            target.write_bytes(payload)
    for name, content in manifests.items():
        target = dest / name
        if not target.exists():
            target.write_bytes(content)
    return {"schema": "demo-export/1", "version": __version__,
            "files": sorted(manifests), "objects": len(objects)}


def walkthrough():
    """Replay init, replacement, withdrawal and ranking comparison in a disposable home."""
    total_start = perf_counter_ns()
    data = dataset()
    events, _, objects = example_bundle()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        home = root / "home"
        obj_dir = root / "objects"
        obj_dir.mkdir()
        for digest, payload in objects.items():
            (obj_dir / digest).write_bytes(payload)

        t0 = perf_counter_ns()
        store = build(home, data)
        init_search = store.search("EF-204")
        hit_v1, = init_search["results"]
        ref_v1 = hit_v1["ref"]
        resolved_v1 = store.resolve(ref_v1)
        if resolved_v1["status"] != "ok" or "42 MPa" not in resolved_v1["text"]:
            raise SourceError("invalid_demo")
        init_step = {
            "step": "init",
            "ms": (perf_counter_ns() - t0) / 1e6,
            "snapshot_id": init_search["snapshot_id"],
            "doc_id": hit_v1["doc_id"],
            "revision": hit_v1["revision"],
            "ref": ref_v1,
            "text": resolved_v1["text"],
        }

        t1 = perf_counter_ns()
        store.ingest(events["2-upsert.json"], obj_dir)
        rep_search = store.search("EF-204")
        hit_v2, = rep_search["results"]
        ref_v2 = hit_v2["ref"]
        stale_v1 = store.resolve(ref_v1)
        if ("46 MPa" not in hit_v2["snippet"]
                or stale_v1 != {"schema": "resolve/1", "status": "stale", "http_status": 409}):
            raise SourceError("invalid_demo")
        replace_step = {
            "step": "replace",
            "ms": (perf_counter_ns() - t1) / 1e6,
            "snapshot_id": rep_search["snapshot_id"],
            "doc_id": hit_v2["doc_id"],
            "revision": hit_v2["revision"],
            "ref": ref_v2,
            "text": hit_v2["snippet"],
            "previous_ref_resolve": stale_v1,
        }

        t2 = perf_counter_ns()
        store.apply(events["3-withdraw.json"], obj_dir)
        after_ef204 = store.search("EF-204")
        stale_v2 = store.resolve(ref_v2)
        after_han = store.search("混凝土")
        if (after_ef204["results"]
                or stale_v2 != {"schema": "resolve/1", "status": "stale", "http_status": 409}
                or len(after_han["results"]) != 1):
            raise SourceError("invalid_demo")
        remaining = after_han["results"][0]
        withdraw_step = {
            "step": "withdraw",
            "ms": (perf_counter_ns() - t2) / 1e6,
            "snapshot_id": after_ef204["snapshot_id"],
            "ef204_hits": len(after_ef204["results"]),
            "previous_ref_resolve": stale_v2,
            "remaining_han_hit": {
                "doc_id": remaining["doc_id"],
                "revision": remaining["revision"],
                "snippet": remaining["snippet"],
            },
        }

    t3 = perf_counter_ns()
    comparison = compare()
    runs_by_mode = {run["mode"]: run for run in comparison["runs"]}
    base = runs_by_mode["lexical"]
    han_lex = next(r for r in base["rows"] if r["id"] == "han")
    han_h2 = next(r for r in runs_by_mode["h2"]["rows"] if r["id"] == "han")
    ranking = {
        "ms": (perf_counter_ns() - t3) / 1e6,
        "snapshot_id": base["snapshot_id"],
        "dataset_sha256": base["dataset_sha256"],
        "answerable": base["summary"]["answerable"],
        "unanswerable": base["summary"]["unanswerable"],
        "false_hits": base["summary"]["false_hits"],
        "modes": {
            mode: {k: run["summary"]["chunk"][k] for k in ("recall10", "ndcg10", "mrr")}
            for mode, run in runs_by_mode.items()
        },
        "pairs": comparison["pairs"],
        "regression_example": {
            "id": "han",
            "query": next(c["query"] for c in data["cases"] if c["id"] == "han"),
            "gold_doc": han_lex["gold"][0][0],
            "lexical_rank": [d for d, _ in han_lex["ranked"]].index(han_lex["gold"][0][0]) + 1,
            "h2_rank": [d for d, _ in han_h2["ranked"]].index(han_h2["gold"][0][0]) + 1,
            "h2_top_doc": han_h2["ranked"][0][0],
            "h2_recall10": han_h2["chunk"]["recall10"],
            "lexical_ndcg10": han_lex["chunk"]["ndcg10"],
            "h2_ndcg10": han_h2["chunk"]["ndcg10"],
        },
    }
    return {
        "schema": "walkthrough/1",
        "version": __version__,
        "total_ms": (perf_counter_ns() - total_start) / 1e6,
        "steps": [init_step, replace_step, withdraw_step],
        "ranking": ranking,
    }


def build(home, data):
    store = SourceStore(home)
    with tempfile.TemporaryDirectory() as tmp:
        objects = Path(tmp)
        for doc, text in data["documents"].items():
            payload = text.encode()
            digest = hashlib.sha256(payload).hexdigest()
            (objects / digest).write_bytes(payload)
            event = Event("source/1", "lab", doc, "upsert", 1, "text/plain", digest)
            store.ingest(event, objects)
            if doc in data["withdraw"]:
                store.apply(replace(event, operation="withdraw", revision=2), objects)
    return store


def demo(home):
    home.mkdir(parents=True, exist_ok=True)
    target = home / "sources.sqlite"
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        staging = Path(tmp)
        store = build(staging, dataset())
        result = store.search("EF-204")
        hit, = result["results"]
        ref = hit["ref"]
        if "42 MPa" not in store.resolve(ref)["text"]:
            raise SourceError("invalid_demo")
        # Publish the closed SQLite file without replacing a racing writer.
        try:
            os.link(staging / target.name, target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file():
                raise SourceError("home_occupied")
            uri = target.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as existing, store.connect() as db:
                existing.execute("BEGIN")
                for table in ("heads", "indexed", "passages"):
                    sql = f"SELECT * FROM {table} ORDER BY rowid"
                    expected = db.execute(sql).fetchall()
                    if existing.execute(sql).fetchmany(len(expected) + 1) != expected:
                        raise SourceError("home_occupied")
    return {"schema": "demo/1", "version": __version__, "snapshot_id": result["snapshot_id"],
            "revision": hit["revision"], "ref": ref, "resolve": f"warpbeam resolve {ref}"}


def score(ranked, gold):
    ranks = [i for i, value in enumerate(ranked, 1) if value in gold]
    def gain(indices):
        return sum(1 / math.log2(i + 1) for i in indices if i <= 10)
    return {"recall5": sum(i <= 5 for i in ranks) / len(gold),
            "recall10": sum(i <= 10 for i in ranks) / len(gold),
            "mrr": 1 / ranks[0] if ranks else 0,
            "hit10": int(bool(ranks and ranks[0] <= 10)),
            "ndcg10": gain(ranks) / gain(range(1, len(gold) + 1))}


def anchors(store, cases):
    seen = set()
    with store.connect() as db:
        for case in cases:
            name = case["id"]
            if not name or name in seen or not isinstance(case["gold"], list):
                raise SourceError(f"invalid_gold:{name}")
            seen.add(name)
            targets = []
            for pair in case["gold"]:
                if (not isinstance(pair, list) or len(pair) != 2 or
                        not all(isinstance(x, str) and x.strip() for x in pair)):
                    raise SourceError(f"invalid_gold:{name}")
                matches = db.execute("SELECT doc_id,chunk_id FROM passages "
                                     "WHERE doc_id=? AND instr(body,?)>0", pair).fetchall()
                if len(matches) != 1 or matches[0] in targets:
                    raise SourceError(f"invalid_gold:{name}")
                targets.append(matches[0])
            yield case, targets


def summarize(rows):
    valid = [r for r in rows if r["gold"]]
    if not valid:
        raise SourceError("empty_benchmark")
    result = {"answerable": len(valid), "unanswerable": len(rows) - len(valid),
              "false_hits": sum(bool(r["ranked"]) for r in rows if not r["gold"]),
              "misses": [r["id"] for r in valid if not r["chunk"]["hit10"]]}
    for unit in ("doc", "chunk"):
        result[unit] = {key: sum(r[unit][key] for r in valid) / len(valid)
                        for key in valid[0][unit]}
    return result


def evaluate(mode="lexical"):
    data = dataset()
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        start = perf_counter_ns()
        store = build(home, data)
        build_ms = (perf_counter_ns() - start) / 1e6
        snapshot = store.search("EF-204")["snapshot_id"]
        rows = []
        for case, gold in anchors(store, data["cases"]):
            start = perf_counter_ns()
            response = store.search(case["query"], limit=20, mode=mode, strict=True)
            elapsed = (perf_counter_ns() - start) / 1e6
            if response["snapshot_id"] != snapshot or response["effective_mode"] != mode:
                raise SourceError("incompatible_run")
            ranked = []
            for hit in response["results"]:
                resolved = store.resolve(hit["ref"])
                if resolved["status"] != "ok" or resolved["snapshot_id"] != snapshot:
                    raise SourceError("invalid_reference")
                ranked.append((hit["doc_id"], hit["chunk_id"]))
            row = {"id": case["id"], "gold": gold, "ranked": ranked, "ms": elapsed}
            row["trace"] = {key: value for key, value in response.items()
                            if key not in ("results", "schema", "snapshot_id")}
            row["scores"] = [{k: hit.get(k) for k in ("bm25", "cosine", "lexical_rank",
                                                      "semantic_rank", "rrf")}
                             for hit in response["results"]]
            if gold:
                row["chunk"] = score(ranked, set(gold))
                row["doc"] = score(list(dict.fromkeys(d for d, _ in ranked)), {d for d, _ in gold})
            rows.append(row)
        summary = summarize(rows)
        if (summary["answerable"], summary["unanswerable"]) != (9, 3):
            raise SourceError("incomplete_benchmark")
        times = sorted(r["ms"] for r in rows)
        with store.connect() as db:
            try:
                index_bytes = db.execute("SELECT sum(pgsize) FROM dbstat "
                                     "WHERE name GLOB 'passages*' OR name='indexed'").fetchone()[0]
            except sqlite3.OperationalError:  # Optional SQLite dbstat extension
                index_bytes = None
        return {"schema": "evaluation/1", "kind": "synthetic", "k": 20,
                "version": __version__, "tokenizer": "lexical/1", "chunk": "chunk/1",
                "references": "exclude", "mode": mode, "cache": "cold per mode, shared across questions",
                "snapshot_id": snapshot, "dataset_sha256": hashlib.sha256(
                    json.dumps(data, sort_keys=True).encode()).hexdigest(),
                "environment": [platform.python_version(), sqlite3.sqlite_version,
                                platform.system(), platform.machine()],
                "index_bytes": index_bytes, "build_ms": build_ms,
                "search_ms": {f"p{p}": times[math.ceil(len(times)*p/100)-1] for p in (50, 95)},
                "summary": summary, "rows": rows}


def compare():
    runs = [evaluate(mode) for mode in hybrid.MODES]
    baseline = runs[0]
    pairs = {}
    for run in runs[1:]:
        if (any(run[k] != baseline[k] for k in ("snapshot_id", "dataset_sha256", "k", "version"))
                or len(run["rows"]) != len(baseline["rows"])):
            raise SourceError("incompatible_run")
        delta = {"improved": [], "unchanged": [], "regressed": []}
        for left, right in zip(baseline["rows"], run["rows"]):
            trace = right["trace"]
            if (left["id"] != right["id"] or left["gold"] != right["gold"]
                    or trace["model"] != hybrid.LocalVectors.model
                    or trace["dimension"] != hybrid.LocalVectors.dimension):
                raise SourceError("incompatible_run")
            if left["gold"]:
                diff = right["chunk"]["ndcg10"] - left["chunk"]["ndcg10"]
                group = "improved" if diff > 0 else "regressed" if diff < 0 else "unchanged"
                delta[group].append(left["id"])
        pairs[run["mode"]] = delta
    return {"schema": "comparison/1", "basis": "chunk ndcg10 vs lexical",
            "runs": runs, "pairs": pairs}
