"""Regression cases for the local S1 workbench and the scoped paper tools."""
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import UnauthorizedError, WarpBeam, graph_view, mcp, paper_tools, services_config
from warpbeam.contracts import SourceError
from warpbeam.library import Library
from warpbeam.service import Service


class Stability(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home = root / "home"
        self.folder = root / "docs"
        self.folder.mkdir()
        self.lib = Library(self.home, "lab", self.folder, root)
        self.wb = WarpBeam(self.home)
        for doc, text in (("one", "RFC 4271 defines route stability."),
                          ("two", "RFC 4271 requires reliable routing.")):
            self.wb.ingest_text("lab", doc, 1, text)
        self.a, self.b = [self.lib.document(doc)["passages"][0]["ref"] for doc in ("one", "two")]
        self.args = dict(headline="Compare", why="Check assumptions", relation="边界对比",
                         condition="route stability", source_ref=self.a, target_ref=self.b,
                         verbatim_quote="route stability")
        self.owner = self.grant(True, True)

    def grant(self, suggest, graph, **kw):
        g = self.wb.grant("test", "lab", suggest=suggest, **kw)
        if graph:
            self.wb.enable_graph(g["id"])
        return g

    def rpc(self, grant, method, **params):
        s = mcp.Session(Service(self.home), grant["token"], graph=True)
        s.phase = "ready"
        return s.dispatch(dict(id=1, jsonrpc="2.0", method=method, params=params))

    def submit(self, **kw):
        return paper_tools.propose_finding(self.home, self.owner["token"], dict(self.args, **kw))

    def test_graph_and_suggest_both_required(self):
        for suggest, graph in ((False, False), (False, True), (True, False), (True, True)):
            g = self.grant(suggest, graph)
            if not (suggest and graph):
                with self.assertRaises(UnauthorizedError):
                    self.wb.reader(g["token"]).propose_finding(**self.args)
            names = {t["name"] for t in self.rpc(g, "tools/list")["result"]["tools"]}
            self.assertEqual("propose_finding" in names, suggest and graph)
            result = self.rpc(g, "tools/call", name="propose_finding", arguments=self.args)["result"]
            self.assertEqual(result["isError"], not (suggest and graph))
        self.assertEqual(len(self.lib.state()["proposals"]), 1)
        self.assertFalse(self.lib.state()["links"])

    def test_revoke_expiry_and_hidden_target(self):
        g = self.grant(True, True, documents=["one"])
        with self.assertRaises(SourceError):
            paper_tools.propose_finding(self.home, g["token"], self.args)
        with patch("warpbeam.access.time.time", return_value=self.owner["expires"]):
            with self.assertRaisesRegex(SourceError, "unauthorized"):
                self.submit()
        self.wb.revoke(self.owner["id"])
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            self.submit()
        self.assertFalse(self.lib.state()["proposals"])

    def test_approved_pair_tracks_both_ends_and_relation(self):
        p = self.submit()
        self.lib.accept_proposal(p)
        link, = self.lib.state()["links"]
        self.assertEqual((link["source"], link["target"]), (self.a, self.b))
        self.assertEqual((link["relation"], link["condition"]), ("边界对比", "route stability"))
        self.assertEqual(link["target_evidence"]["text"], "RFC 4271 requires reliable routing.")
        with self.assertRaises(SourceError):
            self.lib.accept_proposal(p)
        graph_view.register(self.home, "pair", [link["id"]])
        self.lib.delete_doc("two")
        self.assertEqual(self.lib.state()["links"][0]["status"], "stale")
        self.assertFalse(self.lib.state()["notes"][0]["current"])
        self.assertEqual(graph_view.impact(self.home, self.b)["notes"]["pair"]["status"], "needs_review")

    def test_stale_pending_is_not_accepted(self):
        p = self.submit()
        self.wb.ingest_text("lab", "two", 2, "New edition")
        self.assertFalse(self.lib.state()["proposals"][0]["current"])
        with self.assertRaisesRegex(SourceError, "stale"):
            self.lib.accept_proposal(p)
        self.assertFalse(self.lib.state()["links"])
        self.assertEqual(len(self.lib.state()["proposals"]), 1)

    def test_target_quote_and_scoped_reverse_lookup(self):
        with self.assertRaisesRegex(SourceError, "invalid_arguments"):
            self.submit(target_ref=self.a)
        with self.assertRaisesRegex(SourceError, "missing_quote"):
            self.submit(target_quote="not in the target")
        p = self.submit(target_quote="reliable routing")
        self.lib.accept_proposal(p)
        grant = self.grant(False, True, documents=["one"])
        self.assertFalse(graph_view.lookup(self.home, grant["token"], ref=self.a)["links"])
        edge, = graph_view.lookup(self.home, self.owner["token"], ref=self.b)["links"]
        self.assertEqual(edge["target_evidence"]["text"], "reliable routing")

    def test_changed_source_invalidates_approval(self):
        accepted = self.submit()
        pending = self.submit(left_concept="Other")
        self.lib.accept_proposal(accepted)
        self.wb.ingest_text("lab", "one", 2, "Different source")
        self.assertEqual(self.lib.state()["links"][0]["status"], "stale")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.lib.accept_proposal(pending)

    def test_quick_accept_preserves_candidate_pair(self):
        c = self.lib.dispatch(dict(action="candidates"))["candidates"][0]
        for key in ("source_quote", "target_quote"):
            with self.assertRaisesRegex(SourceError, "missing_quote"):
                self.lib.quick_accept(dict(candidate=dict(c, **{key:"invented"})))
        self.lib.quick_accept(dict(candidate=c))
        link, = self.lib.state()["links"]
        self.assertEqual((link["source"], link["target"]), (c["source_ref"], c["target_ref"]))
        self.lib.delete_doc(c["target_doc"])
        self.assertEqual(self.lib.state()["links"][0]["status"], "stale")
        with self.assertRaisesRegex(SourceError, "stale"):
            self.lib.quick_accept(dict(candidate=c))

    def test_single_source_is_explicit_and_no_quote_substitution(self):
        p = self.submit(target_ref=None)
        self.lib.accept_proposal(p)
        self.assertEqual(self.lib.state()["links"][0]["relation"], "单段标注")
        bad = self.submit()
        with self.lib.store.connect() as db:
            raw, = db.execute("SELECT payload FROM inbox_proposals WHERE id=?", (bad["id"],)).fetchone()
            db.execute("UPDATE inbox_proposals SET payload=? WHERE id=?",
                       (json.dumps(dict(json.loads(raw),source_quote="invented")),bad["id"]))
        with self.assertRaisesRegex(SourceError, "missing_quote"):
            self.lib.accept_proposal(bad)

    def test_parser_identity_and_offline_check(self):
        def save(**patch):
            return services_config.save_parser_config(self.home, patch)["parser"]
        save(provider="mineru",api_key="dummy")
        self.assertTrue(save(base_url="https://mineru.net/",api_key="")["has_api_key"])
        with patch("urllib.request.urlopen",side_effect=AssertionError("network")):
            result = services_config.test_service(self.home, "parser")
            self.assertFalse(result["ok"])
            self.assertEqual(result["status"], "configured_only")
        self.assertFalse(save(base_url="https://example.invalid")["has_api_key"])
        save(api_key="dummy")
        changed = save(provider="mistral_ocr", api_key="")
        self.assertFalse(changed["has_api_key"])
        self.assertNotIn("example.invalid", changed["base_url"])
        self.assertTrue(save(api_key="fresh")["has_api_key"])
        self.assertFalse(save(clear_api_key=True)["has_api_key"])

    def test_provider_key_does_not_follow_endpoint_changes(self):
        provider = dict(id="model", base_url="https://one.invalid", api_key="dummy")
        services_config.upsert_provider(self.home, provider)
        other = dict(id="model", base_url="https://two.invalid", api_key="")
        with patch.object(services_config, "_http_json", side_effect=AssertionError("network")):
            with self.assertRaisesRegex(SourceError, "api_key_required"):
                services_config.fetch_provider_models(self.home, other)
        result = services_config.upsert_provider(self.home, other)
        self.assertFalse(result["providers"][0]["has_api_key"])

    def test_counts_without_range(self):
        with self.lib.store.connect() as db:
            db.execute("DELETE FROM passage_ranges WHERE doc_id='one'")
        self.assertEqual([x["passages_count"] for x in self.lib.state()["docs"]], [1,1])
        reader = self.wb.reader(self.owner["token"])
        self.assertEqual([x["passages_count"] for x in reader.list_documents()["documents"]], [1,1])


@unittest.skipUnless(importlib.util.find_spec("pypdf"), "requires the optional PDF profile")
class ParseOrdering(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home = root / "home"
        self.folder = root / "docs"
        self.folder.mkdir()
        self.lib = Library(self.home, "lab", self.folder, root)
        from integration.test_pdf import fixture
        self.fixture = fixture
        self.doc = self.publish(b"baseline")
        services_config.save_parser_config(self.home, dict(provider="mineru",api_key="dummy"))

        with patch.object(services_config, "parse_pdf_external", return_value=[(1,"7319")]):
            self.probe = self.lib.dispatch(dict(action="probe_parser",confirm_sample=True,destination="https://mineru.net"))

    def reparse(self):
        doc = self.lib.document(self.doc)
        args = dict(doc=self.doc,rev=doc["rev"],sha256=doc["sha256"])
        draft = self.lib.dispatch(dict(action="preview_parse", **args, mode="external",confirm_file=True,**self.probe))
        return self.lib.dispatch(dict(action="apply_parse", **args, ticket=draft["ticket"]))

    def publish(self, text):
        (self.folder / "doc.pdf").write_bytes(self.fixture(text))
        ticket, = self.lib.dispatch(dict(action="scan"))
        item, = self.lib.dispatch(dict(action="publish",tickets=[ticket["ticket"]]))
        return item["doc_id"]

    def race(self, concurrent):
        def late(*args):
            concurrent()
            return [(2,"Obsolete")]
        with patch.object(services_config, "parse_pdf_external", side_effect=late):
            with self.assertRaisesRegex(SourceError, "conflict"):
                self.reparse()
        self.assertFalse(self.lib.store.search("Obsolete")["results"])

    def test_failure_does_not_replace_index(self):
        with patch.object(services_config, "parse_pdf_external", side_effect=SourceError("parser_timeout")):
            with self.assertRaisesRegex(SourceError, "parser_timeout"):
                self.reparse()
        self.assertEqual(len(self.lib.store.search("baseline")["results"]), 1)

    def test_revision_changed(self):
        self.race(lambda: self.publish(b"replacement"))
        self.assertEqual(self.lib.document(self.doc)["rev"], 2)
        self.assertEqual(len(self.lib.store.search("replacement")["results"]), 1)

    def test_withdrawn(self):
        self.race(lambda: self.lib.delete_doc(self.doc))
        self.assertFalse(self.lib.state()["docs"])

    def test_same_revision_out_of_order(self):
        def newer():
            # An accidental double click must not submit a second paid job. Exercise
            # the original late-result race after the owner explicitly supersedes it.
            doc = self.lib.document(self.doc)
            args = dict(doc=self.doc,rev=doc["rev"],sha256=doc["sha256"])
            state = self.lib.dispatch(dict(action="parse_cache_status", **args))
            self.assertEqual(state["state"], "unresolved")
            with patch.object(services_config, "parse_pdf_external") as duplicate:
                with self.assertRaisesRegex(SourceError, "parse_in_progress_or_uncertain"):
                    self.reparse()
                duplicate.assert_not_called()
            self.lib.dispatch(dict(action="forget_parse_cache", ticket=state["ticket"],
                                   confirm_forget=True, **args))
            with patch.object(services_config,"parse_pdf_external",return_value=[(2,"Latest")]):
                self.reparse()
        self.race(newer)
        self.assertEqual(len(self.lib.store.search("Latest")["results"]), 1)
