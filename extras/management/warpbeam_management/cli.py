"""Local, trusted owner CLI. No MCP, shell execution, or token command arguments."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from warpbeam import WarpBeamError, assets
from warpbeam.contracts import SourceError

from .catalog import CAPABILITIES, ROLES, Catalog, CatalogError, Target
from .history import acknowledge, pending, sync_page
from .impact import record_use, review_output
from .observe import observe


def parser():
    cli = argparse.ArgumentParser(prog="warpbeam-management")
    cli.add_argument("--catalog", type=Path, required=True)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    register = commands.add_parser("register")
    register.add_argument("source")
    register.add_argument("--host", required=True)
    register.add_argument("--role", choices=sorted(ROLES), required=True)
    register.add_argument("--kind", choices=sorted(CAPABILITIES), required=True)
    register.add_argument("--scope", required=True)
    register.add_argument("--capability", action="append", required=True)
    for name in ("describe", "freeze", "claim", "check", "observe", "record", "review",
                 "affected", "sync", "pending", "ack"):
        sub = commands.add_parser(name)
        sub.add_argument("binding")
        if name in {"claim", "check", "observe", "record", "review", "sync"}:
            sub.add_argument("--path", type=Path, required=True)
            sub.add_argument("--instance", required=True)
        if name == "ack":
            sub.add_argument("--run", required=True)
            sub.add_argument("--change", type=int, required=True)
        if name == "claim":
            sub.add_argument("--alias")
        if name == "affected":
            sub.add_argument("--doc")
            sub.add_argument("--revision", type=int)
            sub.add_argument("--extraction")
            sub.add_argument("--transform")
        if name in {"record", "review"}:
            sub.add_argument("--asset", type=Path, required=True)
            sub.add_argument("--run", required=True)
            sub.add_argument("--transform", required=True)
            sub.add_argument("--rule", action="append", metavar="DOC=REV", required=True)
    return cli


def dispatch(args):
    op = args.command
    if op == "init":
        Catalog.create(args.catalog)
        return {"status": "created"}
    catalog = Catalog(args.catalog)
    if op == "register":
        return catalog.register(args.source, host=args.host, role=args.role, kind=args.kind,
                                scope=args.scope, capabilities=args.capability)
    key = args.binding
    if op == "describe":
        return catalog.describe(key)
    if op == "freeze":
        catalog.freeze(key)
        return catalog.describe(key)
    if op == "affected":
        return catalog.affected(key, doc=args.doc, revision=args.revision,
                                extraction=args.extraction, transform=args.transform)
    if op == "ack":
        return acknowledge(catalog, key, args.run, args.change)
    if op == "pending":
        return pending(catalog, key)
    target = Target(args.path, args.instance)
    if op == "claim":
        return catalog.claim(key, target, alias=args.alias)
    if op == "check":
        return catalog.recheck(key, target)
    if op == "observe":
        return observe(catalog, key, target)
    if op == "sync":
        return sync_page(catalog, key, target)
    rules = {}
    for pair in args.rule:
        name, sep, value = pair.partition("=")
        if not sep or name in rules:
            raise CatalogError("invalid_rule")
        rules[name] = value
    with args.asset.open("rb") as source:
        asset = assets.loads(source.read(assets.LIMIT + 1))
    action = record_use if op == "record" else review_output
    return action(catalog, key, target, os.environ.get("WARPBEAM_TOKEN", ""), args.run,
                  asset, transform=args.transform, extractions=rules)


def main():
    args = parser().parse_args()
    try:
        result = dispatch(args)
    except (OSError, ValueError, sqlite3.Error, WarpBeamError) as exc:
        if args.command == "review":
            result = {"status": "unavailable"}
        else:
            code = str(exc) if isinstance(exc, (CatalogError, SourceError)) else "unavailable"
            result = {"error": code}
    print(json.dumps(result, ensure_ascii=True))
    if isinstance(result, dict):
        if result.get("status") == "unavailable" or "error" in result:
            return 2
        if (result.get("status") == "needs_review" or result.get("reason")
                or result.get("coverage") == "unknown"):
            return 5
    return 0


if __name__ == "__main__":
    sys.exit(main())
