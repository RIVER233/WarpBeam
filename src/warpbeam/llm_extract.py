"""Strictly opt-in cheap-LLM candidate extractor with fail-closed verbatim verification.

Zero third-party dependencies (stdlib urllib.request against any OpenAI-compatible
chat completions API, e.g. DeepSeek, Gemini Flash, SiliconFlow, OpenRouter, Ollama).
Never writes to graph_links or bypasses owner approval; every proposed quote and
definition is verified verbatim against the caller's ScopedReader before returning.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any, Callable
import urllib.error
import urllib.request

from . import graph
from .contracts import SourceError

ALLOWED_KINDS = frozenset({"estimates", "association", "mentions", "cites"})
ALLOWED_STANCES = frozenset({"neutral", "observed", "not_observed"})
ALLOWED_SIDES = frozenset({"left", "right", ""})

_GENERIC_CONCEPTS = frozenset({
    "model", "models", "method", "methods", "system", "systems", "algorithm", "algorithms",
    "performance", "efficiency", "accuracy", "latency", "throughput", "benchmark", "benchmarks",
    "machine learning", "deep learning", "neural network", "neural networks", "artificial intelligence",
    "large language model", "large language models", "language model", "language models", "llm", "llms",
    "transformer", "transformers", "state-of-the-art", "pre-training", "training", "inference",
    "computer vision", "natural language processing", "data", "dataset", "datasets", "experiment",
    "protocol", "specification", "standard", "security", "network", "internet", "software",
})

SYSTEM_PROMPT = (
    "You extract candidate evidence edges from ONE verbatim source passage.\n"
    "Return ONLY a JSON object: {\"proposals\": [...]}.\n"
    "Each proposal MUST have keys: left, right, kind (estimates|association|mentions|cites), "
    "quote, definition, condition, side (left|right|\"\"), stance (neutral|observed|not_observed).\n"
    "CRITICAL: quote, definition (if non-empty), and condition (if non-empty) MUST be exact "
    "verbatim substrings copied from the passage. Never paraphrase or invent text."
)

CONCEPT_SYSTEM_PROMPT = (
    "You normalize specific technical mechanisms and domain concepts from ONE passage so that "
    "documents discussing the same concrete technical problem with different wording can be linked.\n"
    "Return ONLY a JSON object: {\"concepts\": [...]}.\n"
    "Emit 2 to 6 SPECIFIC technical concepts. Each item MUST have keys:\n"
    "  - canonical: lowercase canonical technical phrase (2-5 words) using standard field terminology "
    "(e.g. 'kv cache memory', 'attention memory bandwidth', 'post-training quantization', "
    "'activation outliers', 'weight-only quantization', 'json web signature', 'dns over https').\n"
    "  - label: concise display label.\n"
    "  - quote: an EXACT verbatim substring copied from the passage proving this concept is discussed.\n"
    "STRICT EXCLUSIONS: NEVER emit generic terms like 'large language models', 'transformers', "
    "'deep learning', 'neural networks', 'state-of-the-art', 'efficiency', 'performance', 'benchmark', "
    "'protocol', or 'security'. Focus strictly on concrete mechanisms, bottlenecks, or standards."
)

DENOISE_SYSTEM_PROMPT = (
    "You filter candidate cross-document links to remove spurious noise while keeping genuine technical bridges.\n"
    "Each candidate provides two verbatim excerpts from two documents and a shared bridge signal.\n"
    "Return ONLY JSON: {\"decisions\": [{\"id\": \"...\", \"keep\": true|false, \"reason\": \"...\"}]}.\n"
    "Keep ONLY when both excerpts genuinely address the same specific technical mechanism, protocol family, "
    "shared bottleneck, or direct comparison.\n"
    "Set keep=false for unrelated domains (e.g., computer vision vs LLM serving, email format vs JWT crypto), "
    "generic boilerplate ('state-of-the-art', '2-4x'), or homonyms with different meanings."
)


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    timeout: float = 30.0
    max_tokens: int = 2048
    thinking: str | None = None
    extra_body: dict[str, Any] | None = None


def _build_request_body(config: LLMConfig, messages: list[dict[str, str]]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": config.model,
        "temperature": 0,
        "max_tokens": config.max_tokens,
        "response_format": {"type": "json_object"},
        "messages": messages,
    }
    if config.thinking is not None:
        body["thinking"] = {"type": config.thinking}
    if config.extra_body:
        body.update(config.extra_body)
    return body


def _default_transport(config: LLMConfig, messages: list[dict[str, str]]) -> str:
    url = config.base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    body = json.dumps(_build_request_body(config, messages)).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "warpbeam-llm-extract/0.2",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=config.timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise SourceError(f"llm_transport_error:{type(exc).__name__}") from None
    try:
        choice = payload["choices"][0]
        if choice.get("finish_reason") == "length":
            raise SourceError("llm_truncated")
        return str(choice["message"]["content"])
    except (KeyError, IndexError, TypeError):
        raise SourceError("llm_invalid_response") from None


def _parse_json_payload(raw: str) -> list[dict[str, Any]]:
    text = raw.strip()
    if text.startswith("```"):
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        raise SourceError("llm_invalid_json") from None
    if isinstance(parsed, dict) and isinstance(parsed.get("proposals"), list):
        return parsed["proposals"]
    if isinstance(parsed, list):
        return parsed
    raise SourceError("llm_invalid_schema")


def _unique_substring(body: str, sub: str) -> str | None:
    if not sub:
        return None
    idx = body.find(sub)
    if idx < 0:
        return "hallucinated_quote"
    if body.find(sub, idx + 1) >= 0:
        return "ambiguous_quote"
    return None


def verify_proposals(ref: str, passage_text: str, raw_proposals: list[Any], *, model: str) -> dict[str, Any]:
    """Fail-closed verification of raw LLM proposals against one resolved passage."""
    verified: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()

    for item in raw_proposals[:16]:
        if not isinstance(item, dict):
            rejected.append({"reason": "invalid_schema"})
            continue
        left = str(item.get("left", "")).strip()
        right = str(item.get("right", "")).strip()
        kind = str(item.get("kind", "")).strip()
        quote = str(item.get("quote", "")).strip()
        definition = str(item.get("definition", "")).strip()
        condition = str(item.get("condition", "")).strip()
        side = str(item.get("side", "")).strip()
        stance = str(item.get("stance", "neutral")).strip()

        if not left or not right or left.casefold() == right.casefold() or len(left) > 100 or len(right) > 100:
            rejected.append({"reason": "invalid_concepts", "left": left, "right": right})
            continue
        if kind not in ALLOWED_KINDS or stance not in ALLOWED_STANCES or side not in ALLOWED_SIDES:
            rejected.append({"reason": "invalid_enum", "kind": kind, "stance": stance, "side": side})
            continue
        if not quote:
            rejected.append({"reason": "missing_quote"})
            continue

        err = _unique_substring(passage_text, quote)
        if err:
            rejected.append({"reason": err, "field": "quote"})
            continue
        for fname, val in (("definition", definition), ("condition", condition)):
            if val:
                ferr = _unique_substring(passage_text, val)
                if ferr:
                    rejected.append({"reason": ferr, "field": fname})
                    err = ferr
                    break
        if err:
            continue

        if stance == "observed" and graph._NEGATIVE.search(quote):
            rejected.append({"reason": "stance_conflict", "quote": quote[:80]})
            continue
        if stance == "not_observed" and not graph._NEGATIVE.search(quote):
            rejected.append({"reason": "stance_conflict", "quote": quote[:80]})
            continue

        sig = (left.casefold(), right.casefold(), kind, quote)
        if sig in seen:
            continue
        seen.add(sig)
        verified.append({
            "status": "llm_proposal",
            "verified_verbatim": True,
            "model": model,
            "ref": ref,
            "left": left,
            "right": right,
            "kind": kind,
            "quote": quote,
            "definition": definition,
            "condition": condition,
            "side": side or ("right" if definition else ""),
            "stance": stance,
        })

    return {
        "schema": "llm_proposals/1",
        "ref": ref,
        "model": model,
        "proposals": verified,
        "rejected": rejected,
    }


def propose_from_reader(
    reader,
    ref: str,
    config: LLMConfig,
    *,
    transport: Callable[[LLMConfig, list[dict[str, str]]], str] | None = None,
) -> dict[str, Any]:
    """Read one passage via ScopedReader, ask cheap LLM for candidate edges, verify verbatim."""
    resolved = reader.resolve(ref)
    text = resolved["text"]
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Reference: {ref}\nPassage:\n{text}"},
    ]
    call = transport or _default_transport
    raw_content = call(config, messages)
    raw_proposals = _parse_json_payload(raw_content)
    return verify_proposals(ref, text, raw_proposals, model=config.model)


def _norm_canonical(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff\s-]", " ", text.strip().casefold())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -")
    return cleaned


def verify_concepts(ref: str, passage_text: str, raw_concepts: list[Any], *, model: str) -> dict[str, Any]:
    """Fail-closed verification of normalized concept anchors against one passage."""
    verified: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_concepts[:10]:
        if not isinstance(item, dict):
            rejected.append({"reason": "invalid_schema"})
            continue
        canonical = _norm_canonical(str(item.get("canonical", "")))
        label = str(item.get("label", "")).strip() or canonical
        quote = str(item.get("quote", "")).strip()
        if not canonical or len(canonical) < 3 or len(canonical) > 64 or canonical.isdigit():
            rejected.append({"reason": "invalid_canonical", "canonical": canonical})
            continue
        if canonical in _GENERIC_CONCEPTS:
            rejected.append({"reason": "generic_concept", "canonical": canonical})
            continue
        if not quote or quote not in passage_text:
            rejected.append({"reason": "hallucinated_quote", "canonical": canonical})
            continue
        if canonical in seen:
            continue
        seen.add(canonical)
        verified.append({
            "canonical": canonical,
            "label": label[:80],
            "quote": quote[:320],
            "ref": ref,
            "model": model,
        })
    return {
        "schema": "llm_concepts/1",
        "ref": ref,
        "model": model,
        "concepts": verified,
        "rejected": rejected,
    }


def extract_concepts(
    ref: str,
    passage_text: str,
    config: LLMConfig,
    *,
    transport: Callable[[LLMConfig, list[dict[str, str]]], str] | None = None,
) -> dict[str, Any]:
    """Extract fail-closed verbatim-anchored canonical concepts from one passage."""
    messages = [
        {"role": "system", "content": CONCEPT_SYSTEM_PROMPT},
        {"role": "user", "content": f"Reference: {ref}\nPassage:\n{passage_text[:2400]}"},
    ]
    call = transport or _default_transport
    raw = call(config, messages)
    text = raw.strip()
    if text.startswith("```"):
        text = "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith("```")).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        raise SourceError("llm_invalid_json") from None
    raw_list = parsed.get("concepts") if isinstance(parsed, dict) and isinstance(parsed.get("concepts"), list) else None
    if raw_list is None:
        raise SourceError("llm_invalid_schema")
    return verify_concepts(ref, passage_text, raw_list, model=config.model)


def denoise_candidates(
    candidates_payload: dict[str, Any],
    config: LLMConfig,
    *,
    transport: Callable[[LLMConfig, list[dict[str, str]]], str] | None = None,
) -> dict[str, Any]:
    """Tiered candidate filter: preserve structural citations/matched definitions; LLM-denoise low-confidence leads.

    Strictly operates on already scope-authorized candidates; never invents new documents or writes graph_links.
    """
    cands = list(candidates_payload.get("candidates") or [])
    preserved: list[dict[str, Any]] = []
    review_pool: list[dict[str, Any]] = []
    for c in cands:
        is_direct_cite = c.get("signal") == "citation" and c.get("direct_citation", True)
        is_matched_def = c.get("signal") == "definition" and c.get("definition_match") == "matched"
        if is_direct_cite or is_matched_def:
            entry = dict(c)
            entry["tier"] = "structural_preserved"
            preserved.append(entry)
        else:
            review_pool.append(c)

    if not review_pool:
        return {
            **candidates_payload,
            "candidates": preserved,
            "denoised": True,
            "dropped_noise": [],
        }

    items = []
    for c in review_pool[:16]:
        items.append({
            "id": c["id"],
            "signal": c["signal"],
            "bridge": c["bridge"],
            "source_doc": c["source_doc"],
            "source_quote": str(c.get("source_quote", ""))[:320],
            "target_doc": c["target_doc"],
            "target_quote": str(c.get("target_quote", ""))[:320],
        })
    messages = [
        {"role": "system", "content": DENOISE_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps({"candidates": items}, ensure_ascii=False)},
    ]
    call = transport or _default_transport
    raw = call(config, messages)
    text = raw.strip()
    if text.startswith("```"):
        text = "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith("```")).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        raise SourceError("llm_invalid_json") from None
    decisions_raw = parsed.get("decisions") if isinstance(parsed, dict) and isinstance(parsed.get("decisions"), list) else None
    if decisions_raw is None:
        raise SourceError("llm_invalid_schema")

    decision_map: dict[str, tuple[bool, str]] = {}
    for d in decisions_raw:
        if isinstance(d, dict) and isinstance(d.get("id"), str) and isinstance(d.get("keep"), bool):
            decision_map[d["id"]] = (d["keep"], str(d.get("reason", ""))[:160])

    kept: list[dict[str, Any]] = list(preserved)
    dropped: list[dict[str, Any]] = []
    for i, c in enumerate(review_pool):
        if i >= 16:
            continue
        keep, reason = decision_map.get(c["id"], (False, "unconfirmed_by_denoiser"))
        if keep:
            entry = dict(c)
            entry["tier"] = "llm_denoised"
            if reason:
                entry["denoise_reason"] = reason
            kept.append(entry)
        else:
            dropped.append({
                "id": c["id"],
                "signal": c["signal"],
                "bridge": c["bridge"],
                "source_doc": c["source_doc"],
                "target_doc": c["target_doc"],
                "reason": reason,
            })

    kept.sort(key=lambda r: (-int(r.get("score", 0)), r["source_doc"], r["target_doc"], r["id"]))
    return {
        **candidates_payload,
        "candidates": kept,
        "denoised": True,
        "dropped_noise": dropped,
        "not_reviewed": [c["id"] for c in review_pool[16:]],
        "review_budget_exhausted": len(review_pool) > 16,
    }
