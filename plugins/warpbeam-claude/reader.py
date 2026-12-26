"""Start a single pre-existing, read-only graph profile over stdio."""
import os
import re
import sys
from pathlib import Path

def launch():
    raw = os.environ.get("WARPBEAM_PLUGIN_HOME", "")
    profile = os.environ.get("WARPBEAM_PLUGIN_PROFILE", "")
    home = Path(raw)
    if not home.is_absolute() or not home.is_dir() or not re.fullmatch("[0-9a-f]{32}", profile):
        raise ValueError()
    from importlib.metadata import version
    if version("warpbeam") != "0.2.0":
        raise ValueError()
    from warpbeam import access, clients, cli, maintenance
    from warpbeam.store import SourceStore
    token = clients.load(home, profile)
    with SourceStore(home, readonly=True).connect() as db:
        grant = access.authorize(db, token)
        if grant["role"] != "reader" or grant["id"] != profile:
            raise ValueError()
        if not db.execute("SELECT 1 FROM graph_access WHERE grant_id=?", (profile,)).fetchone():
            raise ValueError()
    if maintenance.policy(home, profile).exists() or maintenance.intake_policy(home, profile).exists():
        raise ValueError()
    return cli.main(["--home", str(home), "mcp", "--profile", profile, "--graph"])

if __name__ == "__main__":
    try:
        raise SystemExit(launch())
    except Exception:
        print("Check the WarpBeam 0.2.0 installation, existing graph reader and absolute library path.", file=sys.stderr)
        raise SystemExit(2)
