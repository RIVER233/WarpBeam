"""Local owner commands for harnesses with command execution. No bearer in stdout."""
from contextlib import closing
import sqlite3

from . import access, clients, graph_view, maintenance, memory, ranges
from .contracts import SourceError
from .store import SourceStore
from .launch import LaunchOptions


def configure(commands):
    root = commands.add_parser("agent", help="local deployment guide and verified reader launches")
    actions = root.add_subparsers(dest="action", required=True)
    from . import pairing
    pairing.configure(actions)
    guide = actions.add_parser("guide", help="show the full owner guide or a short topic without opening a library")
    guide.add_argument("topic", nargs="?", choices=("start", "inventory", "ingest", "findings", "recovery"))
    capabilities = actions.add_parser("capabilities", help="probe a fixed profile and explain available workflows")
    capabilities.add_argument("id", metavar="PROFILE")
    capabilities.add_argument("--workflow", choices=tuple(_WORKFLOWS), help="show only the selected workflow")
    new = actions.add_parser("connect", help="issue and test a local MCP profile")
    memory.options(new)
    new.add_argument("name")
    new.add_argument("--domain", required=True)
    new.add_argument("--doc", action="append")
    new.add_argument("--ttl", type=int, default=3600)
    modes = new.add_mutually_exclusive_group()
    modes.add_argument("--manage-imports", action="store_true", help="only scan, stage and publish in one domain")
    modes.add_argument("--manage-library",action="store_true",help="allow full-library snapshots and managed folder imports")
    new.add_argument("--folder")
    new.add_argument("--backups")
    new.add_argument("--delegate-readers",action="store_true",help="allow one-hop document reader grants")
    setup = actions.add_parser("setup",help="initialize or reuse a local library and verified MCP profile")
    setup.add_argument("name")
    setup.add_argument("--domain",default="papers")
    setup.add_argument("--role",choices=("reader","reviewer","imports","library"),default="reader")
    setup.add_argument("--enable-service", action="store_true",
                       help="start a user login service for verified pairs, independent of this profile")
    setup.add_argument("--restore")
    setup.add_argument("--folder")
    setup.add_argument("--backups")
    setup.add_argument("--codex-config")
    setup.add_argument("--delegate-readers",action="store_true")
    for command in (new, setup):
        command.add_argument("--continuous", action="store_true", help="enable text ranges and durable anchors")
        command.add_argument("--graph", action="store_true", help="include graph and extended evidence tools")
        command.add_argument("--suggest", action="store_true", help="submit quoted findings for review")
    modes.add_argument("--review-findings", action="store_true", help="review findings for the full domain")
    setup.add_argument("--rotate",action="store_true",help="explicitly replace this setup's grant")
    setup.add_argument("--ttl",type=int,default=3600)
    actions.add_parser("health",help="offline database and cache integrity")
    actions.add_parser("prune-profiles",help="remove expired or revoked local profile files").add_argument("--apply",action="store_true")
    for action in ("check", "disconnect", "dsh-patch"):
        actions.add_parser(action).add_argument("id")


def inspect_reader(home, key):
    token = clients.load(home, key)
    with SourceStore(home, readonly=True).connect() as db:
        grant = access.authorize(db, token)
        if grant["role"] != "reader":
            raise SourceError("denied")
        name, expires = db.execute("SELECT agent,expires FROM grants WHERE id=?", (key,)).fetchone()
        options = LaunchOptions.read(db, grant, continuous=clients.continuous_marker(home, key).is_file())
    graph = options.graph
    command = clients.command(home, key, options=options)
    test = clients.probe(home, key, command_override=command)
    required = options.required()
    if maintenance.intake_policy(home,key).is_file():
        required.update(maintenance.IMPORT_TOOLS)
    elif maintenance.policy(home,key).is_file():
        required.update(maintenance.TOOLS)
    if graph:
        from . import findings
        required.update(findings.catalog(home, token))
    if not test["ok"] or not required.issubset(test["tools"]):
        raise SourceError("agent_probe_failed")
    return dict(profile=key, agent=name, domain=grant["domain"], documents=grant["documents"],
                expires=expires, graph=graph, tools=test["tools"], version=test["server_version"],
                server=clients.server_name(key), stdio=dict(command=command[0], args=command[1:]))


def _check(home, key):
    result = inspect_reader(home, key)
    if maintenance.active(home, key):
        from . import vault
        domain, folder, _ = maintenance.authorize(home, clients.load(home, key), key)
        if not vault.inbox_bound(home, domain, folder):
            with SourceStore(home, readonly=True).connect() as db:
                vault.require_empty_domain(db, domain)
    # Setup keeps the server name across rotations. A standalone connect has no binding.
    path = home / "agent-local.sqlite"
    if path.is_symlink():
        raise SourceError("invalid_home")
    if not path.is_file():
        return result
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bindings'").fetchone():
            return result
        row = db.execute("SELECT binding FROM bindings WHERE agent=? AND domain=? AND profile=?",
                         (result["agent"], result["domain"], key)).fetchone()
    if row:
        result["server"] = clients.server_name(row[0])
    return result


