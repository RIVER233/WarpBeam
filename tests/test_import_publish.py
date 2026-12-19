"""Owner publication and crash recovery."""
from dataclasses import replace
import sqlite3
from unittest.mock import patch

from test_import import ImportCase
from warpbeam import access, graph, graph_view, intake_queue as queue, publication as pub
from warpbeam.contracts import Event, SourceError
from warpbeam.store import SourceStore


class Publication(ImportCase):
    def setUp(self):
        super().setUp()
        self.call("manage", "--domain", "lab")
        self.store = SourceStore(self.home)

    def approved(self, doc="A", path=None):
        item, = self.call("stage", "--domain", "lab", "--kind", "note", "--key", doc,
                          path or self.path)["items"]
        self.call("approve", item["id"], "--plan", item["plan"])
        return item["id"]

    def test_duplicate_replay_and_impact(self):
        key = self.approved()
        result, = self.call("publish", key)["items"]
        self.assertEqual(self.call("receipt", key), result)
        self.assertEqual(pub.publish(self.home, key), result)
        duplicate = pub.publish(self.home, self.approved())
        self.assertEqual((duplicate["operation"], duplicate["revision"]), ("duplicate", 1))
        ref = self.store.search("Blue")["results"][0]["ref"]
        link = graph.propose(self.home, graph.Link("a", "b", "mentions", ref, ref,
                                                  (graph.Span("Blue"),), "reviewer"))
        graph.review(self.home, link, "owner", "accepted")
        graph_view.register(self.home, "memo", [link])
        self.path.write_text("New report")
        updated = pub.publish(self.home, self.approved())
        self.assertEqual(updated["impact"], {"links": 1, "notes": 1})
        self.assertEqual(self.store.resolve(ref)["status"], "stale")
        self.assertEqual(graph_view.impact(self.home, ref)["notes"]["memo"]["status"], "needs_review")
        withdrawal = self.call("withdraw", "--domain", "lab", "--key", "A")
        self.call("approve", withdrawal["id"], "--plan", withdrawal["plan"])
        self.assertEqual(pub.publish(self.home, withdrawal["id"])["revision"], 3)
        self.assertEqual(self.store.search("New")["results"], [])
        self.path.write_text("Blue report\nFindings")
        self.assertEqual(pub.publish(self.home, self.approved())["revision"], 4)
        self.assertEqual(self.store.resolve(ref)["status"], "stale")

    def test_revocation_and_attachment_swap(self):
        key = self.approved()
        self.path.write_text("replaced")
        with self.assertRaisesRegex(SourceError, "attachment_changed"):
            pub.publish(self.home, key)
        item = self.approved()
        self.call("pause", "--domain", "lab")
        with self.assertRaisesRegex(SourceError, "conflict"):
            pub.publish(self.home, item)
        self.call("manage", "--domain", "lab")
        with self.assertRaisesRegex(SourceError, "conflict"):
            pub.publish(self.home, item)
        key = self.approved()
        self.call("defer", key, "--plan", queue.inspect(self.home, key)["plan"])
        with self.assertRaisesRegex(SourceError, "not_approved"):
            pub.publish(self.home, key)
        self.assertFalse(self.store.search("replaced")["results"])

    def test_stale_plan_and_partial_batch(self):
        first, late, other = self.approved(), self.approved(), self.approved("B")
        result = pub.batch(self.home, [first, late, other])
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["items"][1]["error"], "conflict")
        self.assertEqual(result, pub.batch(self.home, [first, late, other]))
        self.assertEqual(len(self.store.search("Findings")["results"]), 2)

    def test_rollback_then_lost_ack(self):
        key = self.approved()
        with patch("warpbeam.store.write_index", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                pub.publish(self.home, key)
        with self.assertRaisesRegex(SourceError, "missing"):
            self.store.status("lab", "A")
        with self.assertRaisesRegex(SourceError, "missing"):
            pub.receipt(self.home, key)
        with patch("warpbeam.intake_queue._event", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                pub.publish(self.home, key)
        with self.assertRaisesRegex(SourceError, "already_published"):
            queue.decide(self.home, key, "defer", pub.receipt(self.home, key)["plan"])
        self.path.unlink()
        self.assertEqual(pub.publish(self.home, key), pub.receipt(self.home, key))
        self.assertEqual(self.store.status("lab", "A")["revision"], 1)

    def test_legacy_writers_and_agent_denied(self):
        pub.publish(self.home, self.approved())
        prior = Event.parse(self.store.status("lab", "A"))
        for method in (self.store.apply, self.store.ingest):
            with self.assertRaisesRegex(SourceError, "denied"):
                method(replace(prior, revision=2, operation="withdraw"), self.root)
        with self.store.connect() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE heads SET revision=3")
        grant = access.grant(self.home, "m", "lab", role="manager", direct=["update"])
        with access.owner(self.home) as db:
            with self.assertRaisesRegex(SourceError, "denied"):
                access.submit(db, access.authorize(db, grant["token"]), "update",
                              dict(doc_id="A", expected_revision=1, text="replacement"))
        self.assertEqual(self.store.status("lab", "A")["revision"], 1)
        self.store.apply(replace(prior, source_id="other", operation="withdraw"), self.root)

    def test_distinct_domains_and_identity(self):
        self.call("manage", "--domain", "elsewhere")
        pub.publish(self.home, self.approved())
        item = self.call("preview", "--domain", "elsewhere", "--kind", "note",
                         "--key", "A", self.path)["items"][0]
        self.assertEqual((item["warnings"], item["base"]), ([], 0))
        csv = self.root / "paper.csv"
        csv.write_text("file,record_key,title\ndata.txt,A,Blue report")
        verdict = self.call("preview", "--domain", "lab", "--catalog", csv, self.path)
        self.assertIn("kind_changed", verdict["items"][0]["reasons"])

    def test_projection_change_invalidates_approval(self):
        key = self.approved()
        with patch("warpbeam.intake.POLICY", "changed"):
            with self.assertRaisesRegex(SourceError, "not_ready"):
                pub.publish(self.home, key)
