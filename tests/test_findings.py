"""Real profile policy, real MCP dispatch, disposable database. No client or remote parser."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import WarpBeam, clients, mcp, maintenance, findings, services_config
from warpbeam.cli import parser, run
from warpbeam.contracts import SourceError
from warpbeam.service import Service


class Findings(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "library"
        self.wb = WarpBeam(self.home)
        for doc, text in (("a", "A stable route was observed."), ("b", "The control used a second route.")):
            self.wb.ingest_text("papers", doc, 1, text)
        self.refs = [self.wb.search(q, domain="papers")["results"][0]["ref"] for q in ("stable", "control")]
        self.writer = self.connect("author", "--suggest")
        self.reviewer = self.connect("curator", "--review-findings")

    def connect(self, name, *flags, domain="papers"):
        args = ["--home", str(self.home), "agent", "connect", name, "--domain", domain, "--graph", *flags]
        if "--manage-library" in flags:
            for arg in ("folder", "backups"):
                folder = self.home.parent / arg
                folder.mkdir(exist_ok=True)
                args.extend(["--" + arg, str(folder)])
        tools = ["search", "resolve", "read", "evidence_paths", "list_documents",
                 *maintenance.TOOLS, *findings.TOOLS, "propose_finding"]
        with patch.object(clients, "probe", return_value=dict(ok=True, tools=tools, server_version="test")):
            key = run(parser().parse_args(args))[0]["profile"]
        manager = key if maintenance.active(self.home, key) else None
        session = mcp.Session(Service(self.home), clients.load(self.home, key), graph=True, manager=manager)
        session.test_key = key
        session.phase = "ready"
        return session

    @staticmethod
    def rpc(session, name=None, **args):
        params = dict(name=name, arguments=args) if name else {}
        response = session.dispatch(dict(jsonrpc="2.0", id=1, method="tools/call" if name else "tools/list",
                                         params=params))
        if name:
            return response["result"]["structuredContent"]
        return [tool["name"] for tool in response["result"]["tools"]]

    def submit(self):
        return self.rpc(self.writer, "propose_finding", headline="Route comparison", why="Check stability",
                        source_ref=self.refs[0], target_ref=self.refs[1], verbatim_quote="stable route",
                        target_quote="second route", left_concept="source", right_concept="control")["id"]

    def test_approval_and_revocation(self):
        pid = self.submit()
        tools = self.rpc(self.reviewer)
        self.assertTrue({"library_findings", "library_review", "audit_evidence", "audit_report",
                         "expand_search", "compare_edition"} <= set(tools))
        self.assertEqual(len(tools), len(set(tools)))
        self.assertNotIn("library_review", self.rpc(self.writer))
        self.assertNotIn("propose_finding", tools)
        self.assertFalse(set(maintenance.TOOLS) & set(tools))
        self.assertEqual(self.rpc(self.reviewer, "library_findings")["items"][0]["id"], pid)
        def review(session, confirm=True):
            return self.rpc(session, "library_review", id=pid, decision="accept", confirm=confirm)
        self.assertEqual(review(self.reviewer, False)["error"], "confirmation_required")
        self.assertEqual(review(self.connect("admin", "--manage-library"))["error"], "denied")
        self.assertEqual(review(self.connect("author", "--review-findings"))["error"], "denied")
        self.wb.ingest_text("other", "a", 1, "Another domain")
        other = self.connect("other", "--review-findings", domain="other")
        self.assertEqual(self.rpc(other, "library_findings")["items"], [])
        self.assertEqual(review(other)["error"], "missing")
        self.assertEqual(review(self.reviewer)["status"], "accepted")
        self.assertEqual(review(self.reviewer)["error"], "missing")
        self.assertEqual(self.rpc(self.reviewer, "library_findings")["items"], [])
        graph = self.rpc(self.writer, "evidence_paths", start="source", canvas=True)
        self.assertTrue(graph["links"])
        self.wb.revoke(self.reviewer.test_key)
        self.assertIn("error", review(self.reviewer))

    def test_stale_and_scoped_recheck(self):
        pid = self.submit()
        args = dict(items=[dict(ref=r) for r in self.refs])
        self.assertEqual(self.rpc(self.writer, "audit_evidence", **args)["status"], "current")
        scoped = self.connect("limited", "--doc", "a")
        self.assertIn("error", self.rpc(scoped, "audit_evidence", **args))
        self.wb.withdraw("papers", "b", 2)
        self.assertEqual(self.rpc(self.reviewer, "library_findings")["items"], [dict(id=pid, current=False)])
        self.assertEqual(self.rpc(self.reviewer, "library_review", id=pid, decision="accept", confirm=True)["error"], "stale")
        self.assertEqual(self.rpc(self.reviewer, "library_review", id=pid, decision="dismiss", confirm=True)["status"], "dismissed")
        self.assertEqual(self.rpc(self.writer, "audit_report", **args,
                                  claims=[dict(id="c", requires=[0,1])])["review"][0]["id"], "c")

    def test_private_pipe_and_no_browser_commands(self):
        import io
        import json
        import argparse
        cli = parser()
        names = next(a.choices for a in cli._actions if isinstance(a, argparse._SubParsersAction))
        self.assertFalse({"library", "lab", "project"} & names.keys())
        self.assertIn("gui", names)
        args = cli.parse_args(["--home", str(self.home), "parser-config", "mineru", "--key-stdin"])
        with patch("sys.stdin", io.TextIOWrapper(io.BytesIO(b"temporary-pipe-value"))) as pipe:
            result, code = run(args)
        self.assertEqual(code, 0)
        self.assertTrue(result["configured"])
        self.assertNotIn("temporary", json.dumps(result))
        self.assertFalse(result["auto_on_import"])
        self.assertNotIn("temporary", str(self.rpc(self.connect("admin", "--manage-library"), "library_status")))

    def test_config_never_returns_key_fragments(self):
        value = "SyntheticCredentialForLocalTest"
        result = services_config.save_parser_config(self.home, dict(provider="mineru", api_key=value))
        self.assertNotIn(value[:5], str(result))
        self.assertNotIn(value[-4:], str(result))
        self.assertNotIn(value, str(self.rpc(self.connect("admin", "--manage-library"), "library_status")))
        self.assertNotIn("services", self.rpc(self.reviewer))
        with self.assertRaises(SourceError):
            self.connect("invalid", "--review-findings", "--doc", "a")
