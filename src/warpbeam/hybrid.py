"""Offline ranking experiments. No trained model or network provider."""
import hashlib
import math
import re
from collections import OrderedDict

from .contracts import SourceError
from .ingestion import TERM

MODES = ("lexical", "semantic", "h0", "h1", "h2", "h3")
RRF_K = 60
PATTERNS = {
    "doi": r"10\.\d{4,9}/[-a-z0-9._;()/]+",
    "standard": r"(?:iso|astm|gb(?:/t)?|en)\s*[-a-z]*\d{2,}(?:-\d+)*",
    "model": r"[a-z]{1,12}\d*-[a-z]*\d{2,}[a-z0-9-]*",
}


def identifier(query):
    for kind, pattern in PATTERNS.items():
        if re.search(r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])", query, re.I | re.ASCII):
            return kind
    return None


class VectorError(SourceError):
    """Only provider failures permit interactive hybrid fallback."""


class LocalVectors:
    model = "fixture-concepts/1"
    dimension = 512
    aliases = {"moisture": "water", "uptake": "absorption", "抗疲劳": "fatigue",
               "疲劳": "fatigue", "混凝土": "concrete", "强度": "strength"}

    def encode(self, texts):
        vectors = []
        for text in texts:
            for word, concept in self.aliases.items():
                if not word.isascii():
                    text = text.replace(word, f" {concept} ")
            values = [0.] * self.dimension
            for word in TERM.findall(text.casefold()):
                token = self.aliases.get(word, word)
                digest = hashlib.sha256(token.encode()).digest()
                values[int.from_bytes(digest[:4], "big") % self.dimension] += 1
            vectors.append(values)
        return vectors


class VectorCache:
    """Bounded in-memory cache scoped to a single store instance."""
    def __init__(self, provider=None, budget=None):
        self.provider = provider or LocalVectors()
        self.budget = budget
        self.cache = OrderedDict()

    def embed(self, texts, role, usage):
        model = self.provider.model, self.provider.dimension
        keys = [(*model, role, hashlib.sha256(text.encode()).digest()) for text in texts]
        found = {key: self.cache[key] for key in keys if key in self.cache}
        missing = {k: t for k, t in zip(keys, texts) if k not in found}
        usage["cache_hits"] += sum(key in found for key in keys)
        if missing:
            if self.budget is not None:
                if self.budget <= 0:
                    raise VectorError("vector_budget")
                self.budget -= 1
            usage["calls"] += 1
            usage[role] += len(missing)
            try:
                output = self.provider.encode(list(missing.values()))
            except TimeoutError:
                raise VectorError("vector_timeout") from None
            if ((self.provider.model, self.provider.dimension) != model
                    or not isinstance(output, list) or len(output) != len(missing)):
                raise VectorError("invalid_vectors")
            for key, vector in zip(missing, output):
                if (not isinstance(vector, (list, tuple)) or len(vector) != model[1]
                        or not all(type(x) in (int, float) and math.isfinite(x) for x in vector)):
                    raise VectorError("invalid_vectors")
                norm = math.hypot(*vector)
                if not norm or not math.isfinite(norm):
                    raise VectorError("invalid_vectors")
                found[key] = tuple(x / norm for x in vector)
        for key in keys:
            if key in self.cache:
                self.cache.move_to_end(key)
            else:
                self.cache[key] = found[key]
        while len(self.cache) > 512:
            self.cache.popitem(last=False)
        return [found[key] for key in keys]


def semantic(cache, query, candidates, usage, depth):
    space = cache.provider.model, cache.provider.dimension
    vector, = cache.embed([query], "queries", usage)
    matches = []
    for offset in range(0, len(candidates), 64):
        batch = candidates[offset:offset + 64]
        vectors = cache.embed([hit["snippet"] for hit in batch], "passages", usage)
        if space != (cache.provider.model, cache.provider.dimension):
            raise VectorError("invalid_vectors")
        for hit, other in zip(batch, vectors):
            cosine = sum(a*b for a, b in zip(vector, other))
            if cosine > 0:
                matches.append(dict(hit, cosine=cosine))
    return sorted(matches, key=lambda hit: (-hit["cosine"], hit["ref"]))[:depth]


def fuse(lexical, semantic_hits, weight, limit):
    merged = {}
    for route, hits in (("lexical", lexical), ("semantic", semantic_hits)):
        for rank, hit in enumerate(hits, 1):
            item = merged.setdefault(hit["ref"], dict(hit, lexical_rank=None, semantic_rank=None,
                                                     cosine=None, rrf=0.))
            item[route + "_rank"] = rank
            if route == "semantic":
                item["cosine"] = hit["cosine"]
            share = weight if route == "lexical" else 1 - weight
            item["rrf"] += share / (RRF_K + rank)
    return sorted(merged.values(), key=lambda hit: (-hit["rrf"], hit["ref"]))[:limit]


def rank(response, query, limit, cache, lexical, candidates, strict):
    mode = response["requested_mode"]
    trigger = identifier(query)
    skip = mode == "semantic" or (mode in ("h2", "h3") and not re.search("[a-zA-Z0-9]", query))
    weight = .5 if mode == "h0" else .2
    if skip:
        weight = 0.
    elif mode == "h3" and trigger:
        weight = .8
    usage = {"cache_hits": 0, "calls": 0, "queries": 0, "passages": 0, "tokens": None,
             "cost_usd": 0 if type(cache.provider) is LocalVectors else None}
    depth = max(20, limit)
    response.update(lexical_skipped=skip, lexical_weight=weight, identifier=trigger,
                    model=cache.provider.model, dimension=cache.provider.dimension,
                    normalization="l2", usage=usage, rrf_k=RRF_K, depth=depth)
    try:
        pool = candidates()
        hits = semantic(cache, query, pool, usage, depth) if pool else []
    except VectorError as exc:
        if strict or mode == "semantic":
            raise
        response.update(effective_mode="lexical", warnings=[str(exc)], lexical_skipped=False,
                        lexical_weight=1., results=lexical(limit))
        return response
    response["results"] = fuse([] if skip else lexical(depth), hits, weight, limit)
    return response
