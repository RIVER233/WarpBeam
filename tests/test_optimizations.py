"""Regression & security invariant tests for domain FTS5, WAL pooling, overlap and CJK bigrams."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from warpbeam import WarpBeam, access, mcp, retrieval, selection
from warpbeam.projection import _tokens
from warpbeam.service import Service
from warpbeam.store import SourceStore


class OptimizationInvariants(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.wb = WarpBeam(self.home)

    def test_per_domain_fts_matches_legacy_bm25_and_zero_cross_domain_idf_leak(self):
        self.wb.ingest_text("alpha", "a1", 1, "BGP origin validation uses RPKI cryptographic proofs.")
        self.wb.ingest_text("alpha", "a2", 1, "BGP route selection criteria and prefix filtering.")
        grant_a = self.wb.grant("reader-a", "alpha")
        svc = Service(self.home, pool=True)
        self.addCleanup(svc.close)

        before, status, _ = svc.agent_call(grant_a["token"], "search", {"query": "BGP"})
        self.assertEqual(status, 200)
        self.assertEqual(len(before["results"]), 2)

        # Flood another domain with the exact same term; domain alpha BM25 & snapshot must stay bit-identical.
        for i in range(40):
            self.wb.ingest_text("secret", f"s{i}", 1, "BGP confidential internal peering table.")

        after, status, _ = svc.agent_call(grant_a["token"], "search", {"query": "BGP"})
        self.assertEqual(status, 200)
        self.assertEqual(after, before)

        # Dropping domain_meta simulates opening a pre-upgrade DB read-only: fallback produces identical output.
        with SourceStore(self.home).connect() as db:
            db.execute("DROP TABLE domain_meta")
        legacy, status, _ = svc.agent_call(grant_a["token"], "search", {"query": "BGP"})
        self.assertEqual(status, 200)
        self.assertEqual(legacy, before)

        # Next write backfills domain_meta cleanly for pre-existing documents.
        self.wb.ingest_text("alpha", "a3", 1, "BGP graceful restart timer.")
        updated, status, _ = svc.agent_call(grant_a["token"], "search", {"query": "BGP"})
        self.assertEqual(status, 200)
        self.assertEqual(len(updated["results"]), 3)
        with SourceStore(self.home, readonly=True).connect() as db:
            row = db.execute("SELECT doc_count FROM domain_meta WHERE domain='alpha'").fetchone()
            self.assertEqual(row[0], 3)

        # Simulated mixed-version writer desync (doc_count stale): must fail safe to temp.scoped without omitting docs.
        with SourceStore(self.home).connect() as db:
            db.execute("UPDATE domain_meta SET doc_count=1 WHERE domain='alpha'")
        desync, status, _ = svc.agent_call(grant_a["token"], "search", {"query": "BGP"})
        self.assertEqual(status, 200)
        self.assertEqual(desync, updated)

    def test_restricted_cache_reuses_temp_scoped_and_purges_on_switch_or_revoke(self):
        from unittest.mock import patch

        self.wb.ingest_text("lab", "d1", 1, "Restricted cache probe alpha.")
        self.wb.ingest_text("lab", "d2", 1, "Restricted cache probe beta.")
        g1 = self.wb.grant("r1", "lab", documents=["d1"])
        g2 = self.wb.grant("r2", "lab", documents=["d2"])
        svc = Service(self.home, pool=True)
        self.addCleanup(svc.close)

        with patch.object(retrieval, "_copy_scoped", wraps=retrieval._copy_scoped) as spy:
            first, s1, _ = svc.agent_call(g1["token"], "search", {"query": "probe"})
            second, s2, _ = svc.agent_call(g1["token"], "search", {"query": "probe"})
            self.assertEqual((s1, s2), (200, 200))
            self.assertEqual(first, second)
            # Second identical restricted search on the same pooled connection reuses temp.scoped!
            self.assertEqual(spy.call_count, 1)

            # Switching to a different grant purges prior temp.scoped and rebuilds strictly for g2.
            other, s3, _ = svc.agent_call(g2["token"], "search", {"query": "probe"})
            self.assertEqual(s3, 200)
            self.assertEqual([h["doc_id"] for h in other["results"]], ["d2"])
            self.assertEqual(spy.call_count, 2)

        # Revoking g2 purges resident temp.scoped immediately on failed auth.
        self.wb.revoke(g2["id"])
        _, revoked_status, _ = svc.agent_call(g2["token"], "search", {"query": "probe"})
        self.assertEqual(revoked_status, 401)
        with svc._read_connection() as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM sqlite_temp_master WHERE type='table' AND name='scoped'"
            ).fetchone())

    def test_scoped_reader_context_manager_and_persistent_full_sync(self):
        self.wb.ingest_text("lab", "s1", 1, "First write.")
        # Subsequent (non-new) write connection must still enforce PRAGMA synchronous=FULL.
        with SourceStore(self.home).connect() as db:
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)
        grant = self.wb.grant("ctx", "lab")
        with self.wb.reader(grant["token"]) as reader:
            self.assertEqual(len(reader.search("write")["results"]), 1)
            self.assertEqual(len(reader._service._ro_pool), 1)
        self.assertEqual(reader._service._ro_pool, {})
        # Unpooled Service/ScopedReader closes its RO handle immediately (prevents Windows WinError 32).
        unpooled = self.wb.reader(grant["token"])
        self.assertEqual(len(unpooled.search("write")["results"]), 1)
        self.assertEqual(unpooled._service._ro_pool, {})

    def test_persistent_pool_isolation_revocation_and_raw_mutation_invalidation(self):
        self.wb.ingest_text("lab", "d1", 1, "Thermal runaway threshold 140 degC.")
        self.wb.ingest_text("lab", "d2", 1, "Thermal runaway secret override 999 degC.")
        g_narrow = self.wb.grant("narrow", "lab", documents=["d1"])
        g_full = self.wb.grant("full", "lab")
        svc = Service(self.home, pool=True)
        self.addCleanup(svc.close)

        # Repeated calls on same Service across different grants must never bleed temp views or temp.scoped.
        r1, s1, _ = svc.agent_call(g_narrow["token"], "search", {"query": "Thermal"})
        r_full, s_full, _ = svc.agent_call(g_full["token"], "search", {"query": "Thermal"})
        r2, s2, _ = svc.agent_call(g_narrow["token"], "search", {"query": "Thermal"})
        self.assertEqual((s1, s_full, s2), (200, 200, 200))
        self.assertEqual([h["doc_id"] for h in r1["results"]], ["d1"])
        self.assertEqual(len(r_full["results"]), 2)
        self.assertEqual(r1, r2)

        # Revocation takes effect immediately on the pooled connection.
        self.wb.revoke(g_narrow["id"])
        _, revoked_status, _ = svc.agent_call(g_narrow["token"], "search", {"query": "Thermal"})
        self.assertEqual(revoked_status, 401)

        # Even a raw SQLite write bypassing WarpBeam bumps PRAGMA data_version and invalidates caches.
        snap_before = r_full["snapshot_id"]
        with SourceStore(self.home).connect() as db:
            db.execute("UPDATE indexed SET digest='deadbeef' WHERE domain='lab' AND doc_id='d2'")
        r_after, status, _ = svc.agent_call(g_full["token"], "search", {"query": "Thermal"})
        self.assertEqual(status, 200)
        self.assertNotEqual(r_after["snapshot_id"], snap_before)

    def test_wal_default_for_new_store_with_full_sync(self):
        self.wb.ingest_text("lab", "w1", 1, "Durable WAL commit check.")
        with SourceStore(self.home).connect() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)

    def test_sliding_window_overlap_recovers_boundary_phrase(self):
        # Craft a >1000-char paragraph whose target phrase crosses the 1,000-char split boundary.
        prefix = "filler " * 141  # ~987 chars
        boundary = "boundaryalpha boundarybeta"
        suffix = " tail" * 40
        self.wb.ingest_text("lab", "longdoc", 1, prefix + boundary + suffix)
        hits = self.wb.search("boundaryalpha boundarybeta", domain="lab")["results"]
        self.assertTrue(hits)
        self.assertLessEqual(len(hits[0]["snippet"]), 1000)
        self.assertIn(boundary, self.wb.resolve(hits[0]["ref"])["text"])

    def test_cjk_bigrams_and_english_stemming_recall(self):
        # Chinese contiguous term should match via bigrams without false unigram matches.
        self.assertEqual(_tokens("混凝土强度"), ["混凝", "凝土", "土强", "强度"])
        self.assertEqual(_tokens("水"), ["水"])
        self.wb.ingest_text("cn", "c1", 1, "高强混凝土抗压强度在二十八天达到八十兆帕。")
        self.wb.ingest_text("cn", "c2", 1, "凝固前土壤含水率与温度监测记录。")
        grant = self.wb.grant("cn-reader", "cn")
        reader = self.wb.reader(grant["token"])
        res = reader.search_documents(["混凝土强度"], None, mode="bm25")
        self.assertEqual(res["results"][0]["bm25"][0]["doc_id"], "c1")

        # Selection overlap matches singular/plural inflections (calm ratio <-> calm ratios).
        self.assertEqual(selection._norm_tok("ratios"), selection._norm_tok("ratio"))
        self.assertEqual(selection._norm_tok("methods"), selection._norm_tok("method"))

    def test_cjk_candidate_definition_tokens_not_dropped(self):
        self.wb.ingest_text("cn", "d1", 1, "水胶比是指拌合水与胶凝材料的质量比，直接影响混凝土抗压强度。")
        self.wb.ingest_text("cn", "d2", 1, "水胶比定义为拌合水与胶凝材料质量之比，决定硬化浆体孔隙率。")
        self.wb.sync_candidates("cn")
        reader = self.wb.reader(self.wb.grant("r", "cn")["token"])
        found = reader.discover_candidates(limit=10)
        self.assertTrue(any(c["signal"] == "definition" for c in found["candidates"]))

    def test_persistent_mcp_session_multi_call(self):
        self.wb.ingest_text("lab", "m1", 1, "MCP persistent session latency test.")
        grant = self.wb.grant("mcp-client", "lab")
        svc = Service(self.home, pool=True)
        self.addCleanup(svc.close)
        session = mcp.Session(svc, grant["token"])
        init = session.dispatch({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                       "clientInfo": {"name": "bench", "version": "1"}},
        })
        self.assertIn("serverInfo", init["result"])
        session.dispatch({"jsonrpc": "2.0", "method": "notifications/initialized"})
        for req_id in range(2, 7):
            reply = session.dispatch({
                "jsonrpc": "2.0", "id": req_id, "method": "tools/call",
                "params": {"name": "search", "arguments": {"query": "persistent"}},
            })
            self.assertFalse(reply["result"]["isError"])
            self.assertEqual(reply["result"]["structuredContent"]["results"][0]["doc_id"], "m1")


if __name__ == "__main__":
    unittest.main()
