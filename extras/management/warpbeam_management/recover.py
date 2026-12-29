"""Local owner entry point for recovery. Never exposed to readers or MCP."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from warpbeam import WarpBeamError

from .authority import advance
from .catalog import Catalog, CatalogError, Target, read_plan, require
from .drill import drill, rescue
from .notebooks import export_notebook
from .recovery import Component, MissingRequired, batch_status, build, verify
from .restic import Restic


def _read(path):
    return read_plan(path, 262144, "input_too_large")


def _head(path):
    with path.open(encoding="ascii") as file:
        data = file.read(129)
    require(len(data) <= 128, "invalid_head")
    return data.strip()


def run(args):
    if args.action == "notebook":
        return export_notebook(Catalog(args.catalog), args.binding, Target(args.home, args.instance),
                               args.bundle, args.pin, args.scope_pin)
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
    if args.action == "advance":
        return advance(args.authority, args.decisions, _head(args.head),
                       initialize=args.initialize)
    if args.action in ("drill", "rescue"):
        if args.head and args.action == "drill":
            require(not args.head.resolve().is_relative_to(args.bundle.resolve()), "independent_head_required")
        head = (lambda: _head(args.head)) if args.head else None
        options = dict(decisions=args.decisions, head=head, authority=args.authority,
                       rebuild_fts=args.rebuild_fts, old_token=os.environ.get("WARPBEAM_DRILL_OLD_TOKEN"))
        if args.action == "rescue":
            repo = Restic(args.restic, args.repo, args.password_file)
            return rescue(repo, _read(args.receipt), **options)
        return drill(args.bundle, args.pin, **options)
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
    for name in ("build", "notebook", "verify", "store", "lookup", "check-repo", "fetch", "drill", "advance", "rescue"):
        sub = commands.add_parser(name)
        if name in ("build", "notebook", "verify", "store", "drill"):
            sub.add_argument("--bundle", required=True, type=Path)
        if name in ("notebook", "verify", "store", "drill"):
            sub.add_argument("--pin", required=True)
        if name in ("store", "lookup", "check-repo", "fetch", "rescue"):
            for flag in ("--restic", "--repo", "--password-file"):
                sub.add_argument(flag, required=True, type=Path)
        if name in ("build", "notebook"):
            for flag in ("--catalog", "--home"):
                sub.add_argument(flag, required=True, type=Path)
            sub.add_argument("--instance", required=True)
            sub.add_argument("--binding", required=True)
            if name == "build":
                sub.add_argument("--plan", required=True, type=Path)
            else:
                sub.add_argument("--scope-pin", required=True)
        if name == "store":
            sub.add_argument("--journal", required=True, type=Path)
        if name == "lookup":
            sub.add_argument("--operation", required=True)
        if name in ("fetch", "rescue"):
            sub.add_argument("--receipt", required=True, type=Path)
        if name == "fetch":
            sub.add_argument("--destination", required=True, type=Path)
        if name in ("advance", "drill", "rescue"):
            for flag in ("--authority", "--decisions", "--head"):
                sub.add_argument(flag, required=name == "advance", type=Path)
            if name == "advance":
                sub.add_argument("--initialize", action="store_true")
            else:
                sub.add_argument("--rebuild-fts", action="store_true")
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
