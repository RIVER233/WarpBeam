from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from warpbeam import access, clauses, edition_demo as demo, editions, mcp, report
from warpbeam.contracts import SourceError
from warpbeam.lab_demo import _publish
from warpbeam.report_demo import withdraw
from warpbeam.service import Service
from warpbeam.store import SourceStore


class Editions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.key, self.grant, self.pin = demo.setup(self.home)
        self.token = self.grant["token"]
        self.args = dict(project=self.key, as_of="2026-02-01")

    def see(self, **kwargs):
        return editions.compare(self.home, self.token, dict(self.args, **kwargs))

    def write(self, action, data):
        return editions.run(self.home, action, data, self.token)

    def parallel(self):
        _publish(self.home, "parallel", "\n\n".join(demo.NEW))
        self.token = access.grant(self.home, "parallel", "lab",
                                  documents=["manual", "parallel", "appendix"])["token"]
        return dict(project=self.key, expected=1, reviewer="owner", relation="partial", scope=[0],
                    published="2026-01-01", effective_from="2026-02-01", effective_until="2027-01-01",
                    target=demo.references(self.home, "parallel")[1])

    def test_update_and_no_rebinding(self):
        self.assertEqual(self.see()["status"], "current")
        demo.select(self.home, self.key)
        self.assertEqual(len(report.check(self.home,self.token,self.pin["report"])["review"]), 8)
        result = self.see()
        self.assertEqual([r["change"] for r in result["items"]],
                         ["changed","identical","moved","renumbered","context","unmatched","ambiguous","none"])
        self.assertEqual([r["id"] for r in result["review"] if r["priority"]=="first"],
                         ["interval","notice","stamp","receipt","schedule"])
        self.assertEqual(result["items"][1]["citation"], "stale")
        self.assertNotIn("source",result["items"][1])
        self.assertIn("source",result["items"][7])
        self.assertFalse(result["items"][0]["numbers_changed"])
        self.assertNotIn("candidate",result["items"][6])
        self.assertNotIn("quarterly",json.dumps(result))
        self.assertNotIn("monthly",json.dumps(result))
        self.assertEqual(demo.run()["citations_rebound"],0)

    def test_inclusive_start_exclusive_end_and_scope(self):
        old_project = self.write("pin",dict(self.pin,name="legacy"))["project"]
        self.write("select", self.parallel())
        for day, status in (("2025-06-01","unpublished"),("2026-01-31","upcoming")):
            view = self.see(as_of=day)
            self.assertEqual(view["applicability"],status)
            self.assertFalse(view["review"])
        view = self.see()
        self.assertEqual(view["applicability"],"active")
        self.assertEqual([r["id"] for r in view["review"]],["interval","schedule"])
        self.assertEqual(view["items"][0]["citation"],"ok")
        self.assertEqual(self.see(project=old_project)["status"],"current")
        end = self.see(as_of="2027-01-01")
        self.assertEqual(end["applicability"],"expired")
        self.assertTrue(end["review"])
        self.assertNotIn("candidate",end["items"][0])

    def test_withdrawal_restore_and_missing_plan(self):
        withdraw(self.home,"manual")
        self.assertEqual(self.see()["items"][0]["change"],"withdrawn")
        _publish(self.home,"manual","\n\n".join(demo.OLD))
        self.assertEqual(self.see()["items"][0]["change"],"unavailable")
        with self.assertRaisesRegex(SourceError,"stale"):
            self.write("pin",self.pin)

    def test_wrong_target_and_invalid_requests(self):
        plan = self.parallel()
        for fields in (dict(relation="revision"),dict(relation="supersedes"),dict(scope=[7]),
                       dict(scope=[True]),dict(scope=[]),dict(scope=[0,0]),dict(effective_until="2026-02-01"),
                       dict(published="2026-02-29"),dict(extra=1),dict(expected=0)):
            with self.assertRaises(SourceError):
                self.write("select",dict(plan,**fields))
        self.write("select",dict(plan,effective_from=None,effective_until=None))
        self.assertEqual(self.see()["applicability"],"unknown")
        self.assertNotIn("candidate",self.see()["items"][0])
        with self.assertRaisesRegex(SourceError,"conflict"):
            self.write("select",plan)

    def test_span_check_and_tampered_projection(self):
        item = self.pin["report"]["items"][0]
        item.update(start=0,end=2,sha256="0"*64)
        with self.assertRaisesRegex(SourceError,"stale"):
            self.write("pin",self.pin)
        item["sha256"] = hashlib.sha256("§1".encode()).hexdigest()
        self.write("pin",self.pin)
        demo.select(self.home,self.key)
        with SourceStore(self.home).connect() as db:
            db.execute("UPDATE passages SET body='oops' WHERE doc_id='manual' AND ordinal=3")
        with self.assertRaisesRegex(SourceError,"index_mismatch"):
            self.see()

    def test_reader_scope_no_write_and_revocation(self):
        self.write("select", self.parallel())
        db = self.home / "sources.sqlite"
        before = db.read_bytes()
        same = self.see()
        self.assertEqual(db.read_bytes(),before)
        _publish(self.home,"hidden","New secret.")
        self.assertEqual(self.see(),same)
        for docs in (["manual","appendix"],["manual","parallel"],["parallel","appendix"]):
            scoped = access.grant(self.home,"restricted","lab",documents=docs)["token"]
            with self.assertRaisesRegex(SourceError,"denied"):
                editions.compare(self.home,scoped,self.args)
        access.revoke(self.home,self.grant["id"])
        with self.assertRaisesRegex(SourceError,"unauthorized"):
            editions.compare(self.home,self.grant["token"],self.args)

    def test_concurrent_reviews_and_stale_target(self):
        self.write("select",self.parallel())
        def ticket():
            return dict(self.args,ticket=self.see()["ticket"],claim="interval",decision="revise",reviewer="fixture")
        vote = ticket()
        def submit(_):
            try:
                return self.write("review",vote)["action"]
            except SourceError as exc:
                return str(exc)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(submit,range(2)),["conflict","review"])
        vote = ticket()
        _publish(self.home,"parallel","An unrelated revision.")
        self.assertEqual(submit(None),"conflict")
        self.assertEqual(self.see()["applicability"],"target_stale")
        self.assertNotIn("basis",self.see())
        log = self.write("history",dict(project=self.key))["events"]
        self.assertEqual([r["action"] for r in log],["pin","select","review"])
        self.assertEqual(log[-1]["data"]["decision"],"revise")
        self.assertNotIn("profiles",log[0]["data"])

    def test_cli_and_mcp(self):
        demo.select(self.home,self.key)
        proc = subprocess.run([sys.executable,"-B","-m","warpbeam.cli","--home",self.home,"edition","compare"],
                              input=json.dumps(self.args).encode(),env=dict(os.environ,WARPBEAM_TOKEN=self.token),
                              capture_output=True,timeout=10)
        self.assertEqual(proc.returncode,5,proc.stderr)
        self.assertEqual(json.loads(proc.stdout),self.see())
        for flag in (False,True):
            session = mcp.Session(Service(self.home),self.token,discovery=flag)
            session.phase = "ready"
            for name in (editions.TOOL,"review_edition"):
                reply = session.dispatch(dict(jsonrpc="2.0",id=1,method="tools/call",
                                         params=dict(name=name,arguments=self.args)))
                if flag and name==editions.TOOL:
                    self.assertEqual(reply["result"]["structuredContent"],self.see())
                else:
                    self.assertIn("error",reply)


class Alignment(unittest.TestCase):
    def test_modal_words_and_sign(self):
        for before, after in (("The operator may enter the value -2", "The operator must not enter the value 2"),
                              ("日志必须保留 30 天", "日志可以保留 20 天")):
            change = clauses.align(clauses.profile(before,0,None),[("new",clauses.profile(after,0,None))])
            self.assertTrue(change["modal_words_changed"])
            self.assertTrue(change["numbers_changed"])

    def test_numbers_and_repeated_opening(self):
        def profile(text):
            return clauses.profile(text,0,None)
        old = profile("3.14 units per testing cycle")
        match = clauses.align(old,[("one",profile("2.18 units per testing cycle"))])
        self.assertTrue(match["numbers_changed"])
        lead = "The first sentence here contains at least ten separate words for comparison. "
        old = profile(lead+"Old")
        new = [("first",profile(lead+"Entirely rewritten."))]
        self.assertEqual(clauses.align(old,new)["match"],"opening")
        self.assertEqual(clauses.align(old,new+new),dict(change="ambiguous"))
