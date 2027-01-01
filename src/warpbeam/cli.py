"""Command line interface. JSON on stdout for application results."""
import argparse
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from . import __version__, access, benchmark, hybrid, intake, retrieval
from .contracts import Event, SourceError
from .store import SourceStore
from .service import OPERATIONS, Service


def doctor(home):
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(body)")
        fts5 = True
    except sqlite3.Error:
        fts5 = False
    try:
        home.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=home) as probe:
            probe.write(b"ok")
        writable = True
    except OSError:
        writable = False
    pdf = importlib.util.find_spec("pypdf") is not None
    return {"schema": "doctor/1", "sqlite": sqlite3.sqlite_version,
            "fts5": fts5, "writable": writable, "ok": fts5 and writable,
            "pypdf_detected": pdf,
            "capabilities": ["source/1"] + (["search/1", "resolve/1", "read/1", "describe/1"] if fts5 else [])}


def parser():
    cli = argparse.ArgumentParser(prog="warpbeam", description="Search and verify local evidence")
    cli.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    cli.add_argument("--home", type=Path, help="state directory (default WARPBEAM_HOME or .warpbeam)")
    cli.add_argument("--trace", action="store_true", help="emit operation diagnostics on stderr")
    cli.add_argument("--pretty", action="store_true", help="indent JSON output for terminal reading")
    commands = cli.add_subparsers(dest="command", required=True)
    from . import agent_setup
    agent_setup.configure(commands)
    from . import parse_usage
    parse_usage.configure(commands)
    from . import history, vault
    history.configure(commands)
    vault.configure(commands)
    intake.add_commands(commands)
    local = commands.add_parser("local", help="reference owner-selected text or large objects in place")
    actions = local.add_subparsers(dest="action", required=True)
    for action in ("bind", "withdraw", "status"):
        operation = actions.add_parser(action)
        operation.add_argument("--domain", required=True)
        operation.add_argument("--doc", required=True)
        if action != "status":
            operation.add_argument("--revision", type=int, required=True)
        if action == "bind":
            operation.add_argument("--root", type=Path, required=True)
            operation.add_argument("--media-type", help="bind opaque original by streaming SHA-256, no extraction")
            operation.add_argument("relative", type=Path)
    enable = commands.add_parser("enable-graph", help="opt a reader grant into evidence paths")
    enable.add_argument("id")
    commands.add_parser("review-suggestion", help="owner discovery queue: list, inspect or decide via JSON stdin")
    report = commands.add_parser("review-report", help="export de-identified discovery decisions for one grant")
    report.add_argument("grant_id")
    report.add_argument("--baseline", help="compare against a separate, matched retrieval grant")
    permissions = commands.add_parser("access", help="owner grant and review controls")
    controls = permissions.add_subparsers(dest="action", required=True)
    grant = controls.add_parser("grant", help="issue one secret for a named agent and domain")
    grant.add_argument("agent")
    grant.add_argument("--domain", required=True)
    from .memory import options
    options(grant)
    grant.add_argument("--in-place", action="store_true", help="read selected local bindings, requires --doc")
    grant.add_argument("--object-mib", type=int, help="per-audit streaming budget for local originals (default 256)")
    grant.add_argument("--doc", action="append", help="restrict to this document ID (repeatable)")
    grant.add_argument("--suggest", action="store_true", help="allow a reader to queue discovery candidates")
    grant.add_argument("--role", choices=("reader", "manager"), default="reader")
    grant.add_argument("--direct", choices=("create", "update"), action="append", default=[])
    grant.add_argument("--ttl", type=int, default=3600, help="seconds, maximum 86400")
    controls.add_parser("list")
    controls.add_parser("history")
    controls.add_parser("pending")
    controls.add_parser("audit")
    for command in ("revoke", "inspect", "approve", "reject"):
        controls.add_parser(command).add_argument("id")
    commands.add_parser("doctor", help="probe SQLite FTS5, storage and optional packages")
    demo = commands.add_parser("demo", help="initialize, export or replay the fictional corpus")
    demo_mode = demo.add_mutually_exclusive_group()
    demo_mode.add_argument("--export", type=Path, metavar="DIR",
                           help="write wheel-bundled source/1 examples into a fresh directory")
    edition = commands.add_parser("edition", help="compare editions and review claim dependencies via JSON stdin")
    edition.add_argument("action", choices=("pin","select","compare","review","history"))
    demo_mode.add_argument("--editions", action="store_true", help="trace a procedure across two editions")
    demo_mode.add_argument("--report", action="store_true", help="trace claims after a study is withdrawn")
    commands.add_parser("pack-asset", help="seal scoped JSON from stdin using WARPBEAM_TOKEN")
    commands.add_parser("audit-asset", help="recheck knowledge/1, knowledge/2 or knowledge/3 from stdin using WARPBEAM_TOKEN")
    commands.add_parser("audit-report", help="check claim dependencies from JSON stdin using WARPBEAM_TOKEN")
    commands.add_parser("audit-evidence", help="verify cited passages from JSON stdin using WARPBEAM_TOKEN")
    demo_mode.add_argument("--falsification", action="store_true",
                           help="simulate a prediction, conflicting tests and withdrawal in a fresh directory")
    demo_mode.add_argument("--walkthrough", action="store_true",
                           help="replay init, replacement, withdrawal and ranking in a disposable home")
    evaluate = commands.add_parser("evaluate", help="score the isolated synthetic benchmark")
    evaluate.add_argument("--mode", choices=(*hybrid.MODES, "all"), default="lexical")
    source = commands.add_parser("source", help="manage source/1 documents")
    actions = source.add_subparsers(dest="action", required=True)
    apply = actions.add_parser("apply", help="atomically apply one source/1 event")
    apply.add_argument("manifest", type=Path)
    apply.add_argument("--objects", type=Path, help="object directory (default next to manifest)")
    status = actions.add_parser("status", help="read current source metadata")
    status.add_argument("source_id")
    status.add_argument("doc_id")
    ingest = commands.add_parser("ingest", help="apply and index a source/1 event atomically")
    ingest.add_argument("manifest", type=Path)
    ingest.add_argument("--objects", type=Path)
    search = commands.add_parser("search", help="search current passages (default FTS5, experimental fixture vectors)")
    search.add_argument("query", help="lexical AND within a passage, continuous Chinese text forms a phrase")
    search.add_argument("--mode", choices=retrieval.SEARCH_MODES, default="lexical",
                        help="lexical (default), auto for symbols and path: filters, literal for substrings, or experimental vectors")
    search.add_argument("--domain")
    search.add_argument("--limit", type=int, default=10)
    resolve = commands.add_parser("resolve", help="verify one versioned evidence reference")
    resolve.add_argument("ref")
    resolve.add_argument("--domain")
    read = commands.add_parser("read", help="page through the referenced revision")
    read.add_argument("ref")
    read.add_argument("--domain")
    read.add_argument("--offset", type=int, default=0, help="passage index from document start (default 0)")
    read.add_argument("--limit", type=int, default=5, help="passages per page, 1-20 (default 5)")
    commands.add_parser("describe", help="describe the read interface")
    commands.add_parser("explore", help="probe unsupported graph traversal")
    bridge = commands.add_parser("bridge", help="stdio adapter for a verified host")
    bridge.add_argument("channel")
    bridge.add_argument("binding")
    from .user_service import ACTIONS, DEFAULT_LIMIT
    service = commands.add_parser("service", help="control the current user's local reader broker")
    service.add_argument("action", choices=ACTIONS)
    service.add_argument("--capacity", type=int, help="maximum simultaneous sessions at installation (1–256)")
    broker = commands.add_parser("broker", help="serve verified local hosts until interrupted")
    broker.add_argument("--capacity", type=int, default=DEFAULT_LIMIT)
    broker.add_argument("--library-id", help=argparse.SUPPRESS)
    commands.add_parser("gui", help="configure parsers, clients and permissions")
    mcp = commands.add_parser("mcp", help="run an MCP tools server on stdio")
    mcp.add_argument("--calls", action="store_true", help="trace static Python calls in reader sources")
    mcp.add_argument("--continuous", action="store_true", help="enable normalized reading and text anchors")
    mcp.add_argument("--discovery", action="store_true", help="offer discovery/1 to reader grants")
    mcp.add_argument("--graph", action="store_true", help="offer evidence_paths to an opted-in reader")
    mcp.add_argument("--retrieval", action="store_true", help="offer batch BM25 and optional local vectors")
    mcp.add_argument("--bge-dir", type=Path, help="pinned local English BGE model for batch retrieval")
    mcp.add_argument("--sync-budget", type=int, default=0, help="permit local vector updates up to N inputs per call")
    mcp.add_argument("--pair", help="launch a remembered local reader by binding ID")
    mcp.add_argument("--profile", help="local grant ID from agent setup or gui")
    serve = commands.add_parser("serve", help="serve JSON on IPv4 loopback only")
    serve.add_argument("--port", type=int, default=8765)
    return cli


