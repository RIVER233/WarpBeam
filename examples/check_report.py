"""Installed CLI example. Only synthetic inputs and a disposable home are used."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def run(home):
    def cli(*args, manifest=None, expected=0):
        env = os.environ.copy()
        env.pop("WARPBEAM_TOKEN", None)
        if manifest is not None:
            env["WARPBEAM_TOKEN"] = grant["token"]
        proc = subprocess.run([sys.executable, "-IB", "-m", "warpbeam.cli", "--home", home, *args],
                              input=json.dumps(manifest).encode() if manifest else b"",
                              env=env, capture_output=True, cwd=home, timeout=10)
        if proc.returncode != expected:
            raise RuntimeError(f"{args[0]} exited {proc.returncode}")
        return json.loads(proc.stdout)

    cli("demo")
    events = home / "events"
    cli("demo", "--export", events)
    grant = cli("access", "grant", "report", "--domain", "lab", "--doc", "EF-204", "--doc", "EF-2040")
    # Owner selects two previously checked passages. Keep the mapping with the report.
    items = [{"ref": cli("search", query)["results"][0]["ref"]} for query in ("EF-204", "混凝土")]
    claims = [{"id": "first", "requires": [0]}, {"id": "second", "requires": [1]},
              {"id": "comparison", "requires": [0, 1]}]
    manifest = dict(items=items, claims=claims)
    before = cli("audit-report", manifest=manifest)
    cli("ingest", events / "2-upsert.json")
    after = cli("audit-report", manifest=manifest, expected=5)
    cli("access", "revoke", grant["id"])
    blocked = cli("audit-report", manifest=manifest, expected=2)
    if (before["review"] or after["review"] != [dict(id="first", indexes=[0]),
                                                dict(id="comparison", indexes=[0])]
            or blocked != {"error": "unauthorized"}):
        raise RuntimeError("unexpected report result")
    print(json.dumps(dict(before=before["review"], after=after["review"], revoked=True), indent=2))


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        run(Path(tmp))
