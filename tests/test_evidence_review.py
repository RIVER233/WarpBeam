from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import candidates

from warpbeam import (WarpBeam, UnauthorizedError, ValidationError, StaleEvidenceError,
                      WarpBeamError, graph)
from warpbeam.graph import Link, Span
from warpbeam.fusion import fuse_blocks
from warpbeam.evidence_review import allocate


class Tiny:
    model = "tiny-bridge-test"
    dimension = 2

    def encode(self, texts, *, role):
        if role == "pairs":
            return [1.0 if "delay" in text else .2 for _,text in texts]
        return [[1,int("delay" in text)] for text in texts]


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.wb = WarpBeam(self.path)
        self.provider = Tiny()
        for doc in ["a","b","hidden"]:
            self.wb.ingest_text("lib", doc, 1, f"ABC measures delay in {doc}.\n\ncontrol")
        self.wb.sync_passage_vectors("lib", self.provider)
        self.g = self.wb.grant("r","lib",documents=["a","b"])
        self.r = self.wb.reader(self.g["token"])
        self.refs = [h["ref"] for h in self.r.search("delay")["results"]]

    def search(self, **opts):
        return self.r.search_passages(["ABC delay"],self.provider,localize=True,bridges=True,**opts)["results"][0]["linear"]

    def test_provenance_graph_scope_and_revision(self):
        hits = self.search()
        self.assertEqual([h["shared_names"] for h in hits], [["abc"],["abc"]])
        with self.assertRaises(UnauthorizedError):
            self.search(reviewed=True)
        self.wb.enable_graph(self.g["id"])
        visible = self.refs[0]
        key = graph.propose(self.path, Link("ABC","delay","mentions",visible,visible,(Span("delay"),),"owner"))
        self.assertFalse(any(h["reviewed_links"] for h in self.search(reviewed=True)))
        graph.review(self.path,key,"reviewer","accepted")
        self.assertEqual([e["id"] for h in self.search(reviewed=True) for e in h["reviewed_links"]],[key])
        self.assertNotIn("reviewed_links",self.search()[0])
        self.wb.withdraw("lib",self.r.resolve(visible)["ref"].split(":")[2],2)
        self.assertFalse(any(h["reviewed_links"] for h in self.search(reviewed=True)))

    def test_diversity_and_source_visibility(self):
        scores=[(0,1.),(1,.99),(2,.96),(3,.1)]
        self.assertEqual(fuse_blocks([],scores,["a","a","b","c"],[{1},{1},{2},{3}],limit=2),[0,2])
        result=self.r.search_blocks(["delay"],self.provider)["results"][0]["blocks"]
        self.assertEqual(len(result),4)
        for hit in result:
            self.assertNotEqual(hit["doc_id"],"hidden")
            self.assertEqual(self.r.resolve(hit["ref"])["text"],hit["text"])

    def test_duplicate_text_tie_breaks_by_source_order(self):
        from warpbeam.selection import shortlist
        tokens = [["alpha"],["other"],["other"]]
        for delta in (-1e-15, 1e-15):
            options,_ = shortlist("alpha", [[0,1,2]], tokens, [20]*3, [1.,.5,.5+delta], [0], set())
            self.assertEqual(options, [[0,1,2]])

    def test_allocate_and_budget(self):
        chosen=allocate([[0,1],[2,3]],{0:20.,1:16.,2:0.,3:0.},[8,7,9,5])
        self.assertEqual(chosen,[0,1])
        result=self.search(reranker=self.provider,flexible=True)
        self.assertEqual(len(result),2)
        self.assertLessEqual(sum(len(h["text"]) for h in result),sum(h["original_chars"] for h in result))
        # Reranker-free flexible allocation is supported on the default no-reranker path.
        no_rr=self.search(flexible=True)
        self.assertEqual(len(no_rr),2)
        self.assertLessEqual(sum(len(h["text"]) for h in no_rr),sum(h["original_chars"] for h in no_rr))
        with self.assertRaisesRegex(WarpBeamError,"invalid_reranker"):
            self.search(reranker=object())

    def test_verifier_gates(self):
        def check(rows):
            return self.r.assess("claim",self.refs,lambda pairs:rows)
        self.assertEqual(check([[.9,0,.1],[0,0,1]])["signal"],"counterevidence")
        self.assertEqual(check([[.9,0,.1],[0,1,0]])["reason"],"conflicting")
        self.assertIsNone(check([[0,0,1],[0,.79,.21]])["ref"])
        with self.assertRaisesRegex(WarpBeamError,"invalid_verifier"):
            check([[0,0,float("nan")],[1,0,0]])
        extra = self.wb.reader(self.wb.grant("test","lib",documents=["hidden"])["token"])
        foreign = extra.search("delay")["results"][0]["ref"]
        with self.assertRaises(UnauthorizedError):
            self.r.assess("claim",[self.refs[0],foreign],lambda _:self.fail("provider called"))
        def withdraw(pairs):
            self.wb.withdraw("lib","a",2)
            return [[0,1,0],[0,0,1]]
        with self.assertRaises(StaleEvidenceError):
            self.r.assess("claim",self.refs,withdraw)

    def test_recheck_after_pair_scores(self):
        class Revoke:
            def encode(inner, pairs, *, role):
                self.wb.revoke(self.g["id"])
                return [0. for _ in pairs]
        with self.assertRaises(UnauthorizedError):
            self.search(reranker=Revoke())

    def test_fuse_blocks_subclause_coverage_and_calibrated_context_assess(self):
        # Sub-clause & uncovered query-term coverage lifts complementary block to rank 2.
        lex = [(0, 10.0), (1, 9.8), (2, 9.2), (3, 0.0)]
        dense = [(0, 0.9), (1, 0.88), (2, 0.85), (3, 0.0)]
        docs = ["d1", "d2", "d3", "d4"]
        sh = [{("a", "b", "c")}, {("a", "b", "c")}, {("x", "y", "z")}, {("p", "q", "r")}]
        btoks = [{"alpha", "beta"}, {"alpha", "beta"}, {"gamma", "delta"}, set()]
        rseqs = [["alpha", "beta"], ["alpha", "beta"], ["gamma", "delta"], []]
        order = fuse_blocks(
            lex, dense, docs, sh, limit=2,
            query_terms=["alpha", "beta", "gamma", "delta"],
            block_tokens=btoks, raw_tokens=btoks, raw_seqs=rseqs,
            clauses=[{"alpha", "beta"}, {"gamma", "delta"}],
        )
        self.assertEqual(set(order), {0, 2})

        # Calibrated asymmetric verdict + sibling context window in assess.
        self.wb.ingest_text("bio", "p1", 1, "Background intro.\n\nDrug X reduces tumor size.\n\nConfirmed in mice.")
        g_bio = self.wb.grant("bio-r", "bio")
        r_bio = self.wb.reader(g_bio["token"])
        ref = r_bio.search("reduces tumor")["results"][0]["ref"]
        seen_inputs = []

        def mock_nli(pairs):
            seen_inputs.extend(p[0] for p in pairs)
            # 3 variants (bare, prev+bare, bare+next): moderate entailment (~0.45), low contradiction
            return [[0.05, 0.45, 0.50] for _ in pairs]

        res = r_bio.assess("Drug X reduces tumor size", [ref], mock_nli, context_window=True, calibrated=True)
        self.assertEqual(len(seen_inputs), 3)
        self.assertIn("Background intro.", seen_inputs[1])
        self.assertIn("Confirmed in mice.", seen_inputs[2])
        self.assertEqual(res["signal"], "support")
        self.assertEqual(res["ref"], ref)
        # Weak contradiction (0.85 < 0.92 calibrated threshold) abstains fail-closed.
        weak_con = r_bio.assess("Drug X increases tumor", [ref], lambda ps: [[0.85, 0.05, 0.10] for _ in ps], calibrated=True)
        self.assertEqual(weak_con["signal"], "insufficient_evidence")
        self.assertEqual(weak_con["reason"], "weak")

    def test_two_hop_provenance_expansion_and_end_to_end_lifecycle(self):
        # 2-hop provenance chain: rfc8617 (ARC) -> rfc7489 (DMARC) -> rfc7208 (SPF)
        self.wb.ingest_text("mail", "rfc8617", 1, "Authenticated Received Chain [RFC8617] extends [RFC7489] for forwarding.")
        self.wb.ingest_text("mail", "rfc7489", 1, "Domain-based Message Authentication [RFC7489] depends on [RFC7208] checks.")
        self.wb.ingest_text("mail", "rfc7208", 1, "Sender Policy Framework [RFC7208] obsoletes earlier sender checks and rejects forged mail.")
        self.wb.ingest_text("mail", "rfc2324", 1, "Hyper Text Coffee Pot Control Protocol [RFC2324] brews coffee.")
        self.wb.sync_candidates("mail")

        grant = self.wb.grant("mail-r", "mail")
        reader = self.wb.reader(grant["token"])
        start_ref = reader.search("Authenticated Received Chain")["results"][0]["ref"]

        # 0-hop vs 1-hop vs 2-hop expansion under identical limit=3 budget.
        h0 = reader.investigate(start_ref, limit=3, hops=0)
        self.assertEqual(h0["hops"], 0)
        self.assertEqual(h0["status"], "insufficient_evidence")
        h1 = reader.investigate(start_ref, limit=3, hops=1)
        self.assertIn("rfc7489", [x["doc_id"] for x in h1["results"]])
        self.assertNotIn("rfc7208", [x["doc_id"] for x in h1["results"]])
        with patch.object(candidates, "_load_visible_signals", wraps=candidates._load_visible_signals) as load:
            h2 = reader.investigate(start_ref, limit=3, hops=2)
            self.assertEqual(load.call_count, 1)
        by_doc = {x["doc_id"]: x for x in h2["results"]}
        self.assertIn("rfc7208", by_doc)
        self.assertEqual(by_doc["rfc7208"]["hops"], 2)
        self.assertEqual([s["to_doc"] for s in by_doc["rfc7208"]["path"]], ["rfc7489", "rfc7208"])
        # Distractor rfc2324 has 0 provenance hops.
        coffee_ref = reader.search("Coffee Pot")["results"][0]["ref"]
        self.assertEqual(reader.investigate(coffee_ref, limit=3, hops=2)["status"], "insufficient_evidence")

        # Scope isolation: hiding bridge rfc7489 blocks 2-hop leak of rfc7208!
        lim_reader = self.wb.reader(self.wb.grant("mail-lim", "mail", documents=["rfc8617", "rfc7208", "rfc2324"])["token"])
        lim_h2 = lim_reader.investigate(start_ref, limit=3, hops=2)
        self.assertNotIn("rfc7489", [x["doc_id"] for x in lim_h2["results"]])
        self.assertNotIn("rfc7208", [x["doc_id"] for x in lim_h2["results"] if x["hops"] > 0])

        self.assertEqual(reader.investigate(start_ref, limit=3, hops=2), h2)
        self.assertEqual(lim_reader.investigate(start_ref, limit=3, hops=2), lim_h2)

        # End-to-end lifecycle: assess counterevidence -> save provenance report -> revise/withdraw/revoke -> re-audit!
        target_ref = by_doc["rfc7208"]["ref"]
        verdict_res = reader.assess(
            "RFC 7208 allows forged mail without checks",
            [target_ref],
            lambda ps: [[0.96, 0.01, 0.03] for _ in ps],
            calibrated=True,
        )
        self.assertEqual(verdict_res["signal"], "counterevidence")
        self.assertEqual(verdict_res["ref"], target_ref)
        checked = reader.audit_report([start_ref, target_ref], [{"id": "c1", "requires": [0, 1]}])
        self.assertEqual(checked["review"], [])

        # Revise target doc -> saved claim becomes stale!
        self.wb.ingest_text("mail", "rfc7208", 2, "Sender Policy Framework [RFC7208] revised policy text.")
        rechecked = reader.audit_report([start_ref, target_ref], [{"id": "c1", "requires": [0, 1]}])
        self.assertEqual(rechecked["review"], [{"id": "c1", "indexes": [1]}])
        with self.assertRaises(StaleEvidenceError):
            reader.assess("claim", [target_ref], lambda ps: [[0.96, 0.01, 0.03] for _ in ps], calibrated=True)

        # Revoke grant -> fail closed!
        self.wb.revoke(grant["id"])
        with self.assertRaises(UnauthorizedError):
            reader.investigate(start_ref, limit=3, hops=2)
