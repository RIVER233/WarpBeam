"""Owner-only comparison of a delivered knowledge record with current evidence."""
import hashlib
from pathlib import Path

from . import assets, graph, ranges, source_history, vault
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .service import MAX_FRAME
from .store import SourceStore


def _audit(home, asset, note):
    if any("object" in item for item in asset["items"]):
        raise SourceError("external_object_requires_host")
    domain = ranges.source_pin(asset["items"][0]).domain
    reader = dict(role="reader", domain=domain, documents=None)
    with SourceStore(home, readonly=True).connect() as db:
        db.execute("BEGIN")
        view = graph._Snapshot(db)
        audit = assets.check_hosted(view, reader, asset)
        links = {}
        if note and db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_notes'").fetchone():
            for key, version in db.execute("SELECT link,version FROM graph_notes WHERE note=?", (note,)):
                item = graph._inspect(view, key)
                if Reference.parse(item["source"]).domain != domain:
                    raise SourceError("denied")
                links[key] = dict(pinned=version, latest=len(item["reviews"]),
                                  decision=item["decision"], evidence=item["status"])
    return dict(audit=audit, links=links)


def delivery(snapshot, asset, *, note=None, home=None, pin=None):
    """Bind a verified vault, sealed asset and optional registered note. No quotes in results."""
    if note is not None:
        identity(note)
    link = assets.link(asset)
    vault.verify(snapshot)
    manifest = vault.digest(snapshot / "manifest.json")
    digest = hashlib.sha256(f"delivery/1:{manifest}:{link['sha256']}:{note or ''}".encode()).hexdigest()
    if home is not None and pin != digest:
        raise SourceError("delivery_mismatch")
    prior = _audit(snapshot, asset, note)
    if prior["audit"]["issues"] or (note and not prior["links"]) or any(
            row["pinned"] != row["latest"] or row["decision"] != "accepted" or row["evidence"] != "anchored"
            for row in prior["links"].values()):
        raise SourceError("unresolved_delivery")
    result = dict(schema="delivery/1", pin=digest, record=link, note=note, delivered=prior)
    if home is not None:
        current = _audit(home, asset, note)
        result.update(current=current, status="needs_review" if current["audit"]["issues"]
                      or current["links"] != prior["links"] else "current")
    return result


def configure(commands):
    cli = commands.add_parser("history", help="owner-only delivery review and managed source recovery")
    actions = cli.add_subparsers(dest="action", required=True)
    enable = actions.add_parser("enable", help="retain managed revisions including PDF and withdrawn bytes")
    enable.add_argument("--domain", required=True)
    log = actions.add_parser("log", help="inspect up to 50 publication receipts after a position")
    log.add_argument("--domain", required=True)
    log.add_argument("--after", type=int, default=0)
    forget = actions.add_parser("forget", help="stop retention and remove this local journal")
    forget.add_argument("--domain", required=True)
    forget.add_argument("--stream", required=True)
    export = actions.add_parser("export", help="write changes since a trusted vault snapshot")
    export.add_argument("--domain", required=True)
    export.add_argument("snapshot", type=Path)
    export.add_argument("folder", type=Path)
    replay = actions.add_parser("replay", help="recover managed sources alone into a new, paused library")
    replay.add_argument("snapshot", type=Path)
    replay.add_argument("folder", type=Path)
    replay.add_argument("--sha256", required=True)
    replay.add_argument("--until", type=int)
    for action in ("pin", "review"):
        cmd = actions.add_parser(action)
        cmd.add_argument("snapshot", type=Path)
        cmd.add_argument("asset", type=Path)
        cmd.add_argument("--note")
        if action == "review":
            cmd.add_argument("--pin", required=True)


def dispatch(home, args):
    if args.action == "enable":
        return source_history.enable(home, args.domain)
    if args.action == "log":
        return source_history.log(home, args.domain, args.after)
    if args.action == "forget":
        return source_history.forget(home, args.domain, args.stream)
    if args.action == "export":
        return source_history.export(home, args.domain, args.snapshot, args.folder)
    if args.action == "replay":
        return source_history.replay(args.snapshot, args.folder, home, args.sha256, until=args.until)
    with args.asset.open("rb") as stream:
        asset = assets.loads(stream.read(MAX_FRAME + 1))
    if args.action == "pin":
        return delivery(args.snapshot, asset, note=args.note)
    return delivery(args.snapshot, asset, note=args.note, home=home, pin=args.pin)
