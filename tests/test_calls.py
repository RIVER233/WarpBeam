from pathlib import Path
import tempfile
import unittest

from warpbeam import WarpBeam, WarpBeamError, mcp
from warpbeam.service import Service


class CallTrace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = WarpBeam(Path(tmp.name) / "lib")
        self.add("a", "import b as lib\ndef entry():\n    中文 = lib.middle()\n    return extra()\n"
                 "def extra(): pass")
        self.add("b", "from c import leaf as tail\nasync def middle():\n    return tail()")
        self.add("c", "def leaf(): return 1")
        self.token = self.w.grant("agent", "lab")["token"]
        self.r = self.w.reader(self.token)
        self.addCleanup(self.r.close)
        self.ref = self.ref_for("a")

    def add(self, name, body, rev=1):
        self.w.ingest_text("lab", name + ".py", rev, body)

    def ref_for(self, name):
        return self.r.search(f"path:{name}.py def", mode="auto")["results"][0]["ref"]

    def test_direction_order_and_anchors(self):
        edges = self.r.trace_call(self.ref, "entry")["edges"]
        self.assertEqual([e["target"]["symbol"] for e in edges], ["middle", "extra", "leaf"])
        for e in edges:
            for key in ("caller", "site", "target"):
                pt = e[key]
                self.assertEqual(self.r.resolve_anchor(pt["anchor"])["text"], pt["text"])
        self.assertEqual(edges[0]["site"]["text"], "lib.middle")
        first, branch, last = [e["hop"] for e in edges]
        self.assertEqual(self.r.trace_call(self.ref, "entry", verify=[first, last])["status"], "verified_static")
        for path, index in (([last, first], 1), ([first, branch], 2), ([first, "0" * 64], 2)):
            self.assertEqual(self.r.trace_call(self.ref, "entry", verify=path)["failed_hop"], index)
        result = self.r.trace_call(self.ref_for("c"), "leaf", direction="caller", verify=[last, first])
        self.assertEqual(result["status"], "verified_static")
        self.assertEqual([e["hop"] for e in result["edges"]], [last, first])

    def test_revision_and_withdrawal(self):
        path = [e["hop"] for e in self.r.trace_call(self.ref, "entry", via="middle")["edges"]]
        self.add("c", "def leaf(): return 2", 2)
        self.assertEqual(self.r.trace_call(self.ref, "entry", verify=path)["failed_hop"], 2)
        self.w.withdraw("lab", "b.py", 2)
        self.assertEqual(self.r.trace_call(self.ref, "entry", verify=path)["failed_hop"], 1)
        self.add("a", "def entry(): pass", 2)
        with self.assertRaises(WarpBeamError):
            self.r.trace_call(self.ref, "entry")

    def test_scoped_grant(self):
        token = self.w.grant("limited", "lab", documents=["a.py"])["token"]
        with self.w.reader(token) as limited:
            result = limited.trace_call(self.ref, "entry")
            self.assertEqual([e["target"]["symbol"] for e in result["edges"]], ["extra"])
            self.assertNotIn("b.py", str(result))
            with self.assertRaises(WarpBeamError):
                limited.trace_call(self.ref_for("b"), "middle", direction="caller")

    def test_unresolved_bindings_and_cycles(self):
        self.add("x", "def f(): return g()\ndef g(): return f()\n"
                 "def shadow(f): return f()\ndef outer():\n    def inner(): return f()\n"
                 "    return inner()\ndef local():\n    import b\n    return b.middle()\n"
                 "def dup(): pass\ndef dup(): pass\ndef bad(): return dup()\n"
                 "def dynamic(o): return o.middle()")
        ref = self.ref_for("x")
        for name in ("shadow", "outer", "bad", "dynamic"):
            result = self.r.trace_call(ref, name)
            self.assertEqual(result["edges"], [])
            self.assertGreater(result["unresolved_calls"], 0)
        self.assertEqual(len(self.r.trace_call(ref, "f", depth=3)["edges"]), 2)
        self.assertEqual(len(self.r.trace_call(ref, "local", depth=1)["edges"]), 1)

    def test_bounded_branches(self):
        self.add("wide", "def root():\n" + "    f()\n" * 9 + "    g()\ndef f(): pass\ndef g(): pass")
        ref = self.ref_for("wide")
        self.assertTrue(self.r.trace_call(ref, "root")["truncated"])
        self.assertEqual(len(self.r.trace_call(ref, "root", via="g")["edges"]), 1)
        for opts in (dict(direction="any"), dict(depth=True), dict(depth=4), dict(verify=[]), dict(via="")):
            with self.assertRaises(WarpBeamError):
                self.r.trace_call(ref, "root", **opts)

    def test_verify_chain_pairs_are_independently_resolvable(self):
        result = self.r.verify_chain(self.ref, ["entry", "b.middle", "leaf"])
        self.assertEqual(result["status"], "verified_static")
        self.assertEqual([(h["site"], h["definition"]) for h in result["hops"]], [(0, 1), (2, 3)])
        self.assertEqual([p["role"] for p in result["citations"]], ["site", "definition"] * 2)
        self.assertEqual(result["citations"][0]["text"], "    中文 = lib.middle()")
        for p in result["citations"]:
            self.assertEqual(self.r.resolve_anchor(p["anchor"])["text"], p["text"])
        self.add("b", "async def middle(): pass", 2)
        changed = self.r.verify_chain(self.ref, ["entry", "middle", "leaf"])
        self.assertEqual((changed["failed_hop"], changed["citations"]), (2, []))
        with self.assertRaises(WarpBeamError):
            self.r.resolve_anchor(result["citations"][1]["anchor"])

    def test_verify_chain_rejects_spliced_or_out_of_scope_path(self):
        for names, failed in ((["entry", "middle", "extra"], 2), (["entry", "leaf"], 1),
                              (["x.entry", "middle"], 1), (["entry", "x.middle"], 1)):
            reply = self.r.verify_chain(self.ref, names)
            self.assertEqual((reply["status"], reply["failed_hop"]), ("unverified", failed))
            self.assertEqual(reply["citations"], [])
        token = self.w.grant("restricted", "lab", documents=["a.py", "b.py"])["token"]
        with self.w.reader(token) as limited:
            result = limited.verify_chain(self.ref, ["entry", "middle", "leaf"])
            self.assertEqual(result["failed_hop"], 2)
            self.assertNotIn("c.py", str(result))
            with self.assertRaises(WarpBeamError):
                limited.verify_chain(self.ref_for("c"), ["leaf", "extra"])
        self.add("a", "def entry(): pass", 2)
        with self.assertRaises(WarpBeamError):
            self.r.verify_chain(self.ref, ["entry", "middle"])

    def test_verify_chain_disambiguates_modules_and_skips_display_cap(self):
        self.add("d", "def leaf(): pass")
        self.add("many", "import c, d\ndef root():\n" + "    c.leaf()\n" * 9 + "    d.leaf()")
        ref = self.ref_for("many")
        self.assertEqual(self.r.verify_chain(ref, ["root", "leaf"])["reason"], "ambiguous_target")
        result = self.r.verify_chain(ref, ["many.root", "d.leaf"])
        self.assertEqual(result["citations"][0]["line"], 12)
        self.assertEqual(result["citations"][1]["anchor"]["doc_id"], "d.py")
        repeated = self.r.verify_chain(ref, ["root", "c.leaf"])
        self.assertEqual(repeated["hops"][0]["site_count"], 9)
        self.assertEqual(repeated["citations"][0]["line"], 3)

    def test_verify_chain_input_and_recursion(self):
        self.add("loop", "def f(): return g()\ndef g(): return f()")
        ref = self.ref_for("loop")
        self.assertEqual(len(self.r.verify_chain(ref, ("f", "g", "f", "g"))["citations"]), 6)
        for names in ([], ["entry"], ["entry", 3], "ab", ["entry", "a..b"], ["entry"] * 5):
            with self.assertRaises(WarpBeamError):
                self.r.verify_chain(ref, names)

    def test_verify_chain_mcp(self):
        with Service(self.w.home) as svc:
            for enabled in (False, True):
                session = mcp.Session(svc, self.token, reader_profile=True, calls=enabled)
                session.phase = "ready"
                listing = session.dispatch(dict(jsonrpc="2.0", id=1, method="tools/list"))
                self.assertEqual("verify_chain" in [t["name"] for t in listing["result"]["tools"]], enabled)
                for names in (["entry", "middle", "leaf"], ["entry"]):
                    params = dict(name="verify_chain", arguments=dict(ref=self.ref, functions=names))
                    reply = session.dispatch(dict(jsonrpc="2.0", id=2, method="tools/call", params=params))
                    if not enabled:
                        self.assertIn("error", reply)
                    elif len(names) == 1:
                        self.assertTrue(reply["result"]["isError"])
                    else:
                        self.assertEqual(len(reply["result"]["structuredContent"]["citations"]), 4)

    def test_opt_in_mcp(self):
        with Service(self.w.home) as svc:
            for enabled in (False, True):
                s = mcp.Session(svc, self.token, reader_profile=True, calls=enabled)
                s.phase = "ready"
                listing = s.dispatch(dict(jsonrpc="2.0", id=1, method="tools/list"))
                self.assertEqual("trace_call" in [t["name"] for t in listing["result"]["tools"]], enabled)
                params = dict(name="trace_call", arguments=dict(ref=self.ref, symbol="entry"))
                reply = s.dispatch(dict(jsonrpc="2.0", id=2, method="tools/call", params=params))
                if enabled:
                    self.assertEqual(reply["result"]["structuredContent"]["status"], "static")
                else:
                    self.assertIn("error", reply)