def run(args):
    home = args.home or Path(os.environ.get("WARPBEAM_HOME") or ".warpbeam")
    if args.command == "agent":
        from . import agent_setup
        result = agent_setup.dispatch(home,args)
        if getattr(args, "enable_service", False) and "error" in result["service"]:
            return result, 3
        return result, 3 if args.action=="health" and not result["ok"] else 0
    if args.command == "history":
        from . import history
        result = history.dispatch(home, args)
        return result, 5 if result.get("status") == "needs_review" else 0
    if args.command == "vault":
        from . import vault
        return vault.dispatch(home,args), 0
    if args.command == "parser-config":
        from . import parse_usage
        return parse_usage.configure_parser(home, args), 0
    if args.command == "quota":
        from . import parse_usage
        return parse_usage.dispatch(home, args), 0
    if args.command == "enable-graph":
        from .graph_view import enable
        enable(home, args.id)
        return {"enabled": True}, 0
    if args.command == "import":
        result = intake.dispatch(home, args)
        failed = args.action == "publish" and result["failed"]
        return result, 2 if failed else 0
    if args.command == "review-report":
        from .suggestions import report
        return report(home, args.grant_id, args.baseline), 0
    if args.command == "local":
        from . import inplace
        if args.action == "status":
            return inplace.status(home, args.domain, args.doc), 0
        if args.action == "bind":
            return inplace.bind(home, args.domain, args.doc, args.revision, args.root, args.relative,
                                media_type=args.media_type), 0
        return inplace.withdraw(home, args.domain, args.doc, args.revision), 0
    if args.command == "access":
        if args.action == "grant":
            return access.grant(home, args.agent, args.domain, args.role, args.direct, args.ttl, args.doc, suggest=args.suggest,
                                in_place=args.in_place, object_mib=args.object_mib,
                                memory=args.memory, memory_write=args.memory_write), 0
        if args.action == "list":
            return access.listings(home), 0
        if args.action in ("history", "pending", "audit"):
            return getattr(access, args.action)(home), 0
        if args.action in ("revoke", "inspect"):
            return getattr(access, args.action)(home, args.id), 0
        return access.decide(home, args.id, args.action == "approve"), 0
    if args.command == "doctor":
        result = doctor(home)
        return result, 0 if result["ok"] else 3
    if args.command in ("audit-evidence", "audit-report", "edition", "review-suggestion", "pack-asset", "audit-asset"):
        from . import audit, report as reports
        check = reports.check if args.command == "audit-report" else audit.check
        from .service import MAX_FRAME, decode
        raw = sys.stdin.buffer.read(MAX_FRAME + 1)
        if len(raw) > MAX_FRAME:
            raise SourceError("invalid_arguments")
        try:
            request = decode(raw)
        except (ValueError, RecursionError):
            raise SourceError("invalid_arguments") from None
        if args.command in ("pack-asset", "audit-asset"):
            from . import assets
            result = assets.run(home, os.environ.get("WARPBEAM_TOKEN"), args.command.replace("-", "_"), request)
            return result, 5 if result.get("issues") else 0
        if args.command == "review-suggestion":
            from .suggestions import review
            if not isinstance(request, dict):
                raise SourceError("invalid_arguments")
            try:
                return review(home, request), 0
            except (KeyError, TypeError, sqlite3.ProgrammingError):
                raise SourceError("invalid_arguments") from None
        if args.command == "edition":
            from . import editions
            result = editions.run(home, args.action, request, os.environ.get("WARPBEAM_TOKEN"))
            return result, 5 if result.get("review") else 0
        report = check(home, os.environ.get("WARPBEAM_TOKEN"), request)
        return report, 5 if report["issues"] else 0
    if args.command == "demo":
        if args.editions:
            from .edition_demo import run as demonstrate
            return demonstrate(), 0
        if args.report:
            from .report_demo import run as replay
            return replay(), 0
        if args.falsification:
            from .lab_demo import falsification
            return falsification(), 0
        if args.export is not None:
            return benchmark.export_examples(args.export), 0
        if args.walkthrough:
            return benchmark.walkthrough(), 0
        return benchmark.demo(home), 0
    if args.command == "evaluate":
        return (benchmark.compare() if args.mode == "all" else benchmark.evaluate(args.mode)), 0
    if args.command in OPERATIONS:
        fields = OPERATIONS[args.command][1]
        params = {k: getattr(args, k) for k in fields if getattr(args, k) is not None}
        body, _, code = Service(home, args.trace).call(args.command, params)
        return body, code
    if args.command == "bridge":
        from .host_broker import bridge
        try:
            bridge(args.channel, args.binding)
        except (OSError, EOFError, SourceError):
            print("WarpBeam: verified host unavailable", file=sys.stderr)
            return None, 6
        return None, 0
    if args.command == "service":
        from .user_service import manage
        return manage(home, args.action, args.capacity), 0
    if args.command == "broker":
        from .host_broker import Broker, channel
        from .user_service import limit
        if args.library_id and (args.library_id != channel(home)
                                or not (home/"sources.sqlite").is_file()
                                or (home/"sources.sqlite").is_symlink()):
            raise SourceError("service_conflict")
        broker = Broker(home, limit(args.capacity)).start()
        try:
            broker.closed.wait()
            raise SourceError("service_listener_failed")
        except KeyboardInterrupt:
            pass
        finally:
            broker.close()
        return None, 0
    if args.command == "gui":
        from .panel import launch
        launch(home.resolve())
        return None, 0
    if args.command == "mcp":
        from .mcp import serve
        from .clients import load_grant
        if args.pair is not None:
            if any((args.profile is not None, args.retrieval, args.bge_dir, args.sync_budget,
                    args.discovery, args.graph, args.continuous, args.calls)):
                raise SourceError("invalid_arguments")
            from .pairing import Reader
            reader = Reader(home, args.pair)
            try:
                serve(Service(home, args.trace, pool=True), reader.token, paired=reader)
            finally:
                reader.close()
            return None, 0
        reader_profile = False
        if args.profile is not None:
            token, grant = load_grant(home, args.profile)
            reader_profile = grant["role"] == "reader"
        else:
            token = os.environ.get("WARPBEAM_TOKEN")
        from .maintenance import active
        manager = args.profile if args.profile and active(home,args.profile) else None
        from .retrieval_tools import Retrieval
        if (args.bge_dir and not args.retrieval or args.sync_budget and not args.bge_dir
                or not 0 <= args.sync_budget <= 60000):
            raise SourceError("invalid_arguments")
        retrieval = None
        if args.retrieval:
            provider = None
            if args.bge_dir:
                try:
                    from .local_bge import BGE
                    provider = BGE(args.bge_dir)
                except (ImportError, OSError, ValueError, RuntimeError):
                    print("Local BGE unavailable. Batch BM25 remains enabled.", file=sys.stderr)
            retrieval = Retrieval(home, token, provider, sync_budget=args.sync_budget,
                                  unavailable=bool(args.bge_dir and provider is None))
        try:
            serve(Service(home, args.trace, pool=True), token, discovery=args.discovery, graph=args.graph,
                  manager=manager, retrieval=retrieval, reader_profile=reader_profile, continuous=args.continuous,
                  calls=args.calls)
        finally:
            if retrieval:
                retrieval.close()
        return None, 0
    if args.command == "serve":
        from .api import server
        if not 0 <= args.port <= 65535:
            raise SourceError("invalid_port")
        with Service(home, args.trace, pool=True) as svc, server(svc, args.port) as http:
            print(json.dumps({"host": "127.0.0.1", "port": http.server_port}), flush=True)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass
        return None, 0
    store = SourceStore(home)
    if args.command == "source" and args.action == "status":
        return store.status(args.source_id, args.doc_id), 0
    event = Event.load(args.manifest)
    apply = store.ingest if args.command == "ingest" else store.apply
    result = apply(event, args.objects or args.manifest.parent / "objects")
    return {"schema": "apply/1", "status": result, "revision": event.revision}, 0


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result, code = run(args)
    except SourceError as exc:
        error = str(exc)
        result = {"error": error}
        code = {"index_mismatch": 3, "vector_budget": 3, "invalid_vectors": 3,
                "vector_timeout": 3, "pdf_unavailable": 3, "missing": 4,
                "stale": 5, "conflict": 5, "denied": 6}.get(error, 2)
    except BrokenPipeError:
        return 0
    except (OSError, sqlite3.Error):
        result, code = {"error": "storage_error"}, 3
    if result is not None:
        utf8 = (sys.stdout.encoding or "").lower().replace("-", "") == "utf8"
        print(json.dumps(result, sort_keys=True, ensure_ascii=not utf8,
                         indent=2 if args.pretty else None))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
