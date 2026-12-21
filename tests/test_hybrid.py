import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from warpbeam import benchmark, hybrid
from warpbeam.contracts import Event, SourceError
from warpbeam.store import SourceStore


class Hybrid(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = benchmark.build(Path(tmp.name), benchmark.dataset())

    def test_identifier_boundaries(self):
        for query in ("试件EF-204强度", "10.1234/abc.42", "ISO 9001", "GB/T 1234-2020"):
            self.assertTrue(hybrid.identifier(query), query)
        for query in ("CO2", "42 MPa", "25mm", "混凝土", "2026", "C3"):
            self.assertFalse(hybrid.identifier(query), query)

    def test_rrf_and_scopes(self):
        result = self.store.search("EF-204", mode="h3")
        hit = result["results"][0]
        self.assertEqual(hit["doc_id"], "EF-204")
        self.assertEqual(hit["lexical_rank"], 1)
        self.assertEqual(hit["semantic_rank"], 1)
        self.assertAlmostEqual(hit["rrf"], 1 / 61)
        self.assertEqual(result["lexical_weight"], .8)
        self.assertEqual(self.store.search("EF-204", domain="other", mode="h3")["results"], [])
        gated = self.store.search("抗疲劳", mode="h2")
        self.assertTrue(gated["lexical_skipped"])
        self.assertEqual(gated["warnings"], [])
        self.assertEqual(gated["results"][0]["doc_id"], "FX-7")
        self.assertFalse(self.store.search("AL-912", mode="h0")["results"])

    def test_empty_scope_does_not_spend_vector_budget(self):
        self.store.vectors.budget = 2
        for mode in ("semantic", "h3"):
            result = self.store.search("EF-204", domain="other", mode=mode, strict=True)
            self.assertEqual(result["results"], [])
            self.assertEqual(result["effective_mode"], mode)
            self.assertEqual(result["usage"]["calls"], 0)
        self.assertEqual(self.store.vectors.budget, 2)
        live = self.store.search("EF-204", mode="h3", strict=True)
        self.assertEqual(live["usage"]["queries"], 1)
        self.assertEqual(live["results"][0]["doc_id"], "EF-204")

    def test_vector_cache_keeps_last_access_in_batch(self):
        cache = hybrid.VectorCache()
        usage = dict(calls=0, passages=0, cache_hits=0)

        def embed(*texts):
            return cache.embed(texts, "passages", usage)

        embed(*map(str, range(512)))
        embed("0")
        embed("new")
        first, _, last = embed("0", "next", "0")
        self.assertEqual(first, last)
        self.assertEqual(usage["passages"], 514)
        embed(*map(str, range(512, 1023)))
        cache.budget = 0
        embed("0")
        with self.assertRaisesRegex(hybrid.VectorError, "vector_budget"):
            embed("next")

    def test_cache_and_withdrawal(self):
        first = self.store.search("water", mode="semantic")
        self.assertEqual(first["usage"]["queries"], 1)
        self.assertEqual(self.store.search("water", mode="h0")["usage"]["calls"], 0)
        event = self.store.status("lab", "FX-7")
        event.update(revision=2, operation="withdraw")
        self.store.apply(Event.parse(event), Path("."))
        self.assertFalse(self.store.search("water", mode="semantic")["results"])
        self.assertEqual(self.store.resolve(first["results"][0]["ref"])["status"], "stale")

    def test_failure_and_strict_evaluation(self):
        with patch.object(hybrid.LocalVectors, "encode", side_effect=TimeoutError):
            result = self.store.search("EF-204", mode="h3")
            self.assertEqual(result["effective_mode"], "lexical")
            self.assertEqual(result["warnings"], ["vector_timeout"])
            self.assertTrue(result["results"])
            with self.assertRaisesRegex(SourceError, "vector_timeout"):
                benchmark.evaluate("h3")
        with patch.object(hybrid.LocalVectors, "encode", return_value=[]):
            with self.assertRaisesRegex(SourceError, "invalid_vectors"):
                self.store.search("EF-204", mode="semantic")

    def test_budget_invalid_vectors_and_space(self):
        cache = self.store.vectors
        cache.budget = 0
        result = self.store.search("混凝土", mode="h2")
        self.assertEqual(result["warnings"], ["vector_budget"])
        self.assertEqual(result["usage"]["calls"], 0)
        self.assertEqual(result["results"][0]["doc_id"], "EF-2040")
        cache.budget = None
        for invalid in ([1], [0.] * 512, [float("nan")] * 512):
            with patch.object(cache.provider, "encode", return_value=[invalid]):
                with self.assertRaisesRegex(SourceError, "invalid_vectors"):
                    self.store.search("test", mode="semantic")
        self.store.search("test", mode="semantic")
        cache.provider.model = "different-space"
        self.assertEqual(self.store.search("test", mode="semantic")["usage"]["queries"], 1)

    def test_fusion_keeps_distinct_sources(self):
        a, b = {"ref": "lab:a"}, {"ref": "other:a", "cosine": .9}
        first, second = hybrid.fuse([a], [b, dict(a, cosine=.4)], .2, 2)
        self.assertAlmostEqual(first["rrf"], .2 / 61 + .8 / 62)
        self.assertEqual(second["ref"], "other:a")

    def test_compare(self):
        result = benchmark.compare()
        self.assertEqual(len(result["runs"]), 6)
        self.assertEqual(len({r["snapshot_id"] for r in result["runs"]}), 1)
        self.assertIn("paraphrase", result["pairs"]["h3"]["improved"])
        self.assertEqual(result["pairs"]["h2"]["regressed"], ["han"])
        for field in ("snapshot_id", "dataset_sha256"):
            with patch.object(benchmark, "evaluate", side_effect=[
                    result["runs"][0], dict(result["runs"][1], **{field: "bad"}),
                    *result["runs"][2:]]):
                with self.assertRaisesRegex(SourceError, "incompatible_run"):
                    benchmark.compare()
