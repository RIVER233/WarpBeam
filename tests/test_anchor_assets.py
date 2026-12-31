"""Durable evidence is pinned to approved text, including across projection changes."""
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import UnauthorizedError, WarpBeam, WarpBeamError, assets, graph, graph_view
from warpbeam import candidates, ingestion, intake, retrieval
from warpbeam.contracts import Event
from warpbeam.store import SourceStore


class DurableEvidence(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.w = WarpBeam(home.name)
        self.body = "Rule " + "甲" * 920 + "Limit 5 ms" + "乙" * 1300
        self.w.ingest_text("lab", "rule", 1, self.body)
        self.w.ingest_text("lab", "test", 1, "Observed 4 ms")
        self.g = self.w.grant("author", "lab", documents=["rule", "test"], memory="study", memory_write=True)
        self.r = self.w.reader(self.g["token"])
        self.addCleanup(self.r.close)
        self.refs = [self.r.search(q)["results"][0]["ref"] for q in ("Rule", "Observed")]
        self.items = [self.limit(), {"anchor": self.r.locate_evidence(self.refs[1], quote="4 ms")["anchor"]}]
        self.claims = [dict(id="measurement", requires=[1]),
                       dict(id="fit", requires=[0], depends_on=["measurement"]),
                       dict(id="summary", requires=[], depends_on=["fit"])]
        self.draft = dict(id="study", items=self.items, claims=[
            dict(row, text=label, by="lab") for row, label in zip(self.claims, ("4 ms", "Within limit", "Pass"))])
        self.asset = self.r.pack_asset(self.draft)

    def limit(self):
        ref = self.r.search("Rule")["results"][0]["ref"]
        page = self.r.read_continuous(ref, start=0)
        located = self.r.locate_evidence(ref, quote=self.body[650:1200], scope="document",
                                         representation_id=page["representation_id"])
        self.assertIsNone(located["citation"])
        return {"anchor": located["anchor"]}

    def receipts(self):
        audit = self.r.audit_asset(self.asset)
        report = self.r.audit_report(self.items, self.claims)
        self.assertEqual((audit["schema"], report["schema"]), ("asset-audit/3", "report/2"))
        self.assertEqual(audit["basis"], {"measurement": [1], "fit": [0, 1], "summary": [0, 1]})
        self.assertEqual(audit["basis"], report["basis"])
        self.assertEqual(audit["review"], report["review"])
        self.assertEqual(self.r.read_memory("study")["audit"], audit)
        return audit, report["report_sha256"]

    def test_revisions_and_downstream_review(self):
        self.assertEqual(self.asset["schema"], "knowledge/3")
        link = self.r.save_memory(self.asset)["link"]
        project = self.w.pin_edition("study", self.items, self.claims, reviewer="A",
                                     published="2026-01-01")["project"]
        before = self.receipts()
        self.w.ingest_text("lab", "noise", 1, "Rule")
        self.assertEqual(before, self.receipts())
        self.w.ingest_text("lab", "rule", 2, self.body.replace("5 ms", "3 ms"))
        audit, digest = self.receipts()
        self.assertEqual(digest, before[1])
        self.assertEqual(audit["issues"], [dict(index=0, status="stale")])
        self.assertEqual(audit["review"], [dict(id=k, indexes=[0]) for k in ("fit", "summary")])
        changed = self.r.read_memory("study")
        self.assertNotIn("asset", changed)
        self.assertEqual(changed["current_items"], [dict(index=1, item=self.items[1])])
        self.w.select_edition(project, expected=1, reviewer="A", relation="revision",
                              target=self.r.search("Rule")["results"][0]["ref"], scope=[0],
                              published="2026-01-02", effective_from="2026-01-03")
        comparison = self.r.compare_edition(project, as_of="2026-02-01")
        self.assertEqual(comparison["items"][0]["change"], "review_anchor")
        self.assertEqual([x["id"] for x in comparison["review"]], ["fit", "summary"])
        self.w.withdraw("lab", "rule", 3)
        self.assertEqual(self.receipts()[0]["current"], [1])
        self.w.ingest_text("lab", "rule", 4, self.body)
        self.assertEqual(self.receipts()[0]["current"], [1])
        draft = assets.revise(self.asset)
        draft["items"][0] = self.limit()
        approved = self.r.pack_asset(draft)
        self.assertEqual(approved["previous"], link["sha256"])
        latest = self.r.save_memory(approved)["link"]
        self.assertEqual(self.r.read_memory("study")["asset"], approved)
        self.assertNotIn("asset", self.r.read_memory("study", revision=1))
        self.r.withdraw_memory(**latest)
        with self.assertRaises(WarpBeamError):
            self.r.read_memory("study")

    def test_retrieval_rebuild_and_replacement(self):
        class Encoder:
            def __init__(self, dimension, preferred):
                self.dimension = dimension
                self.model = f"test-{dimension}"
                self.preferred = preferred

            def encode(self, texts, *, role):
                return [([1., 0.] if role == "query" or self.preferred in text else [0., 1.])
                        + [0.] * (self.dimension - 2) for text in texts]

        self.r.save_memory(self.asset)
        old = self.r.pack_asset(dict(self.draft, items=[dict(ref=v) for v in self.refs]))
        frozen = assets.dumps(old)
        before = self.receipts()
        for n, term, expected in ((2, "Rule", 0), (5, "Observed", 1), (2, "Rule", 0)):
            encoder = Encoder(n, term)
            self.w.sync_passage_vectors("lab", encoder)
            hits = self.r.search_passages(["Rule"], encoder, mode="all")["results"][0]
            self.assertEqual(hits["bm25"][0]["ref"], self.refs[0])
            self.assertEqual(hits["passage"][0]["ref"], self.refs[expected])
            self.assertEqual(self.receipts(), before)
            self.assertEqual(self.r.audit_asset(old)["status"], "current")
        key = ("lab", "rule")
        with SourceStore(self.w.home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            event = Event.parse(json.loads(db.execute(
                "SELECT event FROM heads WHERE source_id=? AND doc_id=?", key).fetchone()[0]))
            retrieval.rebuild_windows(db, event)
        self.assertEqual(self.r.audit_asset(old)["status"], "current")
        self.assertEqual(self.receipts(), before)

        # Destructive stress fixture only. Keep the text/1 blocks and recipe identical.
        def short(piece):
            for start in range(0, len(piece.text), 224):
                yield piece.cut(start, start + 256)

        with SourceStore(self.w.home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            with patch.object(ingestion, "_parts", short):
                parts = ingestion.extract("text/plain", self.body.encode())
            retrieval.clear_index(db, key)
            retrieval.write_index(db, event, parts)
            candidates.sync_locked(db, "lab", refresh=("rule",))
        self.assertNotEqual(self.refs[0], self.r.search("Rule")["results"][0]["ref"])
        self.assertEqual(self.limit(), self.items[0])
        self.assertEqual(before, self.receipts())
        self.assertEqual(assets.dumps(old), frozen)
        self.assertEqual(self.r.audit_asset(old)["current"], [1])

    def test_no_passages_and_no_stale_cache_after_body_damage_or_revocation(self):
        with self.r:
            self.r.save_memory(self.asset)
            with SourceStore(self.w.home).connect() as db:
                db.execute("BEGIN IMMEDIATE")
                retrieval._clear_windows(db, ("lab", "rule"))
            self.assertEqual(self.receipts()[0]["current"], [0, 1])
            self.assertEqual(self.r.audit_asset(self.asset)["current"], [0, 1])
            with SourceStore(self.w.home).connect() as db:
                db.execute("UPDATE text_blocks SET body='damaged' WHERE doc_id='rule'")
            self.assertEqual(self.r.read_memory("study")["audit"]["issues"],
                             [dict(index=0, status="index_mismatch")])
            self.w.revoke(self.g["id"])
            with self.assertRaises(UnauthorizedError):
                self.r.audit_asset(self.asset)
            with self.assertRaises(UnauthorizedError):
                self.r.audit_report(self.items, self.claims)

    def test_derived_mixed_legacy_and_scope(self):
        old = self.r.pack_asset(dict(self.draft, items=[dict(ref=v) for v in self.refs]))
        draft = assets.revise(old)
        draft["items"][0] = self.items[0]
        draft["items"][1]["derived"] = dict(inputs=[0], activity="calculation")
        mixed = self.r.pack_asset(draft)
        self.assertEqual(mixed["previous"], old["sha256"])
        self.w.withdraw("lab", "rule", 2)
        result = self.r.audit_asset(mixed)
        self.assertEqual(result["current"], [])
        self.assertEqual(result["upstream_review"], [dict(index=1, indexes=[0])])
        token = self.w.grant("narrow", "lab", documents=["test"])["token"]
        with self.w.reader(token) as narrow, patch("warpbeam.ranges.current") as read:
            with self.assertRaises(UnauthorizedError):
                narrow.audit_asset(mixed)
            with self.assertRaises(UnauthorizedError):
                narrow.audit_report(self.items, self.claims)
            read.assert_not_called()

    def test_reject_ambiguous_pins_bad_digests_and_cycles(self):
        anchor = self.items[0]["anchor"]
        for change in (dict(quote_sha256="0"*64), dict(end=4000), dict(representation_id="1"*64)):
            self.assertEqual(self.r.audit_evidence([dict(anchor=dict(anchor, **change))])["status"], "needs_review")
        with self.assertRaises(WarpBeamError):
            self.r.audit_evidence([dict(self.items[0], ref=self.refs[0])])
        with self.assertRaisesRegex(WarpBeamError, "dependency_cycle"):
            self.r.audit_report(self.items, [dict(self.claims[0], depends_on=["summary"]), *self.claims[1:]])

    def test_graph_reverse_scope_and_intake(self):
        home, ref = self.w.home, self.refs[1]
        self.w.enable_graph(self.g["id"])
        key = graph.propose(home, graph.Link("A", "B", "mentions", ref, ref,
                            (graph.Span("4 ms"),), "author", finding={"asset": self.asset}))
        graph.review(home, key, "reviewer", "accepted")
        graph_view.register(home, "memo", [key])
        pin = self.items[0]["anchor"]
        self.assertEqual(len(graph.reverse(home, pin)), 1)
        self.assertEqual(len(graph_view.lookup(home, self.g["token"], ref=pin)["links"]), 1)
        narrow = self.w.grant("narrow", "lab", documents=["test"])
        self.w.enable_graph(narrow["id"])
        self.assertFalse(graph_view.lookup(home, narrow["token"], ref=pin)["links"])
        with SourceStore(home, readonly=True).connect() as db:
            self.assertEqual(intake.baseline(db, "lab", "rule")["impact"], dict(links=1, notes=1))
        self.w.withdraw("lab", "rule", 2)
        self.assertEqual(graph_view.impact(home, pin)["notes"]["memo"]["status"], "needs_review")
