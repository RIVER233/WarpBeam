"""Document pagination in an authorized library, including changes between pages."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import WarpBeam, StaleEvidenceError, UnauthorizedError, ValidationError, mcp
from warpbeam.service import Service


class Inventory(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.wb = WarpBeam(self.home)
        for key in ("a", "b", "c"):
            self.wb.ingest_text("lab", key, 1, "Test.")
        self.grant = self.wb.grant("reader", "lab", documents=["a", "c"])
        self.reader = self.wb.reader(self.grant["token"])

    def test_scope_and_pin(self):
        first = self.reader.list_documents(limit=1)
        self.assertEqual((first["count"], first["total"], first["next_offset"]), (1, 2, 1))
        self.assertTrue(first["truncated"])
        self.assertEqual(first["documents"][0]["doc_id"], "a")
        self.wb.ingest_text("lab", "b", 2, "Changed outside scope.")
        self.assertEqual(first, self.reader.list_documents(limit=1))
        self.assertEqual(self.reader.list_documents(query="b")["total"], 0)
        args = dict(offset=first["next_offset"], listing_id=first["listing_id"])
        last = self.reader.list_documents(**args)
        self.assertEqual(last["documents"][0]["doc_id"], "c")
        self.assertIsNone(last["next_offset"])
        self.assertFalse(last["truncated"])
        with self.assertRaisesRegex(StaleEvidenceError, "snapshot_changed"):
            self.reader.list_documents(query="a", **args)
        self.wb.ingest_text("lab", "a", 2, "New revision.")
        with self.assertRaisesRegex(StaleEvidenceError, "snapshot_changed"):
            self.reader.list_documents(**args)
        self.wb.revoke(self.grant["id"])
        with self.assertRaises(UnauthorizedError):
            self.reader.list_documents(**args)

    def test_full_inventory_and_filtered_pages(self):
        ids = [f"item{i:02}" for i in range(51)]
        for key in reversed(ids):
            self.wb.ingest_text("lab", key, 1, "Reading.")
        reader = self.wb.reader(self.wb.grant("all", "lab")["token"])
        self.assertEqual(reader.list_documents()["count"], 20)
        for query, expected in (("", ["a", "b", "c", *ids]), ("ITEM", ids)):
            page = reader.list_documents(query=query, limit=50)
            self.assertEqual(page["total"], len(expected))
            self.assertEqual(page["next_offset"], 50)
            last = reader.list_documents(query=query, offset=50, listing_id=page["listing_id"])
            self.assertIsNone(last["next_offset"])
            self.assertEqual([x["doc_id"] for x in page["documents"] + last["documents"]], expected)
        beyond = reader.list_documents(offset=100)
        self.assertEqual(beyond["count"], 0)
        self.assertIsNone(beyond["next_offset"])
        self.wb.withdraw("lab", "item00", 2)
        with self.assertRaises(StaleEvidenceError):
            reader.list_documents(query="item", offset=50, listing_id=page["listing_id"])
        self.assertIsNone(reader.list_documents(query="item", limit=50)["next_offset"])

    def test_session_and_input_validation(self):
        s = mcp.Session(Service(self.home), self.grant["token"], reader_profile=True)
        s.phase = "ready"
        def rpc(method, **params):
            return s.dispatch(dict(id=1, jsonrpc="2.0", method=method, params=params))["result"]
        tools = {t["name"]: t for t in rpc("tools/list")["tools"]}
        self.assertEqual(set(tools["list_documents"]["inputSchema"]["properties"]),
                         {"query", "limit", "offset", "listing_id"})
        def call(**args):
            return rpc("tools/call", name="list_documents", arguments=args)["structuredContent"]
        first = call(limit=1)
        self.assertEqual(call(offset=1, listing_id=first["listing_id"]), self.reader.list_documents(offset=1))
        for bad in (dict(offset=-1), dict(offset=True), dict(limit=False), dict(limit=51), dict(query=2),
                    dict(query="x"*201), dict(listing_id=None), dict(listing_id="bad"), dict(extra=True)):
            self.assertEqual(call(**bad), {"error": "invalid_arguments"})
        with self.assertRaises(ValidationError):
            self.reader.list_documents(offset=1.5)
        self.wb.ingest_text("lab", "c", 2, "Updated.")
        self.assertEqual(call(offset=1, listing_id=first["listing_id"]), {"error": "snapshot_changed"})
