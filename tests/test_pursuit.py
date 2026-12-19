"""Reader-only discovery, including evidence gaps and mid-session changes."""
from pathlib import Path
import tempfile
import unittest

from warpbeam import access, benchmark, mcp, pursuit
from warpbeam.contracts import SourceError
from warpbeam.service import Service

DOCS = dict(seed="Turbine vibration", A="Turbine vibration analysis",
            B="Turbine inspection", C="Vibration monitoring", D="Rotor resonance",
            E="Bearing failure", hidden="Turbine vibration secret")
PLAN = dict(rewrite="rotor resonance", counter="bearing failure")


class ReaderFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.store = benchmark.build(self.home, dict(documents=DOCS, withdraw=[]))
        self.scope = [k for k in DOCS if k != "hidden"]
        self.g = access.grant(self.home, "reader", "lab", documents=self.scope)
        self.session = mcp.Session(Service(self.home), self.g["token"], discovery=True)
        self.session.phase = "ready"
        self.ref = next(h["ref"] for h in self.store.search("turbine")["results"] if h["doc_id"] == "seed")

    def call(self, name, **kwargs):
        response = self.session.dispatch(dict(id=1, jsonrpc="2.0", method="tools/call",
                                              params=dict(name=name, arguments=kwargs)))
        result = response["result"]
        body = result["structuredContent"]
        if result["isError"]:
            raise SourceError(body["error"])
        return body

class Pursuit(ReaderFixture):
    def test_model_can_recover_missing_target_and_search_competitor(self):
        def model(stage, data):
            self.assertNotIn("secret", str(data))
            self.assertNotIn("wb1:", str(data))
            if stage == "plan":
                self.assertEqual(len(data["passages"]), 3)
                return PLAN
            self.assertEqual(data["passages"][3:], [DOCS["D"], DOCS["E"]])
            return dict(sufficient=True, pick=4, statement="Inspect rotor", reason="Check resonance")
        path = self.home / "sources.sqlite"
        before = path.read_bytes()
        out = pursuit.investigate(self.call, self.ref, model)
        self.assertEqual(out["candidate"]["evidence"][1]["doc_id"], "D")
        self.assertTrue(out["candidate"]["review_required"])
        self.assertEqual(before, path.read_bytes())

    def test_local_scorer_scope(self):
        seen = []
        def local(query, texts):
            seen.extend(texts)
            return [float(t == DOCS["B"]) for t in texts]
        self.session.scorer = local
        args = dict(query="turbine", exclude=[self.ref], limit=1)
        out = self.call(pursuit.TOOL, **args)
        self.assertEqual(out["results"][0]["doc_id"], "B")
        self.assertNotIn(DOCS["hidden"], seen)
        self.assertNotIn(DOCS["seed"], seen)
        with self.assertRaisesRegex(SourceError, "invalid_arguments"):
            self.call(pursuit.TOOL, scorer=True, **args)
        seen.clear()
        access.revoke(self.home, self.g["id"])
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            self.call(pursuit.TOOL, **args)
        self.assertFalse(seen)

    def test_fail_closed(self):
        for reply in ({}, dict(pick=1, sufficient=False), dict(pick=True, sufficient=True),
                      dict(pick=6, sufficient=True)):
            out = pursuit.investigate(self.call, self.ref, lambda s, d: PLAN if s == "plan" else reply)
            self.assertEqual(out["status"], "abstained")
            self.assertNotIn("candidate", out)
        self.assertEqual(pursuit.investigate(self.call, self.ref, lambda *_: {})["reason"], "invalid_plan")
        self.assertFalse(self.call(pursuit.TOOL, query="zzzz")["results"])

    def test_recheck_grant(self):
        def revoke(*_):
            access.revoke(self.home, self.g["id"])
            return PLAN
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            pursuit.investigate(self.call, self.ref, revoke)

    def test_hidden_matches_deleted(self):
        other = self.home / "other"
        benchmark.build(other, dict(documents={k:DOCS[k] for k in self.scope}, withdraw=[]))
        g = access.grant(other, "reader", "lab")
        args = dict(query="vibration", exclude=[self.ref])
        self.assertEqual(self.call(pursuit.TOOL, **args), pursuit.search(other, g["token"], args))
        with self.assertRaisesRegex(SourceError, "snapshot_mismatch"):
            self.call(pursuit.TOOL, **args, snapshot_id="old")
        with self.assertRaisesRegex(SourceError, "denied"):
            self.call(pursuit.TOOL, query="secret", exclude=[self.store.search("secret")["results"][0]["ref"]])

    def test_format_marker_only(self):
        def plan(extra):
            return pursuit.investigate(self.call, self.ref, lambda stage, data:
                                       dict(PLAN, **extra) if stage == "plan" else {"sufficient": False})
        self.assertEqual(plan({"type": "json_object"})["reason"], "insufficient_evidence")
        for extra in ({"type": "command"}, {"type": "json_object", "submit": True}):
            self.assertEqual(plan(extra)["reason"], "invalid_plan")

    def test_short_identifier(self):
        hits = [{"snippet": "System calibration method " + w} for w in ("AB8", "AB9", "AB7")]
        self.assertEqual(pursuit.rank(hits, "AB7 calibration method")[0], hits[2])

    def test_bounds(self):
        for args in (dict(limit=True), dict(limit=11), dict(exclude=[self.ref]*11),
                     dict(exclude=[1]), dict(query="x"*1025), dict(domain="other")):
            with self.assertRaisesRegex(SourceError, "invalid_arguments"):
                self.call(pursuit.TOOL, **dict({"query":"turbine"}, **args))


    def test_passage_scope_and_refinement(self):
        home = self.home / "case"
        texts = dict(seed="cohort report", paper="cohort report baseline\n\ncohort subgroup\n\n"
                     "cohort report method\n\ncohort outcome reversed", hidden="cohort secret")
        store = benchmark.build(home, dict(documents=texts, withdraw=[]))
        tok = access.grant(home, "model", "lab", documents=["seed","paper"])["token"]
        self.session = mcp.Session(Service(home), tok, discovery=True)
        self.session.phase = "ready"
        ref = next(h["ref"] for h in store.search("cohort")["results"] if h["doc_id"] == "seed")
        secret = store.search("secret")["results"][0]["ref"]
        for args in (dict(within=secret), dict(skip=[secret])):
            with self.assertRaisesRegex(SourceError, "denied"):
                self.call(pursuit.TOOL, query="cohort", **args)
        self.assertEqual(len(self.call(pursuit.TOOL, query="cohort", exclude=[ref])["results"]), 1)

        def decide(stage, data):
            self.assertNotIn("secret", str(data))
            if stage == "plan":
                return dict(rewrite="cohort reversed", counter="competing data", focus=1)
            self.assertEqual(len(set(data["passages"])), 4)
            return dict(sufficient=True, pick=4, stance="contradict", statement="Recheck", reason="Conflict")

        out = pursuit.investigate(self.call, ref, decide, evidence=True)
        self.assertEqual(out["candidate"]["proposal"]["kind"], "counter")
        for focus in (4, True, -1):
            out = pursuit.investigate(self.call, ref, lambda *_: dict(PLAN, focus=focus), evidence=True)
            self.assertEqual(out["reason"], "invalid_focus")
        out = pursuit.investigate(self.call, ref, lambda s, d: PLAN if s == "plan" else
                                  dict(pick=1, sufficient=True), evidence=True)
        self.assertEqual(out["reason"], "unknown_stance")


    def test_prior_is_local_and_can_surface_nulls(self):
        texts = ["OBJECTIVE To assess the effect", "Trial design", "RESULTS No effect observed",
                 "A subgroup estimate was 12%"] + ["Other"] * 8 + ["RESULTS lower by 30%"]
        hits = [dict(snippet=s) for s in texts]
        ranked = pursuit.prioritize(hits)
        self.assertEqual(ranked[0], hits[2])
        self.assertEqual(ranked[-1], hits[-1])
        self.assertEqual(hits[0]["snippet"], texts[0])
        with self.assertRaisesRegex(SourceError, "invalid_arguments"):
            self.call(pursuit.TOOL, query="cohort", prefer_results=1)


