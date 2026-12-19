"""Both discovery workflows share text, scope and freshness checks."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest

from warpbeam import access, benchmark, lab, mcp, suggestions as s
from warpbeam.contracts import Event, SourceError
from warpbeam.service import Service
from warpbeam.store import SourceStore

DOCS = {"A": "📖 K rises under load. K varies.", "B": "K falls under stress.",
        "C": "No effect observed under load."}


class Candidates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        benchmark.build(self.home, {"documents": dict(DOCS, hidden="Secret no effect."), "withdraw": []})
        self.store = SourceStore(self.home)
        self.grant = access.grant(self.home, "model", "lab", documents=list(DOCS), suggest=True)
        self.token = self.grant["token"]
        self.refs = {r["doc_id"]: r["ref"] for q in ("K", "effect") for r in self.store.search(q)["results"]}
        self.args = dict(kind="link", statement="K may depend on loading", reason="Check units",
                         ref=self.refs["A"], quote="K rises", other_ref=self.refs["B"],
                         other_quote="K falls", counter_query="no effect")

    def submit(self):
        return s.propose(self.home, self.token, s.SUBMIT, self.args)

    def vote(self):
        item = self.submit()
        return dict(action="decide", id=item["id"], snapshot=item["snapshot"], reviewer="human",
                    note="Different conditions", seconds=12, decision="useful", finding="K-01")

    def update(self, doc, revision, text=None):
        data = (text or DOCS[doc]).encode()
        digest = access.sha(data)
        (self.home / digest).write_bytes(data)
        self.store.ingest(Event("source/1", "lab", doc, "upsert" if text else "withdraw",
                                revision, "text/plain", digest), self.home)

    def test_pure_no_writes_hidden_equals_deleted(self):
        other = self.home / "only"
        benchmark.build(other, {"documents": DOCS, "withdraw": []})
        token = access.grant(other, "model", "lab")["token"]
        before = (self.home / "sources.sqlite").read_bytes()
        item = s.propose(self.home, self.token, s.CHECK, self.args)
        self.assertEqual(item, s.propose(other, token, s.CHECK, self.args))
        self.assertEqual([h["doc_id"] for h in item["leads"]], ["C"])
        self.assertEqual(item["evidence"][0]["start"], 2)
        self.assertEqual(before, (self.home / "sources.sqlite").read_bytes())
        with self.assertRaisesRegex(SourceError, "denied"):
            s.propose(other, token, s.SUBMIT, self.args)

    def test_schema_and_scope(self):
        for patch, code in [
            ({"kind": "approve"}, "invalid_arguments"), ({"review": True}, "invalid_arguments"),
            ({"statement": []}, "invalid_arguments"), ({"kind": "claim"}, "invalid_arguments"),
            ({"ref": self.refs["hidden"]}, "denied"), ({"other_ref": self.refs["hidden"]}, "denied"),
            ({"ref": self.refs["A"].replace(":lab:", ":abc:")}, "denied"),
            ({"quote": "K"}, "quote_ambiguous"), ({"other_quote": "fake"}, "quote_missing"),
            ({"other_ref": self.refs["A"]}, "same_document"), ({"counter_query": "!!"}, "invalid_query")
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(SourceError, code):
                s.propose(self.home, self.token, s.SUBMIT, dict(self.args, **patch))
        self.assertFalse(s.review(self.home, {"action":"list"})["items"])
        with self.assertRaisesRegex(SourceError, "invalid_grant"):
            access.grant(self.home, "model", "lab", role="manager", suggest=True)

    def test_claim_and_counter(self):
        args = {k:v for k,v in self.args.items() if not k.startswith("other_")}
        for kind, proposal, size in (("claim", args, 1), ("counter", self.args, 2)):
            result = s.propose(self.home, self.token, s.CHECK, dict(proposal, kind=kind))
            self.assertEqual(len(result["evidence"]), size)
            self.assertTrue(result["review_required"])

    def test_decision_is_separate_and_immutable(self):
        vote = self.vote()
        for patch in ({"reviewer":"model"}, {"seconds":True}, {"note":""}, {"decision":"approved"}):
            with self.assertRaisesRegex(SourceError, "invalid_review"):
                s.review(self.home, dict(vote, **patch))
        self.assertEqual(s.review(self.home, vote)["status"], "reviewed")
        self.assertEqual(self.submit()["status"], "submitted")
        with self.assertRaisesRegex(SourceError, "conflict"):
            s.review(self.home, vote)
        item, = s.report(self.home, self.grant["id"])["items"]
        self.assertEqual((item["seconds"], item["finding"]), (12, "K-01"))
        self.assertNotIn("note", item)
        self.assertEqual(access.pending(self.home), [])
        with self.store.connect() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_links'").fetchone())

    def test_revocation(self):
        vote = self.vote()
        access.revoke(self.home, self.grant["id"])
        for action in ("inspect", "decide"):
            with self.assertRaisesRegex(SourceError, "unavailable"):
                s.review(self.home, dict(vote, action=action))
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            self.submit()

    def test_counter_context_drift_then_withdrawal_and_restoration(self):
        vote = self.vote()
        self.update("C", 2, "Some effect.")
        with self.assertRaisesRegex(SourceError, "conflict"):
            s.review(self.home, vote)
        old = s.review(self.home, dict(vote, action="inspect"))
        self.assertFalse(old["leads"])
        for rev, body in ((2, None), (3, DOCS["B"])):
            self.update("B", rev, body)
            with self.assertRaisesRegex(SourceError, "stale"):
                self.submit()
            with self.assertRaisesRegex(SourceError, "stale"):
                s.review(self.home, vote)

    def test_opt_in_mcp(self):
        for opt, suggest in ((False, True), (True, False), (True, True)):
            token = self.token if suggest else access.grant(self.home, "r", "lab")["token"]
            session = mcp.Session(Service(self.home), token, discovery=opt)
            session.phase = "ready"
            def call(method, **params):
                return session.dispatch(dict(jsonrpc="2.0", method=method, params=params, id=1))
            names = [t["name"] for t in call("tools/list")["result"]["tools"]]
            self.assertEqual(s.CHECK in names, opt)
            self.assertEqual(s.SUBMIT in names, opt and suggest)
            self.assertNotIn("decide", names)
            self.assertIn("error", call("tools/call", name="decide", arguments={}))
            result = call("tools/call", name=s.SUBMIT, arguments=self.args)
            if opt:
                self.assertEqual(result["result"]["isError"], not suggest)
            else:
                self.assertIn("error", result)

    def test_owner_endpoint(self):
        vote = self.vote()
        with lab.Server(None, review_home=self.home) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def post(secret, payload):
                    conn = http.client.HTTPConnection(server.host, timeout=3)
                    try:
                        conn.request("POST", "/review", json.dumps(payload),
                            {"Content-Type":"application/json", "Origin":"http://" + server.host,
                             "Authorization":"Bearer " + secret})
                        response = conn.getresponse()
                        return response.status, response.read()
                    finally:
                        conn.close()
                self.assertEqual(post(self.token, vote)[0], 403)
                self.assertEqual(post(server.secret, vote)[0], 200)
                self.assertEqual(post(server.secret, vote)[0], 409)
            finally:
                server.shutdown()
                thread.join()

    def test_metrics(self):
        vote = self.vote()
        base = access.grant(self.home, "retrieval", "lab", documents=list(DOCS), suggest=True)
        control = s.propose(self.home, base["token"], s.SUBMIT, self.args)
        key = self.grant["id"]
        self.assertIsNone(s.report(self.home, key)["summary"]["wrong_link_rate"])
        with self.assertRaisesRegex(SourceError, "pending_reviews"):
            s.report(self.home, key, base["id"])
        s.review(self.home, dict(vote, id=control["id"]))
        s.review(self.home, vote)
        for number, (decision, finding) in enumerate([("wrong", ""), ("uncertain", ""),
                                                      ("useful", "K-02"), ("useful", "K-02")]):
            self.args["reason"] = str(number)
            item = self.vote()
            s.review(self.home, dict(item, decision=decision, finding=finding))
        result = s.report(self.home, key, base["id"])
        self.assertEqual(result["added"], ["K-02"])
        self.assertEqual(result["net_gain"], 1)
        self.assertEqual(result["summary"]["wrong_link_rate"], 0.25)
        self.assertEqual(result["summary"]["seconds_per_finding"], 30)
        self.update("C", 2, "Changed")
        self.args["reason"] = "after"
        s.review(self.home, self.vote())
        with self.assertRaisesRegex(SourceError, "snapshot_mismatch"):
            s.report(self.home, key, base["id"])

    def test_expiry_and_limit(self):
        self.assertTrue(access.listings(self.home)[0]["suggest"])
        for i in range(50):
            self.args["reason"] = str(i)
            vote = self.vote()
        self.args["reason"] = "full"
        with self.assertRaisesRegex(SourceError, "queue_full"):
            self.submit()
        with self.store.connect() as db:
            db.execute("UPDATE grants SET expires=0")
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            self.submit()
        with self.assertRaisesRegex(SourceError, "unavailable"):
            s.review(self.home, vote)
