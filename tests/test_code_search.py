import hashlib
from pathlib import Path
import tempfile
import unittest

from warpbeam import WarpBeam, WarpBeamError


class CodeSearch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wb = WarpBeam(Path(tmp.name) / "lib")
        self.wb.ingest_text("lab", "alpha.py", 1, "return MAX_COUNT")
        self.wb.ingest_text("lab", "beta.py", 1, "MAX_COUNT = 7\nflags += ['--sample']")
        self.wb.ingest_text("lab", "gamma.py", 1, "MAX_COUNT_LONG = 77\nPrivateOnly")

    def test_literal_and_ranking(self):
        hits = self.wb.search("max_count", mode="auto")["results"]
        self.assertEqual([r["doc_id"] for r in hits], ["beta.py", "alpha.py", "gamma.py"])
        self.assertEqual(self.wb.resolve(hits[0]["ref"])["text"], hits[0]["snippet"])
        self.assertEqual(self.wb.search("--SAMPLE", mode="literal")["results"][0]["doc_id"], "beta.py")
        self.assertEqual(self.wb.search("['", mode="literal")["results"][0]["doc_id"], "beta.py")
        self.assertFalse(self.wb.search("MAX_COUNT define")["results"])
        auto = self.wb.search("MAX_COUNT define", mode="auto")
        self.assertEqual(auto["warnings"], ["partial_symbol_match"])
        self.assertEqual(auto["results"][0]["doc_id"], "beta.py")

    def test_filename_and_inbox_relative_path(self):
        key = "file-" + hashlib.sha256(b"docs/abc.md").hexdigest()[:24]
        self.wb.ingest_text("lab", key, 1, "MAX_COUNT = 22")
        self.assertEqual(self.wb.search("path:docs/abc.md MAX_COUNT", mode="auto")["results"][0]["doc_id"], key)
        self.assertEqual(self.wb.search("alpha MAX_COUNT", mode="auto")["results"][0]["doc_id"], "alpha.py")
        self.assertEqual(len(self.wb.search("path:alpha.py MAX_COUNT", mode="auto")["results"]), 1)
        with self.assertRaises(WarpBeamError):
            self.wb.search("path:../abc.md", mode="auto")

    def test_scoped_diagnostics_and_withdrawal(self):
        grant = self.wb.grant("agent", "lab", documents=["alpha.py", "beta.py"])
        with self.wb.reader(grant["token"]) as reader:
            for mode in ("literal", "auto"):
                self.assertFalse(reader.search("PrivateOnly", mode=mode)["results"])
            self.assertEqual(reader.search("PrivateOnly", mode="auto")["diagnostic"]["unmatched"], ["PrivateOnly"])
            self.assertEqual(reader.search("return flags", mode="auto")["diagnostic"]["reason"], "terms_not_together")
            for name in ("gamma.py", "missing.py"):
                self.assertEqual(reader.search("path:" + name, mode="auto")["diagnostic"]["reason"], "path_not_found")
            self.wb.withdraw("lab", "beta.py", 2)
            self.assertFalse(reader.search("--sample", mode="literal")["results"])
    def test_mcp_profile_extension_does_not_change_agent_v1(self):
        from warpbeam import mcp
        from warpbeam.service import Service

        token = self.wb.grant("reader", "lab")["token"]
        with Service(self.wb.home) as svc:
            for enabled in (True, False):
                session = mcp.Session(svc, token, reader_profile=enabled)
                session.phase = "ready"
                catalog = session.dispatch(dict(jsonrpc="2.0", id=1, method="tools/list", params={}))
                tool = next(t for t in catalog["result"]["tools"] if t["name"] == "search")
                modes = tool["inputSchema"]["properties"]["mode"]["enum"]
                self.assertEqual("auto" in modes, enabled)
                self.assertEqual("literal" in modes, enabled)
                args = dict(name="search", arguments=dict(mode="auto", query="MAX_COUNT"))
                res = session.dispatch(dict(jsonrpc="2.0", id=2, method="tools/call", params=args))
                self.assertEqual(res["result"]["isError"], not enabled)

    def test_qualified_name_and_partial_recovery(self):
        self.wb.ingest_text("lab", "compute.py", 1, "def normalize(value):\n    return round(value)")
        hits = self.wb.search("compute.normalize", mode="auto")
        self.assertEqual(hits["results"][0]["doc_id"], "compute.py")
        self.assertEqual(hits["warnings"], [])
        weak = self.wb.search("compute normalize missing", mode="auto")
        self.assertEqual(weak["warnings"], ["partial_term_match"])
        self.assertEqual(weak["results"][0]["unmatched"], ["missing"])
        for query in ["path:alpha.py compute normalize missing", "compute normalize NO_SUCH_CONSTANT"]:
            self.assertEqual(self.wb.search(query, mode="auto")["results"], [])
        self.assertEqual(self.wb.search("compute normalize", mode="literal")["results"], [])
        self.wb.ingest_text("lab", "complete.py", 1, "compute normalize missing")
        strict = self.wb.search("compute normalize missing", mode="auto")
        self.assertEqual([r["doc_id"] for r in strict["results"]], ["complete.py"])
        self.assertFalse(strict["warnings"])

    def test_index_path_and_fallback(self):
        from unittest.mock import patch
        from warpbeam import code_search
        with patch.object(code_search, "_rows", wraps=code_search._rows) as rows:
            self.assertTrue(self.wb.search("MAX_COUNT", domain="lab", mode="auto")["results"])
            self.assertEqual(rows.call_count, 1)
            self.assertIsNotNone(rows.call_args.args[3])
        self.assertTrue(self.wb.search("OUN", mode="auto")["results"])
        self.wb.ingest_text("lab", "client.js", 1, "const unknown = 1")
        out = self.wb.search("client.js", mode="auto")
        self.assertEqual(out["results"][0]["doc_id"], "client.js")

    def test_index_scope_matches_physical_removal(self):
        small = WarpBeam(self.wb.home.parent / "small")
        small.ingest_text("lab", "alpha.py", 1, "return MAX_COUNT")
        small.ingest_text("lab", "beta.py", 1, "MAX_COUNT = 7\nflags += ['--sample']")
        grant = self.wb.grant("r", "lab", documents=["alpha.py", "beta.py"])
        with self.wb.reader(grant["token"]) as reader:
            for query in ("MAX_COUNT", "PrivateOnly", "gamma.py", "flags sample unknown", "path:gamma.py"):
                self.assertEqual(reader.search(query, mode="auto"),
                                 small.search(query, domain="lab", mode="auto"))

    def test_common_terms_cannot_displace_identifier_definition(self):
        noise = "\n\n".join(f"FREQUENT {i} unrelated text ITEM" for i in range(90))
        self.wb.ingest_text("lab", "noise.py", 1, noise)
        self.wb.ingest_text("lab", "definition.py", 1, "FREQUENT_ITEM = 42\n" + "other " * 120)
        result = self.wb.search("FREQUENT_ITEM notes", mode="auto", limit=1)
        self.assertEqual(result["results"][0]["doc_id"], "definition.py")
        self.assertEqual(result["results"][0]["unmatched"], ["notes"])
