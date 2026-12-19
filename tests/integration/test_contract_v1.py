"""Static public examples from dev5. Do not regenerate during testing."""
import hashlib
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from warpbeam import __version__, access, benchmark
from warpbeam.api import server
from warpbeam.contracts import Event
from warpbeam.service import OPERATIONS, Service, tools
from warpbeam.store import SourceStore

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = json.loads((ROOT / "tests/contracts/agent-v1.json").read_text("utf8"))


class Contract(unittest.TestCase):
    def test_discovery_schemas(self):
        self.assertEqual(CONTRACT["contract"], "agent/1")
        self.assertEqual({t["name"]: t["inputSchema"] for t in tools(OPERATIONS)},
                         CONTRACT["inputs"])

    def test_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            benchmark.demo(home)
            tokens = {role: access.grant(home, role, "lab", role)["token"]
                      for role in ("reader", "manager")}
            tokens["anonymous"] = None
            service = Service(home)
            with server(service, 0) as http:
                thread = threading.Thread(target=http.serve_forever, args=(.02,), daemon=True)
                thread.start()
                try:
                    self.replay(home, tokens, http.server_address)
                finally:
                    http.shutdown()
                    thread.join(timeout=3)

    def replay(self, home, tokens, address):
        samples = ROOT / "examples"
        store = SourceStore(home)
        state = "initial"
        cases = CONTRACT["cases"]
        self.assertEqual(len(cases), 20)
        for case in cases:
            if case["state"] != state:
                state = case["state"]
                name = {"updated": "2-upsert.json", "withdrawn": "3-withdraw.json"}[state]
                store.ingest(Event.load(samples / name), samples / "objects")
            token = tokens[case["role"]]
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            with self.subTest(operation=case["operation"], state=state, http=case["http"]):
                conn = http.client.HTTPConnection(*address, timeout=5)
                try:
                    conn.request("POST", "/v1/" + case["operation"],
                                 json.dumps(case["arguments"]), headers)
                    reply = conn.getresponse()
                    body = json.load(reply)
                    self.assertEqual(reply.status, case["http"])
                finally:
                    conn.close()
                if "version" in body:
                    self.assertEqual(body["version"], __version__)
                    body["version"] = "$version"
                if "id" in body:
                    self.assertRegex(body["id"], "^[0-9a-f]{32}$")
                    body["id"] = "$request_id"
                expected = case["response"]
                for hit, gold in zip(body.get("results", []), expected.get("results", [])):
                    self.assertAlmostEqual(hit["bm25"], gold["bm25"], places=12)
                    hit["bm25"] = gold["bm25"]
                # Python treats True == 1. Preserve the JSON types on the wire.
                self.assertEqual(json.dumps(body, sort_keys=True), json.dumps(expected, sort_keys=True))

    def test_reads_do_not_mutate_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ref = benchmark.demo(home)["ref"]
            token = access.grant(home, "reader", "lab")["token"]
            db = home / "sources.sqlite"
            before = hashlib.sha256(db.read_bytes()).digest()
            for name, args in (("describe", {}), ("search", {"query": "EF-204"}),
                               ("read", {"ref": ref}), ("resolve", {"ref": ref})):
                self.assertEqual(Service(home).agent_call(token, name, args)[1], 200)
            self.assertEqual(hashlib.sha256(db.read_bytes()).digest(), before)