# Each workflow needs every listed tool. Profiles can overlap. A role name or
# launch flag alone never establishes what this server actually advertised.
_WORKFLOWS = {
    "read": (("search", "resolve", "read"), "reader"),
    "anchors": (ranges.NAMES, "connect or setup --continuous"),
    "inventory": (("list_documents",), "reader profile"),
    "report": (("audit_report",), "reader profile"),
    "page": (("read_page", "get_resource"), "--graph"),
    "links": (("preview_relations", "evidence_paths"), "--graph"),
    "investigate": (("expand_search", "investigate_evidence"), "--graph"),
    "edition": (("audit_evidence", "compare_edition"), "--graph"),
    "portable": (("pack_asset", "audit_asset"), "MCP --discovery"),
    "batch": (("search_documents", "search_passages"), "MCP --retrieval"),
    "notebook": (memory.NAMES[:2], "connect --memory NAME"),
    "write_notebook": (memory.NAMES[2:], "connect --memory NAME --memory-write"),
    "propose": (("propose_finding",), "setup --suggest or connect --graph --suggest"),
    "review": (("library_findings", "library_review"), "separate trusted reviewer"),
    "imports": (maintenance.IMPORT_TOOLS, "separate trusted imports profile"),
    "backup": (("library_backup", "library_verify"), "trusted library profile (all domains)"),
    "restore": (("library_restore",), "trusted library profile (all domains)"),
    "delegate": (("library_grant_reader", "library_revoke_reader"), "library with --delegate-readers"),
}


def _capabilities(profile, workflow=None):
    available = set(profile["tools"])
    workflows = {}
    for name, (required, hint) in _WORKFLOWS.items():
        if workflow and name != workflow:
            continue
        missing = [tool for tool in required if tool not in available]
        workflows[name] = dict(available=not missing, missing=missing, tools=list(required))
        if missing:
            workflows[name]["ask_owner"] = hint
    return dict(schema="agent-capabilities/1", version=profile["version"], expires=profile["expires"],
                scope="domain" if profile["documents"] is None else "selected_documents",
                tools=profile["tools"] if not workflow else [
                    tool for tool in workflows[workflow]["tools"] if tool in available],
                workflows=workflows,
                guidance="Use tools/list in the target session. Ask the owner before changing access. "
                         "Tool availability never approves a write, review or delegation.")


def disconnect(home, key):
    path = clients.secret(home, key)
    if path.parent.is_symlink() or path.is_symlink():
        raise SourceError("invalid_profile")
    result = access.revoke(home, key)
    maintenance.policy(home,key).unlink(missing_ok=True)
    maintenance.intake_policy(home,key).unlink(missing_ok=True)
    clients.continuous_marker(home, key).unlink(missing_ok=True)
    path.unlink(missing_ok=True)
    return result


