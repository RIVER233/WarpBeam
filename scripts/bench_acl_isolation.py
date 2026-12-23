"""Adversarial multi-tenant ACL & BM25 IDF side-channel isolation benchmark (zero network)."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from reproduce import fingerprint
from warpbeam import WarpBeam, __version__
from warpbeam.service import Service


def _global_postfilter_search(db, query, allowed_docs, limit=10):
    """Standard post-filter pattern: global FTS5 ranking followed by WHERE doc_id IN (...)."""
    placeholders = ",".join("?" for _ in allowed_docs)
    rows = db.execute(
        f"""SELECT doc_id, bm25(gfts) FROM gfts
            WHERE gfts MATCH ? AND doc_id IN ({placeholders})
            ORDER BY bm25(gfts), doc_id LIMIT ?""",
        (query, *allowed_docs, limit),
    ).fetchall()
    return [(doc, float(score)) for doc, score in rows]


def _topk_then_filter_search(db, query, allowed_set, fetch_k=20, limit=5):
    """Standard vector/FTS top-K pre-fetch followed by post-retrieval ACL filtering."""
    rows = db.execute(
        """SELECT doc_id, bm25(gfts) FROM gfts
           WHERE gfts MATCH ? ORDER BY bm25(gfts), doc_id LIMIT ?""",
        (query, fetch_k),
    ).fetchall()
    return [(doc, float(score)) for doc, score in rows if doc in allowed_set][:limit]


def _build_global_fts(docs):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE gfts USING fts5(doc_id UNINDEXED, body)")
    db.executemany("INSERT INTO gfts VALUES(?, ?)", docs)
    return db


def probe_cross_domain_idf():
    """Probe A: Flood an unauthorized domain with 200 docs sharing a rare term; measure BM25 & rank drift."""
    public_docs = [
        ("pub-00", "Telemetry latency budget requires calibrated thermal sensors."),
        ("pub-01", "Telemetry latency budget and telemetry watchdog checks."),
    ] + [(f"pub-{i:02d}", f"Routine system log entry number {i} without special keywords.") for i in range(2, 20)]
    hidden_docs = [
        (f"sec-{i:03d}", "Classified telemetry sensor calibration matrix and override code.")
        for i in range(200)
    ]

    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        for doc_id, text in public_docs:
            wb.ingest_text("public", doc_id, 1, text)
        grant = wb.grant("viewer", "public")
        svc = Service(Path(tmp), pool=True)
        try:
            wb_before, _, _ = svc.agent_call(grant["token"], "search", {"query": "telemetry", "limit": 10})
            wb_scores_before = {h["doc_id"]: h["bm25"] for h in wb_before["results"]}
            wb_order_before = [h["doc_id"] for h in wb_before["results"]]

            g_before = _build_global_fts(public_docs)
            pf_before = _global_postfilter_search(g_before, "telemetry", [d for d, _ in public_docs])
            g_before.close()

            # Inject 200 hidden docs in another domain
            for doc_id, text in hidden_docs:
                wb.ingest_text("classified", doc_id, 1, text)

            wb_after, _, _ = svc.agent_call(grant["token"], "search", {"query": "telemetry", "limit": 10})
            wb_scores_after = {h["doc_id"]: h["bm25"] for h in wb_after["results"]}
            wb_order_after = [h["doc_id"] for h in wb_after["results"]]

            g_after = _build_global_fts(public_docs + hidden_docs)
            pf_after = _global_postfilter_search(g_after, "telemetry", [d for d, _ in public_docs])
            g_after.close()
        finally:
            svc.close()

    pf_map_before = dict(pf_before)
    pf_map_after = dict(pf_after)
    pf_drift = max(abs(pf_map_after[d] - pf_map_before[d]) for d in pf_map_before)
    wb_drift = max(abs(wb_scores_after[d] - wb_scores_before[d]) for d in wb_scores_before)

    return {
        "probe": "cross_domain_idf_side_channel",
        "hidden_docs_injected": len(hidden_docs),
        "post_filter_global_fts": {
            "bm25_max_drift": round(pf_drift, 6),
            "idf_side_channel_leaked": pf_drift > 1e-9,
            "snapshot_changed": None,
            "content_leaks": 0,
        },
        "warpbeam": {
            "bm25_max_drift": round(wb_drift, 12),
            "idf_side_channel_leaked": wb_drift > 0.0,
            "order_preserved": wb_order_before == wb_order_after,
            "snapshot_identical": wb_before["snapshot_id"] == wb_after["snapshot_id"],
            "content_leaks": sum(1 for h in wb_after["results"] if h["domain"] != "public"),
        },
    }


def probe_same_domain_allowlist_idf():
    """Probe B: Reader restricted to 10 docs in domain; inject 200 unauthorized docs in the SAME domain."""
    allowed_docs = [
        ("doc-00", "BGP route validation uses RPKI origin certificates and prefix tables."),
        ("doc-01", "BGP route validation and BGP peering policy."),
    ] + [(f"doc-{i:02d}", f"Standard network procedure record {i}.") for i in range(2, 10)]
    unauth_docs = [
        (f"hidden-{i:03d}", "BGP secret peering override key and RPKI bypass list.")
        for i in range(200)
    ]
    allowed_ids = [d for d, _ in allowed_docs]

    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        for doc_id, text in allowed_docs:
            wb.ingest_text("net", doc_id, 1, text)
        grant = wb.grant("restricted", "net", documents=allowed_ids)
        svc = Service(Path(tmp), pool=True)
        try:
            wb_before, _, _ = svc.agent_call(grant["token"], "search", {"query": "BGP", "limit": 10})
            wb_scores_before = {h["doc_id"]: h["bm25"] for h in wb_before["results"]}

            g_before = _build_global_fts(allowed_docs)
            pf_before = _global_postfilter_search(g_before, "BGP", allowed_ids)
            g_before.close()

            for doc_id, text in unauth_docs:
                wb.ingest_text("net", doc_id, 1, text)

            wb_after, _, _ = svc.agent_call(grant["token"], "search", {"query": "BGP", "limit": 10})
            wb_scores_after = {h["doc_id"]: h["bm25"] for h in wb_after["results"]}

            g_after = _build_global_fts(allowed_docs + unauth_docs)
            pf_after = _global_postfilter_search(g_after, "BGP", allowed_ids)
            g_after.close()
        finally:
            svc.close()

    pf_drift = max(abs(dict(pf_after)[d] - dict(pf_before)[d]) for d in dict(pf_before))
    wb_drift = max(abs(wb_scores_after[d] - wb_scores_before[d]) for d in wb_scores_before)

    return {
        "probe": "same_domain_allowlist_idf_side_channel",
        "unauthorized_same_domain_docs": len(unauth_docs),
        "post_filter_global_fts": {
            "bm25_max_drift": round(pf_drift, 6),
            "idf_side_channel_leaked": pf_drift > 1e-9,
            "content_leaks": 0,
        },
        "warpbeam": {
            "bm25_max_drift": round(wb_drift, 12),
            "idf_side_channel_leaked": wb_drift > 0.0,
            "snapshot_identical": wb_before["snapshot_id"] == wb_after["snapshot_id"],
            "content_leaks": sum(1 for h in wb_after["results"] if h["doc_id"] not in set(allowed_ids)),
        },
    }


def probe_topk_starvation():
    """Probe C: 50 high-TF unauthorized docs outrank 5 authorized docs; post-filter top-K collapses recall."""
    unauth = [(f"priv-{i:02d}", "quorum quorum quorum quorum failover protocol.") for i in range(50)]
    auth = [(f"pub-{i:02d}", f"Service {i} documents quorum failover behavior.") for i in range(5)]
    auth_ids = [d for d, _ in auth]

    with closing(_build_global_fts(unauth + auth)) as g:
        topk20_hits = _topk_then_filter_search(g, "quorum", set(auth_ids), fetch_k=20, limit=5)
        topk50_hits = _topk_then_filter_search(g, "quorum", set(auth_ids), fetch_k=50, limit=5)

    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        for doc_id, text in unauth + auth:
            wb.ingest_text("ops", doc_id, 1, text)
        reader = wb.reader(wb.grant("ops-reader", "ops", documents=auth_ids)["token"])
        wb_hits = reader.search("quorum", limit=5)["results"]

    return {
        "probe": "topk_postfilter_budget_starvation",
        "authorized_relevant_docs": len(auth),
        "unauthorized_distractors": len(unauth),
        "post_filter_topk20_recall": f"{len(topk20_hits)}/{len(auth)}",
        "post_filter_topk50_recall": f"{len(topk50_hits)}/{len(auth)}",
        "warpbeam_scoped_recall": f"{len(wb_hits)}/{len(auth)}",
        "warpbeam_leaks": sum(1 for h in wb_hits if h["doc_id"] not in set(auth_ids)),
    }


def probe_hidden_bridge_isolation():
    """Probe D: A -> B (hidden) -> C (visible) provenance bridge; hidden doc must not leak via candidates or 2-hop."""
    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        wb.ingest_text("sec", "rfc4271", 1, "BGP-4 autonomous system routing specification [RFC4271].")
        wb.ingest_text("sec", "rfc6480", 1, "RPKI origin validation [RFC6480] extends [RFC4271] routing security.")
        wb.ingest_text("sec", "rfc8205", 1, "BGPsec path validation [RFC8205] builds directly on [RFC6480].")
        wb.sync_candidates("sec")

        full = wb.reader(wb.grant("full", "sec")["token"])
        limited = wb.reader(wb.grant("limited", "sec", documents=["rfc4271", "rfc8205"])["token"])

        anchor = limited.search("routing")["results"][0]["ref"]
        full_inv = full.investigate(anchor, hops=2, limit=5)
        lim_inv = limited.investigate(anchor, hops=2, limit=5)
        lim_cand = limited.discover_candidates(ref=anchor, limit=10)

        full_docs = [r["doc_id"] for r in full_inv["results"]]
        lim_payload = json.dumps({"investigate": lim_inv, "candidates": lim_cand})

    return {
        "probe": "hidden_bridge_graph_isolation",
        "full_reader_discovered": full_docs,
        "restricted_reader_discovered": [r["doc_id"] for r in lim_inv["results"]],
        "restricted_status": lim_inv["status"],
        "hidden_doc_leaked_anywhere": "rfc6480" in lim_payload,
        "hidden_bridge_leaks": 1 if "rfc6480" in lim_payload else 0,
    }


def run():
    probes = [
        probe_cross_domain_idf(),
        probe_same_domain_allowlist_idf(),
        probe_topk_starvation(),
        probe_hidden_bridge_isolation(),
    ]
    return {
        "schema": "acl-isolation-bench/1",
        "version": __version__,
        "source_sha256": fingerprint(),
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "probes": probes,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
