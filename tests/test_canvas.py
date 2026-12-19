"""The host graph is an optional projection, never an extra discovery channel."""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import WarpBeam, UnauthorizedError, ValidationError, mcp
from warpbeam.service import Service

from test_graph import accept
from test_graph_explore import scenario
from test_graph_view import revise


class CanvasTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.wb = WarpBeam(self.home)

    def reader(self, docs=None):
        grant = self.wb.grant("agent", "lab", documents=docs)
        self.wb.enable_graph(grant["id"])
        return self.wb.reader(grant["token"])

    def test_contrast_and_revision(self):
        store, refs, _, _ = scenario(self.home)
        r = self.reader()
        self.assertEqual(r.evidence_paths("spectral")["schema"], "graph/1")
        c = r.evidence_paths("spectral", canvas=True)
        self.assertEqual(c["schema"], "canvas/2")
        self.assertEqual([row["links"] for row in c["routes"]], [["E1", "E2"], ["E1", "E3"]])
        self.assertEqual(c["contrasts"][0]["links"], ["E2", "E3"])
        self.assertEqual(c["contrasts"][0]["comparison"], "different")
        self.assertEqual([n["id"] for n in c["nodes"]], ["N1", "N2", "N3"])
        self.assertEqual([(e["source"], e["target"]) for e in c["links"]],
                         [("N1", "N2"), ("N2", "N3"), ("N2", "N3")])
        self.assertEqual([e["stance"] for e in c["links"]], ["neutral", "observed", "not_observed"])
        self.assertEqual(set(c["evidence"]), {e["id"] for e in c["links"]})
        self.assertNotIn("mermaid", c)
        self.assertNotIn("html", c)
        self.assertNotIn(refs["D"], str(c))
        self.assertNotIn("reviewer", str(c))
        for edge in c["evidence"].values():
            q = edge["excerpt"]
            self.assertEqual(r.resolve(edge["source_ref"])["text"][q["start"]:q["end"]], q["preview"])
        self.assertTrue(r.evidence_paths("spectral", limit=1, canvas=True)["truncated"])
        revise(store, "B", "Revised.")
        after = r.evidence_paths("spectral", canvas=True)
        self.assertNotIn(refs["B"], str(after))
        self.assertEqual(after["contrasts"], [])
        self.assertEqual(len(after["routes"]), 1)

    def test_projection_matches_physical_removal(self):
        _, refs, _, _ = scenario(self.home)
        seen = self.reader(["A", "B"]).evidence_paths("spectral", canvas=True)
        with TemporaryDirectory() as other:
            scenario(Path(other), omit="C")
            wb = WarpBeam(other)
            g = wb.grant("agent", "lab")
            wb.enable_graph(g["id"])
            expected = wb.reader(g["token"]).evidence_paths("spectral", canvas=True)
        self.assertEqual(seen, expected)
        self.assertNotIn(refs["C"], str(seen))
        self.assertNotIn("变幅", str(seen))
        self.assertFalse(self.reader(["B", "C"]).evidence_paths("spectral", canvas=True)["routes"])

    def test_gaps_pending_and_empty(self):
        scenario(self.home, pending="C", missing="B")
        r = self.reader()
        c = r.evidence_paths("spectral", goal="life", canvas=True)
        self.assertEqual([p["gaps"] for p in c["routes"]], [["missing_left_key"], ["pending_review"]])
        self.assertTrue(all(e["status"] == "lead" for e in c["links"]))
        direct = r.evidence_paths("spectral", goal="K", canvas=True)
        self.assertEqual(direct["routes"], [dict(links=["E1"], basis="direct", gaps=[])])
        empty = r.evidence_paths("absent", canvas=True)
        self.assertEqual((empty["nodes"], empty["links"], empty["evidence"]), ([], [], {}))
        with self.assertRaises(ValidationError):
            r.evidence_paths("spectral", canvas=1)

    def test_cross_document_and_markup(self):
        _, refs, links, _ = scenario(self.home)
        target = links["B"].quotes[0]
        bad = '</script><img src=x onerror=alert(1)>|"]\n%%{init:}'
        accept(self.home, replace(links["A"], left="test", right="end",
                                  target=refs["B"], target_quote=target,
                                  condition=bad, right_key=None))
        c = self.reader().evidence_paths("test", canvas=True)
        e = c["evidence"]["E1"]
        self.assertEqual((e["source_ref"], e["target_ref"]), (refs["A"], refs["B"]))
        self.assertEqual(e["target_excerpt"]["preview"], target.text)
        self.assertEqual(c["links"][0]["condition"], bad)
        self.assertEqual(c["links"][0]["id"], "E1")
        self.assertEqual(c["nodes"][1]["label"], "end")
        incoming = self.reader().evidence_paths(ref=refs["B"], canvas=True)
        self.assertIn(e["link_id"], [v["link_id"] for v in incoming["evidence"].values()])
        self.assertFalse(self.reader(["A"]).evidence_paths("test", canvas=True)["links"])

    def test_mcp_grant_and_revoke(self):
        scenario(self.home)
        g = self.wb.grant("agent", "lab")
        s = mcp.Session(Service(self.home), g["token"], graph=True)
        s.phase = "ready"
        req = dict(jsonrpc="2.0", id=1, method="tools/call", params={
            "name": "evidence_paths", "arguments": {"start": "spectral", "canvas": True}})
        self.assertTrue(s.dispatch(req)["result"]["isError"])
        self.wb.enable_graph(g["id"])
        result = s.dispatch(req)["result"]
        data = result["structuredContent"]
        self.assertEqual(json.loads(result["content"][0]["text"]), data)
        self.assertEqual(data, self.wb.reader(g["token"]).evidence_paths("spectral", canvas=True))
        self.assertNotIn(g["token"], str(data))
        self.wb.revoke(g["id"])
        self.assertTrue(s.dispatch(req)["result"]["isError"])
        with self.assertRaises(UnauthorizedError):
            self.wb.reader(g["token"]).evidence_paths("spectral", canvas=True)

    def test_rfc_fixture_uses_titles_and_no_homonym(self):
        from warpbeam.library import Library
        from rfc_fixture import seed
        with TemporaryDirectory() as tmp:
            seed(Library(self.home, "lab", Path(tmp), self.home))
        data = self.reader().evidence_paths("Authorization Grant", canvas=True)
        self.assertEqual(len(data["routes"]), 2)
        self.assertIn("RFC6749-oauth2.txt", data["titles"].values())
        self.assertNotIn("RFC9110", str(data))

    def test_from_passage_then_expand_and_recheck(self):
        _, refs, _, _ = scenario(self.home)
        r = self.reader()
        c = r.evidence_paths(ref=refs["A"], canvas=True)
        self.assertEqual(c["traversal_status"], "incident")
        self.assertEqual(len(c["links"]), 1)
        concept = next(n["concept_id"] for n in c["nodes"] if n["id"] == c["links"][0]["target"])
        expanded = r.evidence_paths(concept, canvas=True)
        senses = [n for n in expanded["nodes"] if n["concept_id"] == concept]
        self.assertEqual(len(senses), 2)
        self.assertEqual(len({n["definition"] for n in senses}), 2)
        self.assertEqual({n["id"] for n in senses}, {e["source"] for e in expanded["links"]})
        self.assertEqual(r.resolve(c["evidence"]["E1"]["source_ref"])["status"], "ok")
        hidden = self.reader(["B"]).evidence_paths(ref=refs["A"], canvas=True)
        self.assertEqual(hidden["links"], [])
        self.assertNotIn(refs["A"], str(hidden))
        for kwargs in ({}, {"canvas": True}, {"ref": refs["A"]},
                       {"canvas": True, "goal": "K", "ref": refs["A"]}):
            with self.assertRaises(ValidationError):
                r.evidence_paths(**kwargs)