class Rerank(unittest.TestCase):
    def test_neighbor_and_tail(self):
        pool = [dict(doc_id="a", ref=str(i), snippet=str(i)) for i in range(40)]
        ranked = pool[::2] + pool[13::2]
        seen = []
        def score(query, texts):
            seen.extend(texts)
            return [int(t == "1") for t in texts]
        result = pursuit.rerank(pool, ranked, "query", score)
        self.assertLessEqual(len(seen), 36)
        self.assertEqual(result[0], pool[1])
        self.assertEqual(result[1:], [h for h in result if h != pool[1]])
        self.assertEqual([h for h in result if h in ranked], ranked)

    def test_bad_scores(self):
        hits = [dict(doc_id="a", ref="a", snippet="a")]
        for bad in ([], [False], [float("nan")], [float("inf")], [1, 2], None):
            with self.assertRaisesRegex(SourceError, "scoring_failed"):
                pursuit.rerank(hits, hits, "a", lambda *_: bad)


class Assessment(ReaderFixture):

    def run_case(self, change=None, both=False):
        def model(stage, data):
            if stage == "plan":
                return PLAN
            pick = 4
            if stage == "verify":
                self.assertEqual(set(data), {"source", "passages"})
                pick = len(data["passages"]) - 3
            reply = dict(pick=pick, sufficient=True, scope_match=True, direct=True,
                         cue=data["passages"][pick-1], stance="support", statement="A", reason="B")
            if change and (both or stage == "verify"):
                change(reply)
            return reply
        return pursuit.investigate(self.call, self.ref, model, evidence=True, verify=True)

    def test_reverse_agreement(self):
        out = self.run_case()
        self.assertEqual((out["pick"], out["priority"]), (4, "review"))
        self.assertEqual(out["cues"], [DOCS["D"]]*2)
        self.assertTrue(out["candidate"]["review_required"])

    def test_challenge(self):
        for patch in (dict(scope_match=False), dict(direct=1), dict(stance="contradict"),
                      dict(pick=True), dict(cue="unseen passage"), dict(sufficient=False)):
            out = self.run_case(lambda d: d.update(patch))
            self.assertEqual(out["reason"], "disagreement")
            self.assertNotIn("candidate", out)
        self.assertEqual(self.run_case(lambda d: d.update(sufficient=False), True)["priority"], "routine")

    def test_reconsider(self):
        out = self.run_case(lambda d: d.update(sufficient=False))
        def check(pick):
            return pursuit.reconsider(self.call, self.ref, out, pick=pick,
                                      stance="contradict", statement="A", reason="B")
        self.assertEqual(check(5)["proposal"]["kind"], "counter")
        with self.assertRaisesRegex(SourceError, "invalid_choice"):
            check(6)
        access.revoke(self.home, self.g["id"])
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            check(1)

    def test_revocation_after_decide(self):
        with self.assertRaisesRegex(SourceError, "unauthorized"):
            self.run_case(lambda d: access.revoke(self.home, self.g["id"]), True)
