"""Opt-in loopback JSON endpoint for a trusted single-user workstation."""
import json
import re
import socket
import time
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

from .service import MAX_FRAME, OPERATIONS, decode


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, *args):
        pass  # Never log raw paths or header values.

    def send_error(self, code, *args):
        self.reply(code, {"error": "http_error"})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if self.command != "HEAD":
            self.wfile.write(data)
        if status >= 400:
            # Finish the response, then discard in-flight bytes within fixed
            # time and byte budgets so close does not reset the connection.
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + 0.1
            remaining = 2 * MAX_FRAME
            while remaining and (wait := deadline - time.monotonic()) > 0:
                self.connection.settimeout(wait)
                try:
                    chunk = self.connection.recv(min(8192, remaining))
                except TimeoutError:
                    break
                if not chunk:
                    break
                remaining -= len(chunk)

    def do_POST(self):
        port = self.server.server_port
        if (self.headers.get_all("Host") != [f"127.0.0.1:{port}"]
                or "Origin" in self.headers):
            return self.reply(403, {"error": "local_only"})
        if self.path not in {"/v1/" + name for name in OPERATIONS}:
            return self.reply(404, {"error": "unknown_operation"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "json_required"})
        lengths = self.headers.get_all("Content-Length", [])
        if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                or not re.fullmatch("[0-9]{1,10}", lengths[0])):
            return self.reply(400, {"error": "invalid_length"})
        size = int(lengths[0])
        if size > MAX_FRAME:
            return self.reply(413, {"error": "too_large"})
        data = self.rfile.read(size)
        if len(data) != size:
            return self.reply(400, {"error": "incomplete"})
        try:
            args = decode(data)
        except (ValueError, RecursionError):
            return self.reply(400, {"error": "invalid_json"})
        values = self.headers.get_all("Authorization", [])
        match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", values[0], re.I) if len(values) == 1 else None
        token = match[1] if match else None
        body, status, _ = self.server.service.agent_call(token, self.path[4:], args)
        self.reply(status, body)


class LocalServer(HTTPServer):
    def handle_error(self, request, client_address):
        if not isinstance(sys.exception(), OSError):
            print("HTTP request failed", file=sys.stderr)


def server(service, port):
    http = LocalServer(("127.0.0.1", port), Handler)
    http.service = service
    return http
