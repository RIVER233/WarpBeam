"""Optional local library maintenance on the existing authenticated MCP connection."""
import json
import re
import secrets
from pathlib import Path

from . import access, clients, intake, intake_queue, parse_usage, publication, vault
from .contracts import SourceError
from .store import SourceStore


def tool(name, description, props=None, required=(), read=False):
    return dict(name=name, description=description,
                inputSchema=dict(type="object",properties=props or {},required=list(required),
                                 additionalProperties=False),
                annotations=dict(readOnlyHint=read,openWorldHint=False))


TEXT = {"type":"string"}
CONFIRM = {"type":"boolean","const":True}
NUMBER = {"type":"integer","minimum":0}
SELECTION = dict(type="array", minItems=1, maxItems=50, items=dict(
    type="object", additionalProperties=False, required=["file", "doc", "sha256", "state", "bytes"],
    properties=dict(file=TEXT, doc=TEXT, sha256=TEXT, bytes=NUMBER,
                    state=dict(type="string", enum=["new", "changed", "moved"]))))
TOOLS = {t["name"]:t for t in [
    tool("library_health","Check stored source and cache digests, SQLite integrity and the latest local snapshot.",read=True),
    tool("library_status","Library totals, local MinerU usage and limits, cache and snapshot IDs.",read=True),
    tool("library_scan","Read-only preview of the entire bound folder (.pdf, .md, .markdown, .txt, excluding dot paths). "
         "Use one inbox per domain. Page items and missing with the same offset, 50 each. Missing never implies withdrawal.",
         dict(offset=NUMBER),read=True),
    tool("library_sync","Preview first with library_scan. stage=true queues changes and records moves immediately. "
         "By default this affects the entire bound folder. Offset only pages the reply. "
         "For a batch pass selection with 1-50 exact new/changed/moved scan rows, stage=true, no offset, "
         "at most 128 MiB. Still reads the whole folder. Only selected rows are staged and returned. "
         "If multiple paths match one document its stored path stays unchanged. Hold ambiguous or unreadable files. "
         "Review hashes, status, reasons, warnings and impact. PDF quality gives covered/count and up to 10 OCR pages. "
         "Only ready items can be approved. Missing files stay in the library.",
         dict(stage={"type":"boolean"},offset=NUMBER,selection=SELECTION)),
    tool("library_publish","Publish only the approved ID and plan. On conflict, rescan and review again.",
         dict(id=TEXT,plan=TEXT,confirm=CONFIRM),("id","plan","confirm")),
    tool("library_backup","Create a full local snapshot in the authorized backup directory. Includes all domains."),
    tool("library_verify","Check integrity of a local snapshot.",dict(snapshot=TEXT),("snapshot",),True),
    tool("library_restore","Restore a verified snapshot to a NEW sibling library. Never replace the active library.",
         dict(snapshot=TEXT,confirm=CONFIRM),("snapshot","confirm")),
    tool("library_limit","Set or lower local MinerU limits. No uploads. Raising an existing limit requires the owner CLI.",
         dict(jobs=NUMBER,pages=NUMBER,confirm=CONFIRM),("jobs","pages","confirm")),
]}


def policy(home,key):
    return clients.secret(home,key).with_suffix(".maintenance")


IMPORT_TOOLS = ("library_scan", "library_sync", "library_publish")


def intake_policy(home,key):
    return clients.secret(home,key).with_suffix(".intake")


def active(home,key):
    return policy(home,key).is_file() or intake_policy(home,key).is_file()


def import_root(home,folder):
    if not folder:
        raise SourceError("invalid_roots")
    root=Path(folder).resolve()
    if not root.is_dir() or root.is_relative_to(home.resolve()) or home.resolve().is_relative_to(root):
        raise SourceError("invalid_roots")
    return root


def roots(home,folder,backups):
    if not folder or not backups:
        raise SourceError("invalid_roots")
    locations=[home.resolve(),Path(folder).resolve(),Path(backups).resolve()]
    for i,path in enumerate(locations):
        if not path.is_dir() or any(path.is_relative_to(p) or p.is_relative_to(path) for p in locations[:i]):
            raise SourceError("invalid_roots")
    return locations[1:]


def enable(home,key,folder,backups):
    paths=roots(home,folder,backups)
    with policy(home,key).open("x",encoding="utf8") as f:
        json.dump([str(p) for p in paths],f)


