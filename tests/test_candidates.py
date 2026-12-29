"""Unit & contract tests for zero-model candidate discovery and opt-in LLM extraction."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import candidates

from warpbeam import StaleEvidenceError, UnauthorizedError, WarpBeam, llm_extract
from warpbeam.store import SourceStore


class CandidateDiscoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.wb = WarpBeam(self.home)

    def test_definition_prefilter_preserves_regex_semantics(self):
        live = {doc: (1, "a" * 64) for doc in ("source", "mentions")}
        signals = [("source", "ref", "definition", "def:risk", "risk", "risk", "")]
        for body, expected in [("subrisk", False), ("risks", True), ("RiSk", True),
                               ("riSKs", True), ("rİsks", True), ("rısks", True), ("riſks", True),
                               ("文risk", False), ("论文 (Risks)", True), ("absent", False)]:
            with self.subTest(body=body), patch.object(
                candidates, "_load_visible_signals", return_value=(live, signals)
            ), patch.object(candidates, "_chunks", return_value=[(0, "c1", body)]):
                _, buckets, _ = candidates._visible_buckets(None, "net", None)
                self.assertEqual("mentions" in buckets["definition", "def:risk"], expected)

    def test_citations_definitions_homonym_and_scope_isolation(self):
        self.wb.ingest_text(
            "net", "rfc6749", 1,
            "The OAuth 2.0 Authorization Framework [RFC6749]. "
            "Access tokens are credentials used to access protected resources.",
        )
        self.wb.ingest_text(
            "net", "rfc6750", 1,
            "Bearer Token Usage [RFC6750] for [RFC6749]. "
            "An access token is used to access protected resources over TLS.",
        )
        self.wb.ingest_text(
            "net", "rfc9110", 1,
            "HTTP Semantics [RFC9110]. "
            "Tokens are short textual identifiers that do not include whitespace or delimiters.",
        )
        self.wb.ingest_text(
            "net", "rfc9110-homonym", 1,
            "Access tokens are short textual identifiers without whitespace in custom framing.",
        )

        # Incremental sync: first indexes 4, second is 0 changed (idempotent).
        s1 = self.wb.sync_candidates("net")
        self.assertEqual(s1, {"indexed": 4, "removed": 0, "unchanged": 0})
        s2 = self.wb.sync_candidates("net")
        self.assertEqual(s2, {"indexed": 0, "removed": 0, "unchanged": 4})

        # Full reader sees RFC 6749 <-> RFC 6750 citation + definition candidate, excludes divergent homonym.
        full_grant = self.wb.grant("full", "net")
        full = self.wb.reader(full_grant["token"])
        db_bytes_before = (self.home / "sources.sqlite").read_bytes()
        res = full.discover_candidates(limit=20)
        self.assertEqual((self.home / "sources.sqlite").read_bytes(), db_bytes_before)
        self.assertEqual(res["schema"], "candidates/1")
        self.assertTrue(all(c["status"] == "unverified_candidate" for c in res["candidates"]))
        self.assertTrue(any(
            c["signal"] == "citation" and c["bridge"] == "RFC 6749"
            and {c["source_doc"], c["target_doc"]} == {"rfc6749", "rfc6750"}
            for c in res["candidates"]
        ))
        self.assertTrue(any(
            {h["source_doc"], h["target_doc"]} == {"rfc6749", "rfc9110-homonym"}
            for h in res["excluded_homonyms"]
        ))

        # Candidates never auto-enter approved graph_links!
        with SourceStore(self.home, readonly=True).connect() as db:
            has_graph = db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_links'").fetchone()
            self.assertIsNone(has_graph)

        # Restricted reader without rfc6750 gets ZERO leak of rfc6750.
        limited_grant = self.wb.grant("limited", "net", documents=["rfc6749", "rfc9110"])
        limited = self.wb.reader(limited_grant["token"])
        lres = limited.discover_candidates(limit=20)
        self.assertEqual(lres["visible_docs"], 2)
        self.assertNotIn("rfc6750", json.dumps(lres))

        # Withdrawing rfc6750 removes it incrementally on sync and on live read.
        self.wb.withdraw("net", "rfc6750", 2)
        s3 = self.wb.sync_candidates("net")
        self.assertEqual(s3["removed"], 1)
        after = full.discover_candidates(limit=20)
        self.assertNotIn("rfc6750", json.dumps(after))

        # Tool specs include discover_candidates only when include_graph=True.
        self.assertEqual(len(full.tool_specs(include_discovery=True, include_graph=False)), 7)
        names = [t["name"] for t in full.tool_specs(include_discovery=True, include_graph=True)]
        self.assertIn("discover_candidates", names)
        self.assertIn("evidence_paths", names)

    def test_opt_in_llm_extractor_fail_closed_verbatim_verification(self):
        self.wb.ingest_text(
            "sec", "rfc6750", 1,
            "Using a bearer token does not require a bearer to prove possession of cryptographic key material. "
            "TLS is mandatory to implement and use with this specification.",
        )
        grant = self.wb.grant("extractor", "sec", documents=["rfc6750"])
        reader = self.wb.reader(grant["token"])
        ref = reader.search("bearer")["results"][0]["ref"]

        cfg = llm_extract.LLMConfig(base_url="http://127.0.0.1:0/v1", api_key="test-key", model="cheap-mock")

        def mock_transport(_cfg, _messages):
            return json.dumps({
                "proposals": [
                    {
                        "left": "Bearer Token",
                        "right": "Proof-of-Possession",
                        "kind": "association",
                        "quote": "Using a bearer token does not require a bearer to prove possession of cryptographic key material.",
                        "definition": "TLS is mandatory to implement and use with this specification.",
                        "condition": "",
                        "side": "left",
                        "stance": "not_observed",
                    },
                    {
                        # Hallucinated quote must be rejected fail-closed!
                        "left": "Bearer Token",
                        "right": "JWT",
                        "kind": "association",
                        "quote": "This hallucinated sentence is not in the passage.",
                        "definition": "",
                        "condition": "",
                        "side": "",
                        "stance": "neutral",
                    },
                    {
                        # Stance conflict: observed with negated quote must be rejected!
                        "left": "Bearer Token",
                        "right": "Key",
                        "kind": "association",
                        "quote": "Using a bearer token does not require a bearer to prove possession of cryptographic key material.",
                        "definition": "",
                        "condition": "",
                        "side": "",
                        "stance": "observed",
                    },
                ]
            })

        out = llm_extract.propose_from_reader(reader, ref, cfg, transport=mock_transport)
        self.assertEqual(len(out["proposals"]), 1)
        self.assertEqual(out["proposals"][0]["status"], "llm_proposal")
        self.assertTrue(out["proposals"][0]["verified_verbatim"])
        self.assertEqual(len(out["rejected"]), 2)
        reasons = {r["reason"] for r in out["rejected"]}
        self.assertEqual(reasons, {"hallucinated_quote", "stance_conflict"})

        # Stale ref fails closed before ever calling LLM transport.
        self.wb.withdraw("sec", "rfc6750", 2)
        with self.assertRaises(StaleEvidenceError):
            llm_extract.propose_from_reader(reader, ref, cfg, transport=mock_transport)

        # Revoked grant fails closed with UnauthorizedError.
        self.wb.revoke(grant["id"])
        with self.assertRaises(UnauthorizedError):
            reader.discover_candidates()

    def test_non_thinking_config_truncation_ingest_concepts_and_tiered_denoising(self):
        from warpbeam.contracts import SourceError

        # 1. Request body supports thinking="disabled" and extra_body cleanly.
        cfg = llm_extract.LLMConfig(
            base_url="http://127.0.0.1:0/v1",
            api_key="test-key",
            model="cheap-nonthink",
            thinking="disabled",
            extra_body={"reasoning_effort": "none"},
        )
        body = llm_extract._build_request_body(cfg, [{"role": "user", "content": "hi"}])
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertEqual(body["reasoning_effort"], "none")
        self.assertEqual(body["max_tokens"], 2048)

        # 2. Disjoint-vocabulary papers linked via ingest-time fail-closed LLM concepts.
        self.wb.ingest_text(
            "ml", "doc_kv", 1,
            "Efficient serving struggles because the key-value cache memory grows dynamically across requests. "
            "State-of-the-art serving benchmarks improve throughput by 2-4x.",
        )
        self.wb.ingest_text(
            "ml", "doc_mqa", 1,
            "Incremental decoding is memory-bandwidth bound from repeatedly loading large keys and values tensors "
            "across attention heads.",
        )
        self.wb.ingest_text(
            "ml", "doc_vision", 1,
            "State-of-the-art visual models learn transferable image representations from natural language captions.",
        )
        self.wb.sync_candidates("ml")

        # Boilerplate 'state-of-the-art' and pure numeric '2-4' should NOT link doc_kv <-> doc_vision.
        full = self.wb.reader(self.wb.grant("ml-full", "ml")["token"])
        zero_res = full.discover_candidates(limit=20)
        self.assertNotIn("doc_vision", json.dumps(zero_res))

        calls = {"n": 0}

        def concept_transport(_cfg, messages):
            calls["n"] += 1
            prompt = messages[1]["content"]
            if "key-value cache memory" in prompt:
                return json.dumps({
                    "concepts": [
                        {"canonical": "kv cache memory", "label": "KV cache memory", "quote": "key-value cache memory grows dynamically"},
                        {"canonical": "large language models", "label": "LLM", "quote": "key-value cache memory"},  # generic -> rejected
                        {"canonical": "hallucinated concept", "label": "Fake", "quote": "nonexistent verbatim quote"},  # hallucinated -> rejected
                    ]
                })
            if "keys and values tensors" in prompt:
                return json.dumps({
                    "concepts": [
                        {"canonical": "kv cache memory", "label": "KV cache memory", "quote": "repeatedly loading large keys and values tensors"},
                    ]
                })
            return json.dumps({
                "concepts": [
                    {"canonical": "image caption pretraining", "label": "Image-text pretraining", "quote": "transferable image representations"},
                ]
            })

        s1 = self.wb.sync_llm_concepts("ml", cfg, transport=concept_transport)
        self.assertEqual(s1["indexed"], 3)
        self.assertEqual(s1["concepts_saved"], 3)
        self.assertEqual(s1["concepts_rejected"], 2)
        self.assertEqual(calls["n"], 3)

        # Resync on unchanged docs makes 0 LLM calls.
        s2 = self.wb.sync_llm_concepts("ml", cfg, transport=concept_transport)
        self.assertEqual(s2["indexed"], 0)
        self.assertEqual(s2["unchanged"], 3)
        self.assertEqual(calls["n"], 3)

        # Query-time discover_candidates now bridges doc_kv <-> doc_mqa via llm_concept, never doc_vision!
        hybrid_res = full.discover_candidates(limit=20)
        self.assertTrue(any(
            c["signal"] == "llm_concept" and {c["source_doc"], c["target_doc"]} == {"doc_kv", "doc_mqa"}
            for c in hybrid_res["candidates"]
        ))
        self.assertNotIn("doc_vision", json.dumps(hybrid_res))

        # Scope isolation: restricted reader hiding doc_mqa gets 0 leaks.
        lim = self.wb.reader(self.wb.grant("ml-lim", "ml", documents=["doc_kv", "doc_vision"])["token"])
        self.assertNotIn("doc_mqa", json.dumps(lim.discover_candidates(limit=20)))

        # Withdrawing doc_mqa invalidates cached llm_concept immediately even before resync.
        self.wb.withdraw("ml", "doc_mqa", 2)
        self.assertNotIn("doc_mqa", json.dumps(full.discover_candidates(limit=20)))
        self.wb.sync_candidates("ml")

        # 3. Tiered denoise_candidates preserves high-confidence citations without LLM veto while filtering low-confidence noise.
        fake_payload = {
            "schema": "candidates/1",
            "visible_docs": 3,
            "candidates": [
                {
                    "id": "cand-cite",
                    "status": "unverified_candidate",
                    "signal": "citation",
                    "bridge": "RFC 7519",
                    "score": 45,
                    "definition_match": "none",
                    "source_doc": "rfc7515",
                    "target_doc": "rfc7519",
                    "source_quote": "See RFC 7519",
                    "target_quote": "JSON Web Token [RFC7519]",
                },
                {
                    "id": "cand-noise",
                    "status": "unverified_candidate",
                    "signal": "identifier",
                    "bridge": "GenericToken",
                    "score": 10,
                    "definition_match": "none",
                    "source_doc": "rfc7515",
                    "target_doc": "rfc5322",
                    "source_quote": "JWS token",
                    "target_quote": "Email header token",
                },
            ],
            "excluded_homonyms": [],
            "truncated": False,
        }

        def denoise_transport(_cfg, messages):
            # Must NOT even send the preserved citation to LLM veto!
            self.assertNotIn("cand-cite", messages[1]["content"])
            self.assertIn("cand-noise", messages[1]["content"])
            return json.dumps({"decisions": [{"id": "cand-noise", "keep": False, "reason": "unrelated domain"}]})

        denoised = llm_extract.denoise_candidates(fake_payload, cfg, transport=denoise_transport)
        self.assertTrue(denoised["denoised"])
        self.assertEqual([c["id"] for c in denoised["candidates"]], ["cand-cite"])
        self.assertEqual(denoised["candidates"][0]["tier"], "structural_preserved")
        self.assertEqual([d["id"] for d in denoised["dropped_noise"]], ["cand-noise"])

        # 4. Reject invalid JSON cleanly with SourceError.
        with self.assertRaises(SourceError):
            llm_extract.extract_concepts("ref-1", "some text", cfg, transport=lambda _c, _m: "{truncated")

        # 5. Universal boilerplate co-citations (e.g., all docs citing RFC 2119) do not falsely link unrelated docs,
        # while direct citations (A cites B where B is present) are preserved with direct_citation=True.
        self.wb.ingest_text("stds", "rfc7515", 1, "JSON Web Signature [RFC7515]. Keywords follow RFC 2119.")
        self.wb.ingest_text("stds", "rfc7519", 1, "JSON Web Token [RFC7519] uses [RFC7515]. Keywords follow RFC 2119.")
        self.wb.ingest_text("stds", "rfc5322", 1, "Internet Message Format [RFC5322]. Keywords follow RFC 2119.")
        self.wb.ingest_text("stds", "rfc9999", 1, "Unrelated Spec [RFC9999]. Keywords follow RFC 2119.")
        self.wb.sync_candidates("stds")
        sreader = self.wb.reader(self.wb.grant("stds-full", "stds")["token"])
        email_ref = sreader.search("Internet Message Format")["results"][0]["ref"]
        email_cands = sreader.discover_candidates(ref=email_ref, limit=20)["candidates"]
        self.assertEqual(email_cands, [])
        jwt_ref = sreader.search("JSON Web Token")["results"][0]["ref"]
        jwt_cands = sreader.discover_candidates(ref=jwt_ref, limit=20)["candidates"]
        self.assertTrue(any(
            c["signal"] == "citation" and c["direct_citation"] and {c["source_doc"], c["target_doc"]} == {"rfc7519", "rfc7515"}
            for c in jwt_cands
        ))
