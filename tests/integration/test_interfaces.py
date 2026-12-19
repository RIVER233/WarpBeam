"""Compare actual CLI, loopback HTTP and MCP stdio against one live store."""
import http.client
import io
from contextlib import redirect_stderr
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from warpbeam import access, benchmark
from warpbeam.api import server
from warpbeam.service import Service
from warpbeam.mcp import Session


class Interfaces(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.ref = benchmark.demo(self.home)["ref"]
        self.reader = access.grant(self.home, "analyst", "lab")
        self.token = self.reader["token"]
        self.cmd = [sys.executable, "-B", "-m", "warpbeam.cli", "--home", tmp.name]
        self.http = server(Service(self.home), 0)
        self.addCleanup(self.http.server_close)
        thread = threading.Thread(target=self.http.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.http.shutdown)

    def post(self, name, data, **headers):
        conn = http.client.HTTPConnection(*self.http.server_address, timeout=4)
        try:
            conn.request("POST", "/v1/" + name, data,
                         {"Content-Type": "application/json",
                          "Authorization": "Bearer " + self.token, **headers})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def rpc(self, *requests):
        init = {"protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"}}
        messages = [{"id": 0, "method": "initialize", "params": init},
                    {"method": "notifications/initialized"}, *requests]
        lines = "".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages)
        proc = subprocess.run(self.cmd + ["mcp"], input=lines, capture_output=True,
                              env=dict(os.environ, WARPBEAM_TOKEN=self.token),
                              text=True, check=True, timeout=8)
        self.assertEqual(proc.stderr, "")
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(replies[0]["result"]["protocolVersion"], init["protocolVersion"])
        self.assertEqual(len(replies), len(requests) + 1)
        return replies[1:]

    def compare(self, name, arguments, status=200, code=0):
        args = [name]
        for key, value in arguments.items():
            if key not in ("query", "ref"):
                args.append("--" + key)
            args.append(str(value))
        proc = subprocess.run(self.cmd + args, capture_output=True, text=True, timeout=8)
        self.assertEqual(proc.returncode, code, proc.stderr)
        body = json.loads(proc.stdout)
        self.assertNotIn(str(self.home), proc.stdout)
        self.assertEqual(self.post(name, json.dumps(arguments)), (status, body))
        reply, = self.rpc({"id": "a", "method": "tools/call",
                           "params": {"name": name, "arguments": arguments}})
        self.assertEqual(reply["id"], "a")
        result = reply["result"]
        self.assertEqual(result["isError"], bool(code))
        self.assertEqual(result["structuredContent"], body)
        self.assertEqual(json.loads(result["content"][0]["text"]), body)
        return body

    def test_live_revision_and_paging(self):
        self.compare("resolve", {"ref": self.ref})
        result = self.compare("search", {"query": "water", "mode": "h0", "domain": "lab"})
        ref = result["results"][0]["ref"]
        first = self.compare("read", {"ref": ref, "limit": 1})
        self.assertEqual(first["next_offset"], 1)
        last = self.compare("read", {"ref": ref, "offset": 1, "limit": 1})
        self.assertIsNone(last["next_offset"])
        self.assertEqual(last["passages"][0]["ref"], ref)
        self.assertEqual(self.compare("read", {"ref": ref, "offset": 2})["passages"], [])
        samples = Path(__file__).resolve().parents[2] / "examples"
        subprocess.run(self.cmd + ["ingest", samples / "2-upsert.json"], check=True,
                       capture_output=True, timeout=8)
        for op in ("resolve", "read"):
            body = self.compare(op, {"ref": self.ref}, 409, 5)
            self.assertEqual(set(body), {"schema", "status", "http_status"})
        self.compare("read", {"ref": ref})

    def test_contract_failures(self):
        self.compare("describe", {})
        self.compare("explore", {}, 501, 2)
        self.compare("read", {"ref": self.ref, "domain": "other"}, 403, 6)
        self.compare("read", {"ref": self.ref, "offset": -1}, 422, 2)
        self.compare("resolve", {"ref": "bad"}, 422, 2)
        self.compare("resolve", {"ref": self.ref.replace(":EF-204:", ":unknown:")}, 404, 4)
        other = {"ref": self.ref.replace(":lab:", ":other:")}
        self.assertEqual(self.post("resolve", json.dumps(other))[0], 403)
        reply, = self.rpc({"id": 2, "method": "tools/call",
                           "params": {"name": "resolve", "arguments": other}})
        self.assertEqual(reply["result"]["structuredContent"]["status"], "denied")
        self.compare("search", {"query": ""}, 422, 2)
        self.compare("search", {"query": "a", "limit": 51}, 422, 2)
        self.assertTrue(self.compare("search", {"query": "EF-204", "domain": "lab"})["results"])
        self.assertEqual(self.post("search", '{"query":"EF-204","domain":"other"}')[0], 403)
        self.assertEqual(Service(self.home).call("search", {"query":"EF-204", "domain":"other"})[0]["results"], [])

    def test_corrupt_neighbor_and_withdrawn_anchor(self):
        from warpbeam.store import SourceStore
        store = SourceStore(self.home)
        anchor = store.search("fatigue")["results"][0]["ref"]
        with store.connect() as db:
            db.execute("UPDATE passages SET body='altered' WHERE doc_id='FX-7' AND ordinal=1")
        self.assertEqual(self.compare("read", {"ref": anchor}, 503, 3),
                         {"error": "index_mismatch"})
        samples = Path(__file__).resolve().parents[2] / "examples"
        subprocess.run(self.cmd + ["source", "apply", samples / "3-withdraw.json"],
                       check=True, capture_output=True, timeout=8)
        self.compare("read", {"ref": self.ref}, 409, 5)
        self.assertEqual(self.compare("search", {"query": "EF-204"})["results"], [])

    def test_trace_and_cache(self):
        service = Service(self.home, trace=True)
        stream = io.StringIO()
        with redirect_stderr(stream):
            for _ in range(2):
                body, status, _ = service.call("search", {"query": "EF-204", "mode": "h0"})
                self.assertTrue(body["results"])
                self.assertEqual(status, 200)
            service.store.vectors.budget = 0
            service.call("search", {"query": "secret-query", "mode": "h0"})
            service.call("read", {"ref": self.ref})
        log = stream.getvalue()
        for private in ("EF-204", "secret-query", self.ref, str(self.home), "42 MPa"):
            self.assertNotIn(private, log)
        first, second, fallback, read = map(json.loads, log.splitlines())
        self.assertGreater(first["usage"]["calls"], 0)
        self.assertEqual(second["usage"]["calls"], 0)
        self.assertGreater(second["usage"]["cache_hits"], 0)
        self.assertEqual(second["usage"]["cost_usd"], 0)
        self.assertEqual(fallback["warnings"], ["vector_budget"])
        self.assertEqual(fallback["effective_mode"], "lexical")
        self.assertGreaterEqual(read["ms"], 0)

    def test_read_only_empty_and_handshake(self):
        home = self.home / "unused"
        service = Service(home)
        self.assertEqual(service.call("search", {"query": "anything"})[0]["results"], [])
        self.assertFalse(home.exists())
        session = Session(service)
        result = session.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(result["error"]["code"], -32002)
        proc = subprocess.run(self.cmd + ["mcp"], input=b"{bad}\n" + b"x"*66000 +
                              b'\n{"jsonrpc":"2.0","method":"ping","id":5}\n',
                              capture_output=True, timeout=8, check=True)
        bad, oversized, ping = map(json.loads, proc.stdout.splitlines())
        self.assertEqual(bad["error"]["code"], -32700)
        self.assertEqual(oversized["error"]["code"], -32600)
        self.assertEqual(ping["result"], {})

    def test_transport_grants(self):
        self.assertEqual(self.post("describe", "{}", Authorization="")[0], 401)
        change = {"doc_id": "sample", "text": "Document body"}
        self.assertEqual(self.post("create", json.dumps(change))[0], 403)
        manager = access.grant(self.home, "worker", "lab", "manager")
        self.token = manager["token"]
        listing, proposed = self.rpc({"id": 1, "method": "tools/list"},
                                     {"id": 2, "method": "tools/call",
                                      "params": {"name": "create", "arguments": change}})
        names = {t["name"] for t in listing["result"]["tools"]}
        self.assertTrue({"create", "update", "withdraw"} <= names)
        self.assertNotIn("approve", names)
        request = proposed["result"]["structuredContent"]
        self.assertEqual(request["status"], "pending")
        proc = subprocess.run(self.cmd + ["access", "approve", request["id"]],
                              check=True, capture_output=True, timeout=8)
        self.assertEqual(json.loads(proc.stdout)["status"], "approved")
        self.assertEqual(self.post("search", '{"query":"body"}')[1]["results"][0]["doc_id"], "sample")
        session = Session(Service(self.home), self.token)
        session.phase = "ready"
        message = {"method": "tools/list", "id": 3, "jsonrpc": "2.0"}
        self.assertIn("result", session.dispatch(message))
        access.revoke(self.home, manager["id"])
        self.assertIn("error", session.dispatch(message))
        self.assertEqual(self.post("describe", "{}")[0], 401)

    def test_owner_cli_workflow(self):
        def owner(*args, code=0):
            proc = subprocess.run(self.cmd + ["access", *args], capture_output=True,
                                  text=True, timeout=8)
            self.assertEqual(proc.returncode, code, proc.stderr)
            self.assertEqual(proc.stderr, "")
            return json.loads(proc.stdout)

        issued = owner("grant", "importer", "--domain", "notes", "--role", "manager",
                       "--direct", "create", "--ttl", "600")
        self.token = issued["token"]
        self.assertNotIn(self.token, json.dumps(owner("list")))
        self.assertEqual(self.post("create", '{"doc_id":"N","text":"note"}')[0], 200)
        update = '{"doc_id":"N","expected_revision":1,"text":"new note"}'
        status, request = self.post("update", update)
        self.assertEqual(status, 202)
        key = request["id"]
        review = owner("inspect", key)
        self.assertEqual((review["domain"], review["base"], review["text"]),
                         ("notes", 1, "new note"))
        owner("reject", key)
        owner("approve", key, code=4)
        self.assertEqual(owner("history")[0]["state"], "rejected")
        owner("revoke", issued["id"])
        self.assertEqual(self.post("search", '{"query":"note"}')[0], 401)

    def test_document_grant_across_transports(self):
        proc = subprocess.run(self.cmd + ["access", "grant", "focused", "--domain", "lab",
                                          "--doc", "EF-204", "--doc", "NOTE"],
                              check=True, capture_output=True, timeout=8)
        grant = json.loads(proc.stdout)
        self.token = grant["token"]
        self.assertEqual(grant["documents"], ["EF-204", "NOTE"])
        hidden = {"query": "water"}
        self.assertEqual(self.post("search", json.dumps(hidden))[1]["results"], [])
        replies = self.rpc({"id": 1, "method": "tools/call",
                            "params": {"name": "search", "arguments": hidden}},
                           {"id": 2, "method": "tools/call",
                            "params": {"name": "resolve", "arguments": {"ref": self.ref}}})
        self.assertEqual(replies[0]["result"]["structuredContent"]["results"], [])
        self.assertEqual(replies[1]["result"]["structuredContent"]["status"], "ok")

    def test_transport_boundaries(self):
        with socket.create_connection(self.http.server_address, timeout=3) as conn:
            conn.sendall(b"POST /v1/search HTTP/1.1\r\nContent-Length: 200\r\n")
        for data in ('{"query":"a","limit":true}', '{"home":"bad","query":"a"}', '[]'):
            self.assertEqual(self.post("search", data)[0], 422)
        self.assertEqual(self.post("search", '{"query":"a","query":"b"}')[0], 400)
        self.assertEqual(self.post("search", "{}", Host="example.org")[0], 403)
        self.assertEqual(self.post("search", "{}", Origin="null")[0], 403)
        for _ in range(10):
            self.assertEqual(self.post("search", "x"*65537), (413, {"error": "too_large"}))
        self.assertEqual(self.post("ingest", "{}")[0], 404)
        tools, unknown = self.rpc({"method": "tools/list", "id": 1},
                                  {"method": "tools/call", "params": {"name": "ingest"}, "id": 2})
        self.assertEqual({t["name"] for t in tools["result"]["tools"]},
                         {"search", "read", "resolve", "describe", "explore"})
        self.assertEqual(unknown["error"]["code"], -32602)