def authorize(home,token,key):
    with SourceStore(home,readonly=True).connect() as db:
        grant=access.authorize(db,token)
    limited=intake_policy(home,key).is_file()
    file=intake_policy(home,key) if limited else policy(home,key)
    if (grant["id"]!=key or grant["role"]!="reader" or grant["documents"] is not None
            or file.parent.is_symlink() or file.is_symlink() or not file.is_file()):
        raise SourceError("denied")
    saved=json.loads(file.read_text(encoding="utf8"))
    if limited:
        if not isinstance(saved,str) or str(import_root(home,saved))!=saved:
            raise SourceError("invalid_roots")
        return grant["domain"],Path(saved),None
    if not isinstance(saved,list) or len(saved)!=2 or not all(isinstance(p,str) for p in saved):
        raise SourceError("invalid_roots")
    folder,backups=roots(home,*saved)
    if [str(folder),str(backups)]!=saved:
        raise SourceError("invalid_roots")
    return grant["domain"],folder,backups


def _publish(home,domain,folder,args):
    with intake_queue.queue(home) as db:
        row=intake_queue._item(db,args["id"])
        report=json.loads(row["report"])
        if (row["state"] in ("approved","published") and row["plan"]==args["plan"]
                and report["domain"]==domain and report["operation"] in ("create","update")):
            with SourceStore(home,readonly=True).connect() as src:
                prior=publication._receipt(src,args["id"],args["plan"])
            if prior:
                if row["state"]=="approved":
                    intake_queue._event(db,args["id"],"published")
                    db.execute("UPDATE candidates SET body=NULL,path=NULL,metadata=NULL WHERE id=?",(args["id"],))
                return prior
        if (report["domain"]!=domain or report["operation"] not in ("create","update")
                or row["plan"]!=args["plan"] or not row["path"] or row["state"] not in ("pending","approved")):
            raise SourceError("conflict")
        path=Path(row["path"])
        if not path.resolve().is_relative_to(folder) or path.is_symlink():
            raise SourceError("denied")
        if intake.sha(intake.read_file(path))!=report["sha256"]:
            raise SourceError("attachment_changed")
    if row["state"]=="pending":
        intake_queue.decide(home,args["id"],"approve",args["plan"])
    return publication.publish(home,args["id"])


def call(home,token,key,name,args):
    domain,folder,backups=authorize(home,token,key)
    if backups is None and name not in IMPORT_TOOLS:
        raise SourceError("denied")
    from . import delegation
    spec=TOOLS.get(name) or delegation.tools(home,key).get(name)
    if not spec:
        raise SourceError("denied")
    schema=spec["inputSchema"]
    props=schema["properties"]
    if (not isinstance(args,dict) or set(args)-props.keys() or set(schema["required"])-args.keys()
            or any(type(v) is not {"boolean":bool,"string":str,"integer":int,"array":list}[props[k]["type"]]
                   for k,v in args.items()) or any(type(v) is int and v<0 for v in args.values())):
        raise SourceError("invalid_arguments")
    if "confirm" in props and args["confirm"] is not True:
        raise SourceError("confirmation_required")
    if name not in TOOLS:
        return delegation.dispatch(home,token,key,domain,name,args)
    if name=="library_health":
        from .lifecycle import health
        return health(home,backups)
    if name=="library_status":
        ids=[p.name for p in sorted((p for p in backups.iterdir()
              if re.fullmatch(r"snapshot-[0-9a-f]{32}",p.name) and p.is_dir() and not p.is_symlink()),
              key=lambda p:p.stat().st_mtime_ns)]
        return dict(domain=domain,usage=parse_usage.inventory(home,"mineru"),snapshots=ids[-100:],count=len(ids))
    if name in ("library_scan","library_sync"):
        stage=name=="library_sync" and args.get("stage",False)
        if "selection" in args and (not stage or "offset" in args):
            raise SourceError("invalid_arguments")
        result=vault.sync(home,domain,folder,stage,selection=args.get("selection"))
        start=args.get("offset",0)
        return dict(items=result["items"][start:start+50],total=len(result["items"]),
                    missing=result["missing"][start:start+50],missing_count=len(result["missing"]))
    if name=="library_publish":
        return _publish(home,domain,folder,args)
    if name=="library_limit":
        return parse_usage.set_limits(home,"mineru",args["jobs"],args["pages"],lower_only=True)
    if name=="library_backup":
        sid="snapshot-"+secrets.token_hex(16)
        return dict(snapshot=sid,**vault.transfer(home,"backup",backups/sid))
    sid=args["snapshot"]
    if not re.fullmatch(r"snapshot-[0-9a-f]{32}",sid) or (backups/sid).is_symlink():
        raise SourceError("invalid_snapshot")
    if name=="library_verify":
        return vault.verify(backups/sid)
    target="restored-"+secrets.token_hex(16)
    return dict(directory=target,active_library_changed=False,
                **vault.transfer(backups/target,"restore",backups/sid))
