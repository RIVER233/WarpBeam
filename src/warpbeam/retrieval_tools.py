"""Optional batch retrieval for a single MCP reader and host-selected local encoder."""
import sqlite3

from . import access, passage_index, projection
from .contracts import SourceError
from .store import SourceStore

DOCUMENTS = "search_documents"
PASSAGES = "search_passages"
BLOCKS = "search_blocks"
STATUS = "vector_status"
SYNC = "sync_vectors"
NAMES = (DOCUMENTS, PASSAGES, BLOCKS, STATUS, SYNC)
MODES = {DOCUMENTS: ("bm25", "dense", "rrf", "linear"),
         PASSAGES: ("bm25", "passage", "linear", "protected", "coverage")}


def _tool(name, description, required, **fields):
    return dict(name=name, description=description, inputSchema=dict(
        type="object", properties=fields, required=required, additionalProperties=False),
        annotations=dict(readOnlyHint=name != SYNC, destructiveHint=name == SYNC, openWorldHint=False))


class Retrieval:
    def __init__(self, home, token, provider=None, *, sync_budget=0, unavailable=False):
        self.home, self.token, self.provider = home, token, provider
        self.encoder = getattr(provider, "label", "local")
        self.sync_budget = sync_budget
        self.unavailable = unavailable
        self.memory = None

    def close(self):
        if self.memory is not None:
            self.memory.close()
            self.memory = None

    def _grant(self, session=None):
        connection = session._read_connection() if session else SourceStore(self.home, readonly=True).connect()
        with connection as db:
            db.execute("BEGIN")
            try:
                grant = access.authorize(db, self.token, allow_files=True)
            except SourceError:
                self.close()
                raise
            if grant["role"] != "reader":
                raise SourceError("denied")
            return grant

    def catalog(self):
        grant = self._grant()
        local = bool(grant.get("in_place"))
        storage = "session RAM only" if local else "library SQLite"
        semantic = self.provider is not None and (not local or self.sync_budget > 0)
        about = (" Reader scope only. Scans visible text per batch. BM25 is local and model-free. "
                 "Results are unverified. Check gaps and resolve exact quotes before citing.")
        if semantic:
            about += (f" Other modes encode distinct queries locally with {self.encoder} against a complete index. "
                      "Use vector_status to inspect the configured space.")
        elif self.provider is not None:
            about += " In-place vector search requires the host to enable session sync."
        elif self.unavailable:
            about += " Local encoder unavailable. Ask the owner to check the pinned BGE installation."
        fields = dict(queries=dict(type="array", minItems=1, maxItems=16,
                                   items=dict(type="string", minLength=1, maxLength=4096)),
                      limit=dict(type="integer", minimum=1, maximum=10, default=5))
        for name, desc in ((DOCUMENTS, "Rank documents. first_ref opens the first passage."),
                           (PASSAGES, "Batch queries in input order. One candidate ref per ranked document. "
                            "BM25 accepts partial matches including Chinese bigrams. If listed, use "
                            "resolve_evidence for up to 64 distinct refs together. Its snapshot_id differs "
                            "from this search snapshot. For extra context use read with the same ref, "
                            "offset=max(0, ordinal-1), limit=3. ordinal is zero-based within the document.")):
            modes = list(MODES[name]) if semantic else ["bm25"]
            yield _tool(name, desc + about, ["queries"], **fields, mode=dict(type="string", enum=modes, default="bm25"))
        if self.provider is None:
            return
        if semantic:
            yield _tool(BLOCKS, "Fuse lexical and passage vectors, deduplicate blocks and return refs." + about,
                        ["queries"], **fields)
        index = dict(type="string", enum=["documents", "passages"])
        yield _tool(STATUS, "Scan reader-visible index for missing and reusable inputs, space and vector bytes. "
                    "No encoding or writes. Blocks share passage vectors. Storage: " + storage, ["index"], index=index)
        if self.sync_budget:
            yield _tool(SYNC, "Encode missing visible source text locally and replace affected vectors in "
                        + storage + ". Budget counts inputs per call. Returns indexed, reused and gaps. "
                        "Check vector_status first. Over budget makes no model call.", ["index", "budget"],
                        index=index, budget=dict(type="integer", minimum=0, maximum=self.sync_budget))

    def call(self, name, args, *, session=None):
        grant = self._grant(session)
        local = bool(grant.get("in_place"))
        if local and self.memory is None:
            self.memory = sqlite3.connect(":memory:")
        if name not in NAMES or not isinstance(args, dict):
            raise SourceError("invalid_arguments")
        if name in (STATUS, SYNC):
            if self.provider is None:
                raise SourceError("encoder_unavailable")
            if name == SYNC and not self.sync_budget:
                raise SourceError("denied")
            index = args.get("index")
            expected = {"index"} if name == STATUS else {"index", "budget"}
            if index not in ("documents", "passages") or set(args) != expected:
                raise SourceError("invalid_arguments")
            budget = args.get("budget", 0)
            if type(budget) is not int or not 0 <= budget <= self.sync_budget:
                raise SourceError("vector_budget")
            engine = projection if index == "documents" else passage_index
            result = engine.sync(self.home, None, self.provider, token=self.token, memory=self.memory,
                                 budget=budget, estimate=name == STATUS)
            result.update(index=index, encoder=self.encoder,
                          storage="session" if local else "library",
                          sync_limit=self.sync_budget, dimension=self.provider.dimension)
        else:
            mode = "blocks" if name == BLOCKS else args.get("mode", "bm25")
            queries, limit = args.get("queries"), args.get("limit", 5)
            if (set(args) - {"queries", "limit", "mode"} or not isinstance(queries, list)
                    or any(not isinstance(q, str) or any(0xd800 <= ord(c) <= 0xdfff for c in q) for q in queries)
                    or not 1 <= len(queries) <= 16 or type(limit) is not int or not 1 <= limit <= 10
                    or (name == BLOCKS and "mode" in args) or mode not in MODES.get(name, ("blocks",))):
                raise SourceError("invalid_arguments")
            if mode != "bm25" and self.provider is None:
                raise SourceError("encoder_unavailable")
            if mode != "bm25" and local and not self.sync_budget:
                raise SourceError("denied")
            engine = projection if name == DOCUMENTS else passage_index
            result = engine.search(self.home, self.token, queries, self.provider, mode=mode,
                                   limit=limit, memory=self.memory, session=session)
            if name == BLOCKS:
                for batch in result["results"]:
                    for hit in batch["blocks"]:
                        del hit["text"]
            result["mode"] = mode
        result.setdefault("gaps", [])
        return result
