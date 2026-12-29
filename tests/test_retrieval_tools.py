"""Use actual MCP dispatch with a deterministic local encoder."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import StaleEvidenceError, WarpBeam, inplace, mcp
from warpbeam.retrieval_tools import Retrieval
from warpbeam.service import Service


class Encoder:
    model = "synthetic/1"
    dimension = 2
    callback = None

    def __init__(self):
        self.inputs = []

    def encode(self, texts, *, role):
        self.inputs.append((role, texts))
        if self.callback:
            self.callback()
        return [[int("water" in t or "aqua" in t), 0.1] for t in texts]


class BatchReader(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wb = WarpBeam(self.root / "home")
        self.encoder = Encoder()
        self.wb.ingest_text("lab", "one", 1, "aqua\n\nstone")
        self.wb.ingest_text("lab", "two", 1, "water secret")
        self.grant = self.wb.grant("reader", "lab", documents=["one"])

    def start(self, provider=None, budget=0, *, discovery=False):
        token = self.grant["token"]
        tools = Retrieval(self.wb.home, token, provider, sync_budget=budget)
        self.addCleanup(tools.close)
        self.session = mcp.Session(Service(self.wb.home), token, retrieval=tools, discovery=discovery)
        self.session.phase = "ready"
        result = self.session.dispatch(dict(id=1, jsonrpc="2.0", method="tools/list"))["result"]
        self.descriptions = {t["name"]: t["description"] for t in result["tools"]}
        return {t["name"]: t["inputSchema"]["properties"] for t in result["tools"]}

    def call(self, name, **args):
        response = self.session.dispatch(dict(id=2, jsonrpc="2.0", method="tools/call",
                                              params=dict(name=name, arguments=args)))["result"]
        body = response["structuredContent"]
        self.assertEqual(response["isError"], "error" in body)
        return body

    def test_chinese_search_and_table_navigation(self):
        self.wb.ingest_text("lab", "one", 2, "概述\n\n试样特征\n\n表 1 切向约束\n\n|工况|荷载|\n|---|---|\n|自由|28|")
        self.start()
        question = "切向约束如何影响试样"
        self.assertFalse(self.call("search", query=question)["results"])
        self.assertTrue(self.call("search", query="切向 约束")["results"])
        result = self.call("search_passages", queries=[question])
        self.assertEqual(result["status"], "unverified_candidate")
        hit, = result["results"][0]["bm25"]
        self.assertEqual(hit["ordinal"], 2)
        page = self.call("read", ref=hit["ref"], offset=hit["ordinal"]-1, limit=3)
        self.assertEqual(page["passages"][1]["ref"], hit["ref"])
        self.assertIn("28", page["passages"][2]["snippet"])
        self.wb.ingest_text("lab", "one", 3, "新版本")
        with self.wb.reader(self.grant["token"]) as reader:
            with self.assertRaises(StaleEvidenceError):
                reader.read(hit["ref"], offset=hit["ordinal"])

    def test_batch_resolve_preserves_query_order_and_checks_snapshot(self):
        self.assertNotIn("resolve_evidence", self.start())
        self.assertIn("resolve_evidence", self.start(discovery=True))
        self.assertIn("resolve_evidence", self.descriptions["search_passages"])
        batch = self.call("search_passages", queries=["stone", "secret", "aqua", "stone"], limit=1)
        hits = [row["bm25"] for row in batch["results"]]
        refs = list(dict.fromkeys(hit["ref"] for group in hits for hit in group))
        self.assertEqual(len(refs), 2)
        items = [{"ref": ref} for ref in refs]
        checked = self.call("resolve_evidence", items=items)
        by_ref = dict(zip(refs, checked["results"], strict=True))
        self.assertEqual([[by_ref[h["ref"]]["text"] for h in group] for group in hits],
                         [["stone"], [], ["aqua"], ["stone"]])
        self.assertEqual(self.call("resolve_evidence", items=items, snapshot_id=checked["snapshot_id"]), checked)
        strict = self.call("search", query="stone")
        self.assertEqual(self.call("resolve_evidence", items=items, snapshot_id=strict["snapshot_id"]), checked)
        self.assertEqual(self.call("resolve_evidence", items=items, snapshot_id=batch["snapshot"])["error"],
                         "snapshot_changed")
        self.wb.ingest_text("lab", "one", 2, "replacement")
        self.assertEqual(self.call("resolve_evidence", items=items, snapshot_id=checked["snapshot_id"])["error"],
                         "snapshot_changed")
        self.assertEqual(self.call("resolve_evidence", items=items)["results"], [{"status": "stale"}] * 2)

    def test_catalog_and_recovery(self):
        tools = self.start()
        self.assertIn("AND", self.descriptions["search"])
        self.assertIn("fixture", self.descriptions["search"])
        self.assertIn("ordinal", self.descriptions["search_passages"])
        self.assertIn("20", self.descriptions["read"])
        self.assertNotIn("sync_vectors", tools)
        self.assertNotIn("search_blocks", tools)
        self.assertEqual(tools["search_documents"]["mode"]["enum"], ["bm25"])
        self.assertEqual(self.call("search_blocks", queries=["water"])["error"], "encoder_unavailable")
        batch = self.call("search_passages", queries=["secret", "aqua"])
        self.assertFalse(batch["results"][0]["bm25"])
        self.assertEqual(batch["visible_documents"], 1)
        tools = self.start(self.encoder)
        self.assertNotIn("sync_vectors", tools)
        self.assertEqual(self.call("sync_vectors", index="documents", budget=0)["error"], "denied")
        self.assertEqual(self.call("search_documents", queries=["water"], mode="dense")["error"], "vectors_incomplete")
        self.assertEqual(self.call("vector_status", index="documents", path="x")["error"], "invalid_arguments")
        self.assertFalse(self.encoder.inputs)

    def test_scoped_sync_reuse_and_revocation(self):
        tools = self.start(self.encoder, 2)
        self.assertEqual(tools["sync_vectors"]["budget"]["maximum"], 2)
        self.assertEqual(self.call("vector_status", index="passages")["missing"], 2)
        for budget in (1, 3):
            self.assertEqual(self.call("sync_vectors", index="passages", budget=budget)["error"], "vector_budget")
        self.assertFalse(self.encoder.inputs)
        for index in ("documents", "passages"):
            self.assertEqual(self.call("sync_vectors", index=index, budget=2)["storage"], "library")
            self.assertEqual(self.call("sync_vectors", index=index, budget=0)["indexed"], 0)
        self.assertNotIn("secret", str(self.encoder.inputs))
        for tool, mode in (("search_documents", "rrf"), ("search_documents", "dense"),
                           ("search_passages", "passage"), ("search_passages", "linear"), ("search_blocks", "blocks")):
            batch = self.call(tool, queries=["water"]*2, **({} if mode == "blocks" else dict(mode=mode)))
            self.assertEqual(batch["query_vectors"], 1)
            self.assertEqual(batch["results"][0][mode][0]["doc_id"], "one")
        self.encoder.model = "synthetic/2"
        self.assertEqual(self.call("vector_status", index="documents")["missing"], 1)
        self.encoder.callback = lambda: self.wb.revoke(self.grant["id"])
        self.assertEqual(self.call("sync_vectors", index="documents", budget=1)["error"], "unauthorized")
        self.assertEqual(self.call("vector_status", index="documents")["error"], "unauthorized")

    @unittest.skipUnless(os.name == "posix", "descriptor-relative file access")
    def test_live_files_no_disk_cache(self):
        path = self.root / "source.md"
        path.write_text("aqua\n\nstone")
        inplace.bind(self.wb.home, "files", "one", 1, self.root, path.name)
        self.grant = self.wb.grant("private", "files", documents=["one"], in_place=True)
        self.assertNotIn("search_blocks", self.start(self.encoder))
        self.assertIn("gaps", self.descriptions["search"])
        self.assertNotIn("fixture", self.descriptions["search"])
        live, = self.call("search_passages", queries=["stone"])["results"][0]["bm25"]
        self.assertEqual(live["ordinal"], 1)
        page = self.call("read", ref=live["ref"], offset=live["ordinal"], limit=1)
        self.assertEqual(page["passages"][0]["ref"], live["ref"])
        self.assertEqual(self.call("search_blocks", queries=["water"])["error"], "denied")
        self.start(self.encoder, 2)
        db = self.wb.home / "sources.sqlite"
        before = db.read_bytes()
        for index in ("documents", "passages"):
            self.assertEqual(self.call("sync_vectors", index=index, budget=2)["storage"], "session")
        ref = self.call("search_blocks", queries=["water"])["results"][0]["blocks"][0]["ref"]
        reader = self.wb.reader(self.grant["token"])
        self.assertEqual(reader.resolve(ref)["status"], "ok")
        self.assertEqual(before, db.read_bytes())
        self.assertEqual(self.call("vector_status", index="passages")["missing"], 0)
        path.write_text("aqua\n\npebble")
        offline = self.call("search_documents", queries=["water"], mode="dense")
        self.assertEqual(offline["gaps"][0]["reason"], "changed")
        self.assertFalse(offline["results"][0]["dense"])
        inplace.bind(self.wb.home, "files", "one", 2, self.root, path.name)
        self.assertEqual(self.call("vector_status", index="passages")["missing"], 1)
        self.assertEqual(self.call("sync_vectors", index="passages", budget=1)["reused"], 1)
        self.start(self.encoder, 2)
        self.assertEqual(self.call("vector_status", index="passages")["missing"], 2)
        self.encoder.callback = lambda: path.write_text("another")
        self.assertEqual(self.call("sync_vectors", index="documents", budget=1)["error"], "conflict")
        self.encoder.callback = None
        path.unlink()
        self.assertEqual(self.call("vector_status", index="passages")["gaps"][0]["reason"], "missing")
        inplace.withdraw(self.wb.home, "files", "one", 3)
        self.assertEqual(self.call("search_passages", queries=["water"])["gaps"][0]["reason"], "withdrawn")
