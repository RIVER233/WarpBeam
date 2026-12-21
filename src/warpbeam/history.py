"""Owner-only comparison of a delivered knowledge record with current evidence."""
import hashlib
from pathlib import Path

from . import assets, graph, vault
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .service import MAX_FRAME
from .store import SourceStore


def _audit(home, asset, note):
    if any("object" in item for item in asset["items"]):
        raise SourceError("external_object_requires_host")
    domain = Reference.parse(asset["items"][0]["ref"]).domain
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
    for action in ("pin", "review"):
        cmd = actions.add_parser(action)
        cmd.add_argument("snapshot", type=Path)
        cmd.add_argument("asset", type=Path)
        cmd.add_argument("--note")
        if action == "review":
            cmd.add_argument("--pin", required=True)


def dispatch(home, args):
    with args.asset.open("rb") as stream:
        asset = assets.loads(stream.read(MAX_FRAME + 1))
    if args.action == "pin":
        return delivery(args.snapshot, asset, note=args.note)
    return delivery(args.snapshot, asset, note=args.note, home=home, pin=args.pin)
