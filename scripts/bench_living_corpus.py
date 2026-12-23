"""Living-corpus evolution & revision-audit benchmark comparing 5 paradigms (zero network)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from reproduce import fingerprint
from warpbeam import WarpBeam, __version__, editions


def _jaccard(a: str, b: str) -> float:
    sa = set(re.findall(r"[a-z0-9]+", a.casefold()))
    sb = set(re.findall(r"[a-z0-9]+", b.casefold()))
    return len(sa & sb) / len(sa | sb) if (sa or sb) else 0.0


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def run():
    """Evaluate 32 claim-citation checks across 4 living-corpus families."""
    # 16 substantive changes (must flag high-priority review / stale)
    # 16 controls (unchanged clause, verbatim moved clause, out-of-scope doc, independent claim -> must NOT false-alarm)
    cases = [
        # --- Family 1: API Spec breaking changes & independent clauses ---
        dict(id="api_rate_limit", family="api", kind="in_place_edit", substantive=True, cross_doc=False, restore=False,
             old_doc="Rate limits allow 100 requests per minute per key.\n\nPagination defaults to 50 items per page.",
             new_doc="Rate limits allow 60 requests per minute per key.\n\nPagination defaults to 50 items per page.",
             cited_idx=0),
        dict(id="api_pagination_unchanged", family="api", kind="in_place_edit", substantive=False, cross_doc=False, restore=False,
             old_doc="Rate limits allow 100 requests per minute per key.\n\nPagination defaults to 50 items per page.",
             new_doc="Rate limits allow 60 requests per minute per key.\n\nPagination defaults to 50 items per page.",
             cited_idx=1),
        dict(id="api_auth_normative", family="api", kind="in_place_edit", substantive=True, cross_doc=False, restore=False,
             old_doc="Clients SHOULD send bearer tokens over TLS 1.2 or higher.\n\nErrors return JSON problem objects.",
             new_doc="Clients MUST send bearer tokens over TLS 1.3 or higher.\n\nErrors return JSON problem objects.",
             cited_idx=0),
        dict(id="api_errors_unchanged", family="api", kind="in_place_edit", substantive=False, cross_doc=False, restore=False,
             old_doc="Clients SHOULD send bearer tokens over TLS 1.2 or higher.\n\nErrors return JSON problem objects.",
             new_doc="Clients MUST send bearer tokens over TLS 1.3 or higher.\n\nErrors return JSON problem objects.",
             cited_idx=1),
        dict(id="api_v2_supersedes_v1", family="api", kind="cross_doc_supersedes", substantive=True, cross_doc=True, restore=False,
             old_doc="Webhook signatures use HMAC-SHA1 over raw payload bytes.",
             new_doc="Webhook signatures use HMAC-SHA256 over timestamp plus raw payload bytes.",
             cited_idx=0),
        dict(id="api_v2_verbatim_moved", family="api", kind="cross_doc_supersedes", substantive=False, cross_doc=True, restore=False,
             old_doc="Idempotency keys remain valid for 24 hours after first receipt.",
             new_doc="Section 9: Operations.\n\nIdempotency keys remain valid for 24 hours after first receipt.",
             cited_idx=0),
        # --- Family 2: Compliance thresholds & dissenting objections ---
        dict(id="policy_latency_tightened", family="policy", kind="in_place_edit", substantive=True, cross_doc=False, restore=False,
             old_doc="Production inference latency limit is 5 ms at P95.\n\nAudit logs retain digests for 90 days.",
             new_doc="Production inference latency limit is 3 ms at P95.\n\nAudit logs retain digests for 90 days.",
             cited_idx=0),
        dict(id="policy_retention_unchanged", family="policy", kind="in_place_edit", substantive=False, cross_doc=False, restore=False,
             old_doc="Production inference latency limit is 5 ms at P95.\n\nAudit logs retain digests for 90 days.",
             new_doc="Production inference latency limit is 3 ms at P95.\n\nAudit logs retain digests for 90 days.",
             cited_idx=1),
        dict(id="policy_independent_doc", family="policy", kind="other_doc_changed", substantive=False, cross_doc=False, restore=False,
             old_doc="Observed benchmark latency is 4 ms on single trial.",
             new_doc="Observed benchmark latency is 4 ms on single trial.",
             cited_idx=0),
        dict(id="policy_objection_doc", family="policy", kind="other_doc_changed", substantive=False, cross_doc=False, restore=False,
             old_doc="Reviewer objection: test ran only once without thermal soak.",
             new_doc="Reviewer objection: test ran only once without thermal soak.",
             cited_idx=0),
        dict(id="policy_withdrawn", family="policy", kind="withdraw", substantive=True, cross_doc=False, restore=False,
             old_doc="Legacy cipher suite RC4 is approved for internal telemetry links.",
             new_doc=None,
             cited_idx=0),
        dict(id="policy_restored_identical", family="policy", kind="withdraw_restore", substantive=True, cross_doc=False, restore=True,
             old_doc="Temporary waiver permits single-zone failover during Q1 maintenance.",
             new_doc="Temporary waiver permits single-zone failover during Q1 maintenance.",
             cited_idx=0),
        # --- Family 3: Engineering / RFC standards ---
        dict(id="rfc_http_get_changed", family="rfc", kind="cross_doc_supersedes", substantive=True, cross_doc=True, restore=False,
             old_doc="A payload within a GET request message has no defined semantics; sending a payload body might cause rejections.",
             new_doc="A client SHOULD NOT generate content in a GET request unless it is made directly to an origin server.",
             cited_idx=0),
        dict(id="rfc_http_post_moved", family="rfc", kind="cross_doc_supersedes", substantive=False, cross_doc=True, restore=False,
             old_doc="The POST method requests that the target resource process the representation enclosed in the request.",
             new_doc="Section 9.3.3.\n\nThe POST method requests that the target resource process the representation enclosed in the request.",
             cited_idx=0),
        dict(id="rfc_tls_prf_removed", family="rfc", kind="cross_doc_supersedes", substantive=True, cross_doc=True, restore=False,
             old_doc="TLS 1.2 defines the pseudorandom function PRF using P_SHA256 for master secret derivation.",
             new_doc="TLS 1.3 replaces the custom PRF with HKDF-Extract and HKDF-Expand-Label.",
             cited_idx=0),
        dict(id="rfc_cbor_errata_num", family="rfc", kind="cross_doc_supersedes", substantive=True, cross_doc=True, restore=False,
             old_doc="Additional information value 29 is reserved for future expansion in CBOR headers.",
             new_doc="Additional information value 49 is reserved for future expansion in CBOR headers.",
             cited_idx=0),
        dict(id="rfc_out_of_scope", family="rfc", kind="cross_doc_partial_out", substantive=False, cross_doc=True, restore=False,
             old_doc="Request-line syntax defines method SP request-target SP HTTP-version CRLF.",
             new_doc="Header field framing updates section 5 only.",
             cited_idx=0),
        dict(id="rfc_json_utf8_must", family="rfc", kind="cross_doc_supersedes", substantive=True, cross_doc=True, restore=False,
             old_doc="JSON text SHALL be encoded in UTF-8, UTF-16, or UTF-32 for open interchange.",
             new_doc="JSON text exchanged outside a closed ecosystem MUST be encoded using UTF-8.",
             cited_idx=0),
        dict(id="rfc_json_verbatim_moved", family="rfc", kind="cross_doc_supersedes", substantive=False, cross_doc=True, restore=False,
             old_doc="An object structure is represented as a pair of curly brackets surrounding zero or more name/value pairs.",
             new_doc="Section 4.\n\nAn object structure is represented as a pair of curly brackets surrounding zero or more name/value pairs.",
             cited_idx=0),
        dict(id="rfc_unrelated_stable", family="rfc", kind="other_doc_changed", substantive=False, cross_doc=False, restore=False,
             old_doc="RFC 2119 key words indicate requirement levels in Internet standards.",
             new_doc="RFC 2119 key words indicate requirement levels in Internet standards.",
             cited_idx=0),
        # --- Family 4: Research preprints & datasets ---
        dict(id="paper_glue_num_rev", family="paper", kind="in_place_edit", substantive=True, cross_doc=False, restore=False,
             old_doc="BERT pushes the GLUE benchmark score to 80.4% absolute improvement.\n\nTraining uses masked language modeling.",
             new_doc="BERT pushes the GLUE benchmark score to 80.5% absolute improvement.\n\nTraining uses masked language modeling.",
             cited_idx=0),
        dict(id="paper_mlm_unchanged", family="paper", kind="in_place_edit", substantive=False, cross_doc=False, restore=False,
             old_doc="BERT pushes the GLUE benchmark score to 80.4% absolute improvement.\n\nTraining uses masked language modeling.",
             new_doc="BERT pushes the GLUE benchmark score to 80.5% absolute improvement.\n\nTraining uses masked language modeling.",
             cited_idx=1),
        dict(id="paper_lora_rank_rev", family="paper", kind="in_place_edit", substantive=True, cross_doc=False, restore=False,
             old_doc="LoRA rank r=4 matches full fine-tuning across all tested sequence lengths.\n\nAdapter weights merge at inference.",
             new_doc="LoRA rank r=8 matches full fine-tuning across all tested sequence lengths.\n\nAdapter weights merge at inference.",
             cited_idx=0),
        dict(id="paper_lora_merge_unchanged", family="paper", kind="in_place_edit", substantive=False, cross_doc=False, restore=False,
             old_doc="LoRA rank r=4 matches full fine-tuning across all tested sequence lengths.\n\nAdapter weights merge at inference.",
             new_doc="LoRA rank r=8 matches full fine-tuning across all tested sequence lengths.\n\nAdapter weights merge at inference.",
             cited_idx=1),
        dict(id="paper_retracted", family="paper", kind="withdraw", substantive=True, cross_doc=False, restore=False,
             old_doc="Room-temperature ambient-pressure superconductivity was observed in sample LK-99.",
             new_doc=None,
             cited_idx=0),
        dict(id="paper_restore_identical_1", family="paper", kind="withdraw_restore", substantive=True, cross_doc=False, restore=True,
             old_doc="RAG-Sequence marginalizes over retrieved passages per generated output sequence.",
             new_doc="RAG-Sequence marginalizes over retrieved passages per generated output sequence.",
             cited_idx=0),
        dict(id="paper_restore_identical_2", family="paper", kind="withdraw_restore", substantive=True, cross_doc=False, restore=True,
             old_doc="Dense passage retrieval encodes questions and passages with dual BERT encoders.",
             new_doc="Dense passage retrieval encodes questions and passages with dual BERT encoders.",
             cited_idx=0),
        dict(id="paper_stable_control_1", family="paper", kind="other_doc_changed", substantive=False, cross_doc=False, restore=False,
             old_doc="Scaled dot-product attention divides by the square root of key dimension dk.",
             new_doc="Scaled dot-product attention divides by the square root of key dimension dk.",
             cited_idx=0),
        dict(id="paper_stable_control_2", family="paper", kind="other_doc_changed", substantive=False, cross_doc=False, restore=False,
             old_doc="FlashAttention tiles QKV blocks in SRAM to reduce HBM memory transfers.",
             new_doc="FlashAttention tiles QKV blocks in SRAM to reduce HBM memory transfers.",
             cited_idx=0),
        dict(id="paper_section_renumber", family="paper", kind="in_place_edit", substantive=True, cross_doc=False, restore=False,
             old_doc="Safety verification requirements are specified in Section 12 of the protocol.\n\nData is stored in UTF-8.",
             new_doc="Safety verification requirements are specified in Section 11 of the protocol.\n\nData is stored in UTF-8.",
             cited_idx=0),
        dict(id="paper_utf8_unchanged", family="paper", kind="in_place_edit", substantive=False, cross_doc=False, restore=False,
             old_doc="Safety verification requirements are specified in Section 12 of the protocol.\n\nData is stored in UTF-8.",
             new_doc="Safety verification requirements are specified in Section 11 of the protocol.\n\nData is stored in UTF-8.",
             cited_idx=1),
        dict(id="paper_other_control_3", family="paper", kind="other_doc_changed", substantive=False, cross_doc=False, restore=False,
             old_doc="Multi-query attention shares key and value projections across attention heads.",
             new_doc="Multi-query attention shares key and value projections across attention heads.",
             cited_idx=0),
    ]

    assert sum(c["substantive"] for c in cases) == 16
    assert sum(not c["substantive"] for c in cases) == 16

    systems = {
        "whole_repo_git_head": dict(sub_miss=0, false_high=0, cross_miss=0, restore_miss=0),
        "git_per_file": dict(sub_miss=0, false_high=0, cross_miss=0, restore_miss=0),
        "content_hash_kv": dict(sub_miss=0, false_high=0, cross_miss=0, restore_miss=0),
        "similarity_auto_rebind": dict(sub_miss=0, false_high=0, cross_miss=0, restore_miss=0),
        "warpbeam": dict(sub_miss=0, false_high=0, cross_miss=0, restore_miss=0),
    }
    wb_latencies_ms = []

    def record(sys_name, case, flagged_high):
        s = systems[sys_name]
        if case["substantive"] and not flagged_high:
            s["sub_miss"] += 1
            if case["cross_doc"]:
                s["cross_miss"] += 1
            if case["restore"]:
                s["restore_miss"] += 1
        if (not case["substantive"]) and flagged_high:
            s["false_high"] += 1

    with TemporaryDirectory() as tmp:
        wb = WarpBeam(tmp)
        for case in cases:
            cid = case["id"]
            old_paras = case["old_doc"].split("\n\n")
            cited_text = old_paras[case["cited_idx"]]
            new_paras = case["new_doc"].split("\n\n") if case["new_doc"] is not None else []

            # --- Baselines ---
            # 1. Whole-repo Git HEAD: any corpus commit invalidates everything
            record("whole_repo_git_head", case, True)

            # 2. Per-file Git: flags any edit/withdraw/restore to same doc; misses cross-doc; over-flags unchanged clauses in edited file
            git_flagged = case["kind"] in ("in_place_edit", "withdraw", "withdraw_restore")
            record("git_per_file", case, git_flagged)

            # 3. Content-hash KV: compares hash of cited chunk against chunks present in same doc
            new_hashes = {_sha(p) for p in new_paras}
            if case["kind"] in ("cross_doc_supersedes", "cross_doc_partial_out", "other_doc_changed"):
                kv_flagged = False
            elif case["kind"] == "withdraw":
                kv_flagged = True
            else:
                kv_flagged = _sha(cited_text) not in new_hashes
            record("content_hash_kv", case, kv_flagged)

            # 4. Similarity auto-rebind (Jaccard >= 0.60 silently rebinds to closest passage in same doc)
            if case["kind"] == "withdraw":
                sim_flagged = True
            elif case["kind"] in ("other_doc_changed", "cross_doc_partial_out"):
                sim_flagged = False
            elif case["kind"] == "cross_doc_supersedes":
                sim_flagged = False  # No cross-doc link tracking
            else:
                best = max((_jaccard(cited_text, p) for p in new_paras), default=0.0)
                sim_flagged = best < 0.60
            record("similarity_auto_rebind", case, sim_flagged)

            # --- WarpBeam real execution ---
            dom = "bench"
            doc_old = f"{cid}_v1"
            wb.ingest_text(dom, doc_old, 1, case["old_doc"])
            grant = wb.grant(f"r_{cid}", dom)
            reader = wb.reader(grant["token"])

            # Locate exact cited passage ref
            probe_word = max(re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", cited_text), key=len)
            hits = [h for h in reader.search(probe_word, limit=50)["results"] if h["doc_id"] == doc_old]
            ref = next(h["ref"] for h in hits if h["snippet"] == cited_text)

            t0 = perf_counter_ns()
            if case["kind"] == "in_place_edit":
                pinned = editions.run(Path(tmp), "pin", {
                    "name": cid, "reviewer": "bench", "published": "2026-01-01",
                    "report": {"items": [{"ref": ref}], "claims": [{"id": "c0", "requires": [0]}]},
                })
                wb.ingest_text(dom, doc_old, 2, case["new_doc"])
                new_first_word = max(re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", new_paras[0]), key=len)
                new_ref = next(h["ref"] for h in reader.search(new_first_word, limit=50)["results"] if h["doc_id"] == doc_old)
                editions.run(Path(tmp), "select", {
                    "project": pinned["project"], "expected": 1, "reviewer": "bench",
                    "relation": "revision", "target": new_ref, "scope": [0],
                    "published": "2026-06-01", "effective_from": "2026-06-01", "effective_until": None,
                })
                cmp = editions.compare(Path(tmp), grant["token"], {"project": pinned["project"], "as_of": "2026-06-15"})
                wb_flagged = any(r["priority"] == "first" for r in cmp["review"])
            elif case["kind"] == "cross_doc_supersedes":
                doc_new = f"{cid}_v2"
                pinned = editions.run(Path(tmp), "pin", {
                    "name": cid, "reviewer": "bench", "published": "2026-01-01",
                    "report": {"items": [{"ref": ref}], "claims": [{"id": "c0", "requires": [0]}]},
                })
                wb.ingest_text(dom, doc_new, 1, case["new_doc"])
                new_word = max(re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", new_paras[0]), key=len)
                new_ref = next(h["ref"] for h in reader.search(new_word, limit=50)["results"] if h["doc_id"] == doc_new)
                editions.run(Path(tmp), "select", {
                    "project": pinned["project"], "expected": 1, "reviewer": "bench",
                    "relation": "supersedes", "target": new_ref, "scope": [0],
                    "published": "2026-06-01", "effective_from": "2026-06-01", "effective_until": None,
                })
                cmp = editions.compare(Path(tmp), grant["token"], {"project": pinned["project"], "as_of": "2026-06-15"})
                wb_flagged = any(r["priority"] == "first" for r in cmp["review"])
            elif case["kind"] == "cross_doc_partial_out":
                doc_new = f"{cid}_v2"
                # Doc has two clauses: clause 0 (header framing, in partial scope) and clause 1 (request-line, out of scope)
                wb.ingest_text(dom, f"{cid}_base", 1, "Header field framing defines transfer syntax.\n\n" + case["old_doc"])
                hits_base = [h for h in reader.search("Header", limit=20)["results"] if h["doc_id"] == f"{cid}_base"]
                ref_in = hits_base[0]["ref"]
                hits_out = [h for h in reader.search(probe_word, limit=20)["results"] if h["doc_id"] == f"{cid}_base"]
                ref_out = next(h["ref"] for h in hits_out if h["snippet"] == cited_text)
                pinned = editions.run(Path(tmp), "pin", {
                    "name": cid, "reviewer": "bench", "published": "2026-01-01",
                    "report": {
                        "items": [{"ref": ref_in}, {"ref": ref_out}],
                        "claims": [{"id": "c_in", "requires": [0]}, {"id": "c_out", "requires": [1]}],
                    },
                })
                wb.ingest_text(dom, doc_new, 1, case["new_doc"])
                new_ref = next(h["ref"] for h in reader.search("Header", limit=20)["results"] if h["doc_id"] == doc_new)
                editions.run(Path(tmp), "select", {
                    "project": pinned["project"], "expected": 1, "reviewer": "bench",
                    "relation": "partial", "target": new_ref, "scope": [0],
                    "published": "2026-06-01", "effective_from": "2026-06-01", "effective_until": None,
                })
                cmp = editions.compare(Path(tmp), grant["token"], {"project": pinned["project"], "as_of": "2026-06-15"})
                wb_flagged = any(r["id"] == "c_out" and r["priority"] == "first" for r in cmp["review"])
            elif case["kind"] == "withdraw":
                wb.withdraw(dom, doc_old, 2)
                aud = reader.audit_report([ref], [{"id": "c0", "requires": [0]}])
                wb_flagged = bool(aud["review"])
            elif case["kind"] == "withdraw_restore":
                wb.withdraw(dom, doc_old, 2)
                wb.ingest_text(dom, doc_old, 3, case["new_doc"])
                aud = reader.audit_report([ref], [{"id": "c0", "requires": [0]}])
                wb_flagged = bool(aud["review"])
            else:  # other_doc_changed
                wb.ingest_text(dom, f"{cid}_unrelated", 1, "Unrelated specification changed.")
                aud = reader.audit_report([ref], [{"id": "c0", "requires": [0]}])
                wb_flagged = bool(aud["review"])
            wb_latencies_ms.append(round((perf_counter_ns() - t0) / 1e6, 3))
            record("warpbeam", case, wb_flagged)

    return {
        "schema": "living-corpus-bench/1",
        "version": __version__,
        "source_sha256": fingerprint(),
        "python": sys.version.split()[0],
        "methodology_note": (
            "WarpBeam executes live SQLite/editions APIs (with explicit reviewer-registered cross-document "
            "edition relations via editions.select); baselines are deterministic rule-based models "
            "representing whole-repo HEAD, per-file history, chunk content-hash KV, and Jaccard>=0.60 auto-rebind."
        ),
        "cases": len(cases),
        "substantive_total": 16,
        "controls_total": 16,
        "cross_doc_substantive": sum(1 for c in cases if c["substantive"] and c["cross_doc"]),
        "identical_restore_total": sum(1 for c in cases if c["restore"]),
        "warpbeam_audit_p50_ms": round(median(wb_latencies_ms), 3),
        "systems": systems,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
