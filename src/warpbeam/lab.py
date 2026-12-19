"""Opt-in, local owner workbench. No route to the agent server or arbitrary files."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
from pathlib import Path
import secrets
import sqlite3
import threading
from tempfile import TemporaryDirectory
from time import monotonic

from . import lab_demo, papers, project
from .contracts import SourceError
from .hypotheses import Journal
from .store import SourceStore

ASSETS = {"/": ("lab.html", "text/html"), "/lab.css": ("lab.css", "text/css"),
          "/lab.js": ("lab.js", "text/javascript")}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, *args):
        pass

    def reply(self, code, data=b"", media="application/json", stream=False):
        self.send_response(code)
        self.send_header("Content-Type", media + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; "
                         "frame-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; "
                         "form-action 'none'; object-src 'none'")
        if not stream:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.reply(404)
        if self.server.library is not None:
            assets = {"/": ("library.html", "text/html"), "/library.js": ("library.js", "text/javascript"),
                      "/library.css": ("library.css", "text/css")}
            if self.path not in assets:
                return self.reply(404)
            name, media = assets[self.path]
        elif self.server.review_home is not None and self.path in ("/", "/review.js"):
            name, media = ("review.html", "text/html") if self.path == "/" else ("review.js", "text/javascript")
        elif self.server.project is not None and self.path in ("/setup", "/measurement", "/project.js"):
            if self.path == "/project.js":
                name, media = "project.js", "text/javascript"
            else:
                name, media = "project.html", "text/html"
        elif self.path in ASSETS:
            name, media = ASSETS[self.path]
        else:
            return self.reply(404)
        self.reply(200, files("warpbeam").joinpath(name).read_bytes(), media)

    def do_POST(self):
        host = self.server.host
        if (self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host
                or self.headers.get("Content-Type") != "application/json"
                or not secrets.compare_digest(self.headers.get("Authorization", "").encode(),
                                              ("Bearer " + self.server.secret).encode())):
            return self.reply(403)
        if self.server.library is not None:
            if self.path != "/library":
                return self.reply(404)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 46 * 1024 * 1024:
                    return self.reply(413)
                payload = json.loads(self.rfile.read(size))
                with self.server.lock:
                    result = self.server.library.dispatch(payload)
                return self.reply(200, json.dumps(result, ensure_ascii=False).encode())
            except SourceError as exc:
                return self.reply(409, json.dumps({"error": str(exc)}).encode())
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                return self.reply(400, b'{"error":"invalid_entry"}')
            except (OSError, sqlite3.Error):
                return self.reply(500, b'{"error":"storage_error"}')
        setup = self.path == "/project" and self.server.project is not None
        reviewing = self.server.review_home is not None and self.path == "/review"
        if self.server.journal is None and not (setup or reviewing):
            return self.reply(409)
        if self.path == "/stream":
            value = self.headers.get("X-History-End", "0")
            if not (value.isascii() and value.isdigit() and len(value) <= 18):
                return self.reply(400)
            self.reply(200, media="application/x-ndjson", stream=True)
            try:
                self.stream(int(value))
            except (OSError, ValueError, sqlite3.Error):
                pass
            return
        if self.path != "/append" and not (setup or reviewing):
            return self.reply(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= (12 * 1024 * 1024 if setup else 65536):
                raise ValueError()
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError()
            if reviewing:
                from .suggestions import review
                return self.reply(200, json.dumps(review(self.server.review_home, payload)).encode())
            if setup and payload["action"] == "inspect":
                # Only reads uploaded bytes. PDF extraction needs no journal lock.
                return self.reply(200, json.dumps(papers.inspect(payload["upload"])).encode())
            if setup:
                with self.server.lock:
                    journal = self.server.journal
                    if payload["action"] == "status":
                        state = dict(created=journal is not None, name=self.server.project.absolute().name)
                        if journal:
                            page = journal.window()
                            state.update(seq=page["seq"], rule=page["fresh"]["rule"])
                    else:
                        state = project.process(self.server.project, journal, self.server.preview_key, payload)
                        if state["saved"] and journal is None:
                            self.server.journal = project.open_project(self.server.project)
                return self.reply(200, json.dumps(state).encode())
            action, seq = payload["action"], payload["expected"]
            with self.server.lock:
                if action == "sample" and self.server.demo:
                    lab_demo.sample(self.server.journal, seq)
                elif action in ("assess", "challenge", "mapping"):
                    data = payload["data"]
                    journal = self.server.journal
                    decide = {"assess": journal.assess, "challenge": journal.challenge,
                              "mapping": journal.map_definitions}[action]
                    decide(data["ticket"], data["reviewer"], data["decision"], data["note"])
                else:
                    self.server.journal.append(seq, action, payload["data"])
        except SourceError as exc:
            return self.reply(409, json.dumps({"error": str(exc)}).encode())
        except (OSError, sqlite3.Error):
            return self.reply(500, b'{"error":"storage_error"}')
        except (ValueError, KeyError, TypeError):
            return self.reply(400, b'{"error":"invalid_entry"}')
        self.reply(200, b'{"ok":true}')

    def stream(self, end):
        server = self.server
        with SourceStore(server.journal.home, readonly=True).connect() as db:
            last, previous, heartbeat = None, None, monotonic()
            while not server.stop.is_set():
                version = db.execute("PRAGMA data_version").fetchone()[0]
                if version != last:
                    state = server.journal.window(end)
                    state.update(project=server.project is not None, demo=server.demo, draft=lab_demo.DRAFT if server.demo else {})
                    if server.project is not None:
                        state["project_name"] = server.project.absolute().name
                    if state != previous:
                        self.wfile.write(json.dumps(state).encode() + b"\n")
                        previous = state
                    last = version
                if monotonic() >= heartbeat:
                    self.wfile.write(b"\n")
                    heartbeat = monotonic() + 5
                if server.stop.wait(0.4):
                    break


class Server(ThreadingHTTPServer):
    def __init__(self, journal, demo=False, directory=None, review_home=None, library=None):
        self.library = library
        self.review_home = review_home
        self.project = directory
        self.preview_key = secrets.token_hex(32)
        self.journal, self.demo = journal, demo
        self.secret = secrets.token_urlsafe(32)
        self.lock, self.stop = threading.Lock(), threading.Event()
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.url = "http://" + self.host + ("/#" if journal or review_home or library else "/setup#") + self.secret

    def server_close(self):
        self.stop.set()
        super().server_close()


def launch(args):
    review_home = getattr(args, "review", None)
    if review_home and (any((args.project, args.demo, args.home, args.domain, args.rule, args.book))
                        or not (review_home / "sources.sqlite").is_file()):
        raise SourceError("invalid_review_options")
    if args.project and any((args.demo, args.home, args.domain, args.rule, args.book)):
        raise SourceError("invalid_project_options")
    if args.demo and any((args.home, args.domain, args.rule, args.book)):
        raise SourceError("invalid_demo")
    if not review_home and not args.demo and not args.project and not all((args.home, args.domain, args.rule, args.book)):
        raise SourceError("missing_lab_options")
    with TemporaryDirectory() as tmp:
        if review_home:
            journal = None
        elif args.project:
            journal = project.open_project(args.project)
        elif args.demo:
            journal = lab_demo.seed(Path(tmp), reviewed=False, split=True)
        else:
            journal = Journal(args.home, args.domain, args.rule, args.book)
        with Server(journal, args.demo, args.project, review_home) as server:
            print(server.url, flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