def dispatch(home, args, *, via_setup=False):
    if args.action in ("pair", "pairs", "pause", "resume", "unpair", "rescope", "pair-config"):
        from . import pairing
        return pairing.command(home, args)
    if args.action in ("setup","health","prune-profiles"):
        from . import lifecycle
        result = lifecycle.run(home,args)
        if getattr(args, "enable_service", False):
            from .user_service import manage
            try:
                result["service"] = manage(home, "enable")
            except SourceError as exc:
                # Setup has committed. Preserve the profile and report the independent failure.
                result["service"] = {"error": str(exc)}
        return result
    if args.action == "guide":
        guide = dict(schema="agent-guide/1", prefix=["warpbeam","--home","ABSOLUTE_LIBRARY"],
                    setup="agent setup NAME --domain papers --role reader|reviewer|imports|library [--graph] [--continuous] [--restore BACKUP] [--codex-config PATH]",
                    new=["doctor","import manage --domain DOMAIN","quota set --jobs 0 --pages 0"],
                    migrate=["vault verify BACKUP","vault restore BACKUP","quota status"],
                    connection=["access list","agent connect NAME --domain DOMAIN --doc DOC",
                                "agent dsh-patch PROFILE",
                                "agent check PROFILE","agent capabilities PROFILE","agent disconnect PROFILE"],
                    ingest=["vault sync FOLDER --domain DOMAIN","vault sync FOLDER --domain DOMAIN --stage",
                            "import inspect ID","import approve ID --plan PLAN","import publish ID"],
                    findings=["agent setup writer --suggest", "agent setup curator --role reviewer"],
                    management="agent connect NAME --domain DOMAIN --manage-library --folder INBOX --backups BACKUPS",
                    maintenance=["quota status","vault backup NEW_DIRECTORY","vault verify NEW_DIRECTORY"],
                    notes=["Choose new or migrate. Restore requires an absent destination.",
                           "One inbox per domain. Preview with library_scan. Only for approved moves, pass selection and confirm_moves=true or use vault sync --stage --confirm-moves.",
                           "Use the returned stdio command and args. Verify tools/list and an actual read in the client.",
                           "Use setup for a whole domain including future documents. Use connect --doc for selected IDs.",
                           "Both include list_documents and audit_report. Add --graph for graph and extended evidence tools.",
                           "Page list_documents with next_offset as offset, unchanged query and listing_id. "
                           "Stop at null. On snapshot_changed discard partial results and restart.",
                           "Use a profile per client. Check before reuse. Confirm scope before rotating an inactive setup.",
                           "Inspect before approval. Never infer permission to upload, spend or withdraw.",
                           "Owner CLI access is privileged independently of the MCP grant."])
        if not args.topic:
            return guide
        topics = {
            "start": ["doctor", "Choose agent connect NAME --domain DOMAIN --doc DOC for selected documents. "
                      "Use agent setup NAME only for a whole domain including future documents.",
                      "agent check PROFILE", "agent capabilities PROFILE --workflow read",
                      "Inspect tools/list in the target client. Search, resolve and read before citing."],
            "inventory": ["Inspect list_documents inputs. Use the same query and listing_id with next_offset "
                          "as offset until null. Discard partial results on snapshot_changed."],
            "ingest": ["Preview the authorized inbox first. Confirm moves separately. Publish only approved "
                       "ready ID and plan pairs.", *guide["ingest"]],
            "findings": [*guide["findings"], "Check both sources. Use separate writer and reviewer identities."],
            "recovery": [*guide["maintenance"], "Restore only into a new home. Reconcile later withdrawals "
                         "and decisions before granting access."],
        }
        return dict(schema="agent-topic/1", topic=args.topic, prefix=guide["prefix"], steps=topics[args.topic],
                    notice="Owner actions require authorization. Use agent guide for the full command list.")
    if not (home/"sources.sqlite").is_file():
        raise SourceError("missing")
    if args.action=="connect" and args.delegate_readers and not args.manage_library:
        raise SourceError("invalid_grant")
    if args.action == "dsh-patch":
        with SourceStore(home, readonly=True).connect() as db:
            bound = (db.execute("SELECT 1 FROM sqlite_master WHERE name='host_bindings'").fetchone()
                     and db.execute("SELECT 1 FROM host_bindings WHERE id=?", (args.id,)).fetchone())
        if bound:
            from . import pairing
            from argparse import Namespace
            return pairing.command(home, Namespace(action="pair-config", id=args.id, target="DSH"))
        spec = inspect_reader(home,args.id)["stdio"]
        return [dict(insert=[dict(id="warpbeam-stdio",name="@deepseek-ai/dsh-mcp-client",
                                  config=dict(transport="stdio",serverName="warpbeam",failOnStartupError=True,**spec))])]
    if args.action == "check":
        return _check(home, args.id)
    if args.action == "capabilities":
        return _capabilities(_check(home, args.id), args.workflow)
    if args.action == "disconnect":
        return disconnect(home, args.id)
    with SourceStore(home, readonly=True).connect() as db:
        if not db.execute("SELECT 1 FROM heads WHERE source_id=?", (args.domain,)).fetchone():
            from .store import managed
            if not managed(db,args.domain):
                raise SourceError("missing")
        for doc in args.doc or []:
            if not db.execute("SELECT 1 FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
                              (args.domain, doc)).fetchone():
                raise SourceError("missing")
    if ((args.review_findings and (args.doc or args.suggest or not args.graph))
            or (args.suggest and not args.graph)):
        raise SourceError("invalid_grant")
    key = clients.issue(home, args.name, args.domain, "reader", [], args.ttl, args.doc,
                        suggest=args.suggest, memory=getattr(args, "memory", None),
                        memory_write=getattr(args, "memory_write", False))
    try:
        if args.manage_library:
            if args.doc:
                raise SourceError("invalid_grant")
            maintenance.enable(home,key,args.folder,args.backups)
            if args.delegate_readers:
                from . import delegation
                delegation.set_right(home,args.domain,key,True)
        elif args.manage_imports:
            if args.doc or args.backups:
                raise SourceError("invalid_grant")
            folder=maintenance.import_root(home,args.folder)
            import json
            with maintenance.intake_policy(home,key).open("x",encoding="utf8") as f:
                json.dump(str(folder),f)
        elif args.folder or args.backups:
            raise SourceError("invalid_grant")
        if args.review_findings:
            from . import findings
            findings.enable(home, key)
        if args.graph:
            graph_view.enable(home,key)
        if args.continuous:
            clients.continuous_marker(home, key).touch(exist_ok=False)
        result = inspect_reader(home,key)
        if not via_setup and (args.manage_library or args.manage_imports):
            from . import vault
            vault.bind_inbox(home, args.domain, maintenance.import_root(home,args.folder), explicit=True)
        return result
    except Exception:
        disconnect(home,key)
        raise
