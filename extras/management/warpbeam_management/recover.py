"""Local owner entry point for recovery. Never exposed to readers or MCP."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from warpbeam import WarpBeamError
from warpbeam.contracts import unique_keys

from .catalog import Catalog, CatalogError, Target
from .drill import drill
from .recovery import Component, MissingRequired, batch_status, build, require, verify
from .restic import Restic


def _read(path):
    with path.open("rb") as file:
        data = file.read(262145)
    require(len(data) <= 262144, "input_too_large")
    return json.loads(data, object_pairs_hook=unique_keys)


def run(args):
    if args.action == "build":
        spec = _read(args.plan)
        components = {k: Component(**row) for k, row in spec["components"].items()}
        return build(Catalog(args.catalog), args.binding, Target(args.home, args.instance),
                     args.bundle, components, watermark=spec["watermark"], batch=spec.get("batch"))
    if args.action == "verify":
        meta, rebuild = verify(args.bundle, args.pin)
        return dict(operation=meta["operation"], rebuild_required=len(rebuild),
                    batch_status=batch_status(meta), rebuild=rebuild,
                    state="rebuild_required" if rebuild else "components_verified")
    if args.action == "drill":
        head = None
        if args.head:
            require(not args.head.resolve().is_relative_to(args.bundle.resolve()), "independent_head_required")
            def head():
                with args.head.open(encoding="ascii") as file:
                    return file.read(128).strip()
        return drill(args.bundle, args.pin, decisions=args.decisions, head=head,
                     old_token=os.environ.get("WARPBEAM_DRILL_OLD_TOKEN"))
    repo = Restic(args.restic, args.repo, args.password_file)
    if args.action == "store":
        return repo.store(args.bundle, args.pin, args.journal)
    if args.action == "lookup":
        return {"candidate": repo.lookup(args.operation)}
    if args.action == "fetch":
        repo.fetch(_read(args.receipt), args.destination)
        return {"state": "fetched"}
    repo.check()
    return {"state": "repository_checked"}


def main():
    parser = argparse.ArgumentParser(prog="warpbeam-recovery")
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("build", "verify", "store", "lookup", "check-repo", "fetch", "drill"):
        sub = commands.add_parser(name)
        if name in ("build", "verify", "store", "drill"):
            sub.add_argument("--bundle", required=True, type=Path)
        if name in ("verify", "store", "drill"):
            sub.add_argument("--pin", required=True)
        if name in ("store", "lookup", "check-repo", "fetch"):
            for flag in ("--restic", "--repo", "--password-file"):
                sub.add_argument(flag, required=True, type=Path)
        if name == "build":
            for flag in ("--catalog", "--home", "--plan"):
                sub.add_argument(flag, required=True, type=Path)
            sub.add_argument("--instance", required=True)
            sub.add_argument("--binding", required=True)
        if name == "store":
            sub.add_argument("--journal", required=True, type=Path)
        if name == "lookup":
            sub.add_argument("--operation", required=True)
        if name == "fetch":
            sub.add_argument("--receipt", required=True, type=Path)
            sub.add_argument("--destination", required=True, type=Path)
        if name == "drill":
            sub.add_argument("--decisions", type=Path)
            sub.add_argument("--head", type=Path)
    args = parser.parse_args()
    try:
        result = run(args)
    except MissingRequired as exc:
        print(json.dumps({"error": "missing_required", "missing": exc.names}))
        return 2
    except (OSError, RecursionError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, WarpBeamError) as exc:
        print(json.dumps({"error": str(exc) if isinstance(exc, CatalogError) else "unavailable"}))
        return 2
    print(json.dumps(result))
    return 5 if result.get("state") in ("quarantined", "rebuild_required") else 0


if __name__ == "__main__":
    sys.exit(main())
