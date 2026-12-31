import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from warpbeam import access, clients, publication
from warpbeam.cli import parser, run
from warpbeam.contracts import SourceError


class AgentSetup(unittest.TestCase):
    def test_owner_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)/"lib"
            def call(*args):
                return run(parser().parse_args(["--home", str(home),"agent",*args]))[0]
            full = call("guide")
            self.assertEqual(full["schema"], "agent-guide/1")
            for topic in ("start", "inventory", "ingest", "findings", "recovery"):
                reply = call("guide", topic)
                self.assertEqual(reply["topic"], topic)
                self.assertLess(len(json.dumps(reply)), len(json.dumps(full)))
                self.assertTrue(reply["steps"])
            self.assertFalse(home.exists())
            publication.manage(home,"papers")
            args = ("connect","trial","--domain","papers","--graph")
            with self.assertRaisesRegex(SourceError,"missing"):
                call(*args,"--doc","missing")
            with patch.object(clients,"probe",return_value={"ok":False}):
                with self.assertRaisesRegex(SourceError,"agent_probe_failed"):
                    call(*args)
            self.assertTrue(access.listings(home)[0]["revoked"])
            self.assertFalse(list((home/"profiles").iterdir()))
            tools = ["describe","search","resolve","read","evidence_paths","list_documents","audit_report"]
            with patch.object(clients,"probe",return_value=dict(ok=True,tools=tools,server_version="v")):
                reply = call(*args)
                key = reply["profile"]
                self.assertNotIn(clients.load(home,key), json.dumps(reply))
                self.assertIn("--graph",reply["stdio"]["args"])
                self.assertEqual(call("check",key),reply)
                info = call("capabilities",key)
                self.assertEqual(info["tools"], tools)
                self.assertEqual(info["scope"], "domain")
                self.assertTrue(info["workflows"]["inventory"]["available"])
                self.assertEqual(info["workflows"]["links"]["missing"], ["preview_relations"])
                self.assertIn("ask_owner", info["workflows"]["imports"])
                self.assertNotIn("stdio", info)
                self.assertNotIn(clients.load(home,key), json.dumps(info))
                for workflow in ("inventory", "links", "imports"):
                    narrow = call("capabilities", key, "--workflow", workflow)
                    row = info["workflows"][workflow]
                    self.assertEqual(narrow["workflows"], {workflow: row})
                    self.assertEqual(set(narrow["tools"]), set(row["tools"]) & set(tools))
                overlay = call("dsh-patch",key)
                self.assertNotIn(clients.load(home,key),json.dumps(overlay))
                self.assertEqual(overlay[0]["insert"][0]["config"]["args"],reply["stdio"]["args"])
                call("disconnect",key)
                self.assertFalse(clients.secret(home,key).exists())
                with self.assertRaises(SourceError):
                    call("check",key)
                with self.assertRaises(SourceError):
                    call("capabilities",key)
                with self.assertRaises(SourceError):
                    call("capabilities", key, "--workflow", "read")

    def test_imports_preview_stage_and_review(self):
        from warpbeam import intake_queue, maintenance, mcp
        from warpbeam.service import Service

        with tempfile.TemporaryDirectory() as tmp:
            home, folder = Path(tmp)/"lib", Path(tmp)/"inbox"
            folder.mkdir()
            publication.manage(home, "papers")
            key = clients.issue(home, "intake", "papers", "reader", [], 3600, None)
            maintenance.intake_policy(home, key).write_text(json.dumps(str(folder.resolve())), encoding="utf8")
            session = mcp.Session(Service(home), clients.load(home, key), manager=key)
            session.phase = "ready"

            def rpc(name=None, **args):
                params = dict(name=name, arguments=args) if name else {}
                result = session.dispatch(dict(jsonrpc="2.0", id=1, params=params,
                                               method="tools/call" if name else "tools/list"))["result"]
                return result["structuredContent"] if name else {
                    t["name"] for t in result["tools"] if t["name"].startswith("library_")}

            self.assertEqual(rpc(), set(maintenance.IMPORT_TOOLS))
            for name in ("a.md", "b.markdown", ".private.txt", "table.csv", "bad.pdf"):
                (folder/name).write_bytes(b"A shared research note.")
            preview = rpc("library_scan")
            self.assertEqual([i["file"] for i in preview["items"]], ["a.md", "b.markdown", "bad.pdf"])
            self.assertTrue(all("plan" not in i for i in preview["items"]))
            # Offset pages only the response. Both identical new files can be ready.
            tail = rpc("library_sync", stage=True, offset=1)
            a, b, bad = rpc("library_sync", stage=True)["items"]
            self.assertEqual(tail["items"], [b, bad])
            self.assertEqual((a["status"], b["status"]), ("ready", "ready"))
            self.assertEqual(a["sha256"], b["sha256"])
            self.assertNotEqual(a["doc"], b["doc"])
            self.assertEqual((bad["status"], bad["reasons"]), ("blocked", ["format_mismatch"]))
            self.assertEqual(bad["warnings"], [])
            self.assertIn("error", rpc("library_publish", id=a["id"], plan=b["plan"], confirm=True))
            receipt = rpc("library_publish", id=a["id"], plan=a["plan"], confirm=True)
            self.assertEqual(receipt["doc_id"], a["doc"])
            current = rpc("library_scan")["items"]
            self.assertEqual([i["doc"] for i in current[:2]], [a["doc"], a["doc"]])
            self.assertEqual([i["state"] for i in current[:2]], ["unchanged", "moved"])
            self.assertIn("error", rpc("library_publish", id=b["id"], plan=b["plan"], confirm=True))
            # A copy cannot take over the path of a still-present original.
            self.assertEqual(rpc("library_sync", stage=True)["items"][:2], current[:2])
            self.assertEqual(rpc("library_scan")["items"], current)
            # Only an explicit owner split may assign the copy its own identity.
            split = intake_queue.revise(home, b["id"], b["plan"], split="second", reason="separate copy")
            intake_queue.decide(home, split["id"], "approve", split["plan"])
            self.assertEqual(publication.publish(home, split["id"])["doc_id"], "second")
            self.assertEqual([r["state"] for r in rpc("library_scan")["items"][:2]],
                             ["unchanged", "unchanged"])

    def test_select_staged_rows_from_preview(self):
        from warpbeam import intake, intake_queue, maintenance, mcp
        from warpbeam.service import Service

        with tempfile.TemporaryDirectory() as tmp:
            home, folder = Path(tmp)/"lib", Path(tmp)/"inbox"
            folder.mkdir()
            publication.manage(home, "papers")
            key = clients.issue(home, "intake", "papers", "reader", [], 3600, None)
            maintenance.intake_policy(home, key).write_text(json.dumps(str(folder.resolve())), encoding="utf8")
            token = clients.load(home, key)

            def sync(**args):
                return maintenance.call(home, token, key, "library_sync", args)

            for i in range(101):
                (folder/("演练"*22 + f"{i:03}.md")).write_text(f"Study number {i}.")
            rows = [r for offset in (0, 50, 100) for r in
                    maintenance.call(home, token, key, "library_scan", dict(offset=offset))["items"]]
            self.assertEqual(len(rows), 101)
            for args in (dict(selection=rows[:1]), dict(stage=True, selection=rows[:1], offset=0),
                         *(dict(stage=True, selection=bad) for bad in (
                             [], None, rows[:51], rows[:1]*2, [None], [{"file":"a"}], [dict(rows[0], bytes=True)]))):
                with self.assertRaisesRegex(SourceError, "invalid_arguments"):
                    sync(**args)
            with self.assertRaisesRegex(SourceError, "conflict"):
                sync(stage=True, selection=[dict(rows[0], file="../outside.md")])
            self.assertFalse((home/"intake.sqlite").exists())
            with patch.object(intake, "candidate", wraps=intake.candidate) as parse:
                for start in (0, 50, 100):
                    batch = rows[start:start+50]
                    result = sync(stage=True, selection=batch)
                    self.assertEqual(result["total"], len(batch))
                    self.assertEqual([r["file"] for r in result["items"]], [r["file"] for r in batch])
                self.assertEqual(parse.call_count, 101)
            self.assertEqual(len(intake_queue.listing(home)), 101)
            self.assertEqual(sync(stage=True, selection=rows[-1:]), result)
            with Service(home) as service:
                session = mcp.Session(service, token, manager=key)
                session.phase = "ready"
                reply = session.dispatch(dict(jsonrpc="2.0", id=1, method="tools/call",
                    params=dict(name="library_sync", arguments=dict(stage=True, selection=rows[:50]))))
                wire = mcp.encode_reply(reply) + b"\n"
                self.assertLess(len(wire), 65536)
                result = json.loads(wire)["result"]
                self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
                self.assertEqual(len(result["structuredContent"]["items"]), 50)
            access.revoke(home, key)
            with self.assertRaises(SourceError):
                sync(stage=True, selection=rows[-1:])

    def test_management(self):
        from warpbeam import maintenance
        with tempfile.TemporaryDirectory() as tmp:
            home,folder,backups=(Path(tmp)/s for s in ("home","folder","backups"))
            folder.mkdir()
            backups.mkdir()
            publication.manage(home,"papers")
            key=clients.issue(home,"trial","papers","reader",[],3600,None)
            token=clients.load(home,key)
            def call(name,**args):
                return maintenance.call(home,token,key,"library_"+name,args)
            with self.assertRaises(SourceError):
                call("status")
            with self.assertRaisesRegex(SourceError,"invalid_roots"):
                maintenance.enable(home,key,folder,home)
            maintenance.enable(home,key,folder,backups)
            with self.assertRaises(SourceError):
                call("sync",folder=str(home))
            with self.assertRaises(SourceError):
                call("restore",snapshot="../home",confirm=True)
            call("limit",jobs=0,pages=0,confirm=True)
            with self.assertRaisesRegex(SourceError,"denied"):
                call("limit",jobs=1,pages=1,confirm=True)
            (folder/"a.txt").write_text("local file for managed publication")
            self.assertTrue(maintenance.TOOLS["library_scan"]["annotations"]["readOnlyHint"])
            self.assertNotIn("plan",call("scan")["items"][0])
            with self.assertRaises(SourceError):
                call("scan",stage=True)
            item,=call("sync",stage=True)["items"]
            data=dict(id=item["id"],plan=item["plan"])
            with self.assertRaisesRegex(SourceError,"confirmation_required"):
                call("publish",**data,confirm=False)
            self.assertEqual(call("publish",**data,confirm=True)["revision"],1)
            from warpbeam import delegation
            from warpbeam.store import SourceStore
            data=dict(agent="consumer",doc=item["doc"],ttl=86400)
            with self.assertRaises(SourceError):
                call("grant_reader",**data)
            delegation.set_right(home,"papers",key,True)
            with self.assertRaises(SourceError):
                call("grant_reader",**data,domain="other")
            with self.assertRaises(SourceError):
                call("grant_reader",**dict(data,agent="trial"))
            child=call("grant_reader",**data)
            self.assertNotIn("token",child)
            with SourceStore(home).connect() as db:
                until=db.execute("SELECT expires FROM grants WHERE id=?",(key,)).fetchone()[0]
                self.assertLessEqual(child["expires"],until)
            sub=clients.load(home,child["profile"])
            with self.assertRaises(SourceError):
                maintenance.call(home,sub,child["profile"],"library_backup",{})
            self.assertEqual(len(call("readers")["readers"]),1)
            call("revoke_reader",profile=child["profile"])
            with self.assertRaises(SourceError):
                clients.load(home,child["profile"])
            child=call("grant_reader",**data)
            delegation.set_right(home,"papers",key,False)
            with self.assertRaises(SourceError):
                clients.load(home,child["profile"])
            delegation.set_right(home,"papers",key,True)
            child=call("grant_reader",**data)
            sid=call("backup")["snapshot"]
            self.assertTrue(call("verify",snapshot=sid)["verified"])
            restored=call("restore",snapshot=sid,confirm=True)
            self.assertEqual(restored["documents"],1)
            self.assertFalse((backups/restored["directory"]/"profiles").exists())
            access.revoke(home,key)
            with self.assertRaises(SourceError):
                clients.load(home,child["profile"])
            with self.assertRaises(SourceError):
                call("backup")
