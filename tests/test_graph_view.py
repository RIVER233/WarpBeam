"""Revision, scope and owner dependency checks."""
import hashlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from warpbeam import access, graph, graph_view as view
from warpbeam.benchmark import build
from warpbeam.contracts import Event, SourceError
from warpbeam.graph import Link, Span

from test_graph import accept
from test_graph_fixture import anchors, corpora, load


def reader(home, documents=None):
    grant = access.grant(home, "tester", "lab", documents=documents)
    view.enable(home, grant["id"])
    return grant["token"]


def revise(store, doc, body, revision=2):
    event = Event.parse(store.status("lab", doc))
    with tempfile.TemporaryDirectory() as tmp:
        data = body.encode()
        digest = hashlib.sha256(data).hexdigest()
        (Path(tmp) / digest).write_bytes(data)
        store.ingest(replace(event, operation="upsert", revision=revision, sha256=digest), Path(tmp))


class Lifecycle(unittest.TestCase):
    def setup_graph(self, docs):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        store = build(home, {"documents": docs, "withdraw": []})
        refs = anchors(store, docs)
        links = {d: Link("measurement", "index", "mentions", ref, ref,
                         (Span(""), Span("指标 K")), "editor", study="trial1")
                 for d, ref in refs.items()}
        ids = {d: accept(home, item) for d, item in links.items()}
        return store, refs, links, ids

    def test_f04_f05_counts(self):
        store, refs, links, ids = self.setup_graph(corpora()["synthetic"])
        token = reader(store.home, ["A", "B"])
        for item in links.values():
            graph.propose(store.home, item)
        graph.propose(store.home, replace(links["A"], quotes=()))
        result = view.lookup(store.home, token)
        self.assertEqual(result["relations"], 1)
        self.assertEqual((len(result["links"]), result["documents"], result["studies"]), (2, 2, 1))
        self.assertEqual(view.lookup(store.home, token, ref=refs["A"])["links"][0]["id"], ids["A"])
        accept(store.home, replace(links["B"], study=None))
        self.assertIsNone(view.lookup(store.home, token)["studies"])

    def test_f06_endpoints(self):
        for doc in ("A", "B"):
            for withdraw_first in (True, False):
                with self.subTest(doc=doc, withdraw=withdraw_first):
                    docs = corpora()["synthetic"]
                    store, refs, links, ids = self.setup_graph(docs)
                    home = store.home
                    token = reader(home)
                    key = accept(home, replace(links["A"], target=refs["B"]))
                    view.register(home, "report", [key, ids["C"]])
                    original = Event.parse(store.status("lab", doc))
                    self.assertEqual(view.impact(home, refs["B"])["notes"]["report"]["status"], "current")
                    if withdraw_first:
                        store.apply(replace(original, revision=2, operation="withdraw"), home)
                    else:
                        revise(store, doc, load("synthetic")["revisions"][doc])
                    for restored in (False, True):
                        if restored:
                            revise(store, doc, docs[doc], 3)
                            with self.assertRaisesRegex(SourceError, "stale"):
                                store.ingest(original, home)
                        audit = view.impact(home, refs[doc])
                        note = audit["notes"]["report"]
                        self.assertEqual(note["status"], "needs_review")
                        self.assertEqual(note["dependencies"], {key: "stale", ids["C"]: "current"})
                        self.assertNotIn("evidence", graph.inspect(home, key))
                        self.assertNotIn(key, [e["id"] for e in view.lookup(home, token)["links"]])
                        with self.assertRaisesRegex(SourceError, "unresolved"):
                            graph.propose(home, replace(links["A"], target=refs["B"]))

    def test_review_version_and_integrity(self):
        store, refs, _, ids = self.setup_graph(corpora()["synthetic"])
        home = store.home
        token = reader(home)
        view.register(home, "memo", [ids["B"]])
        graph.review(home, ids["B"], "editor", "rejected", expected=1)
        self.assertEqual(view.lookup(home, token, ref=refs["B"])["links"], [])
        graph.review(home, ids["B"], "editor", "accepted", expected=2)
        self.assertEqual(view.impact(home, refs["B"])["notes"]["memo"]["status"], "needs_review")
        with self.assertRaisesRegex(SourceError, "conflict"):
            view.register(home, "memo", [ids["B"]])
        with store.connect() as db:
            db.execute("UPDATE passages SET body='replacement' WHERE doc_id='B'")
        self.assertEqual(view.lookup(home, token, ref=refs["B"])["links"], [])

    def test_payload_digest_and_domain(self):
        store, refs, links, _ = self.setup_graph(corpora()["synthetic"])
        home = store.home
        key = accept(home, replace(links["A"], target=refs["B"]))
        grant = access.grant(home, "r", "other")
        view.enable(home, grant["id"])
        self.assertEqual(view.lookup(home, grant["token"])["links"], [])
        with store.connect() as db:
            db.execute("UPDATE heads SET payload=? WHERE doc_id='B'", (b"tampered",))
        self.assertEqual(graph.inspect(home, key)["status"], "stale")
        self.assertNotIn(key, [e["id"] for e in view.lookup(home, reader(home))["links"]])

    def test_f07_scope(self):
        docs = corpora()["synthetic"]
        store, refs, links, _ = self.setup_graph(docs)
        home = store.home
        accept(home, replace(links["A"], target=refs["B"]))
        accept(home, replace(links["B"], target=refs["A"]))
        grant = access.grant(home, "r", "lab", documents=["A", "C", "D"])
        with self.assertRaisesRegex(SourceError, "denied"):
            view.lookup(home, grant["token"])
        view.enable(home, grant["id"])
        other, *_ = self.setup_graph({d: v for d, v in docs.items() if d != "B"})
        self.assertEqual(view.lookup(home, grant["token"]), view.lookup(other.home, reader(other.home)))
        self.assertEqual(view.lookup(home, grant["token"], ref=refs["B"])["links"], [])
        access.revoke(home, grant["id"])
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            view.lookup(home, grant["token"])
