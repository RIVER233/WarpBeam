"""Offline upgrade from published 0.2.0, 0.3.0, 0.3.1, 0.3.2 or 0.4.0 and rollback. Synthetic homes only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import venv

PREVIOUS = {
    "84bf710cf673148a1867f4d5e6e2ecbc04eb3bbc7df97ec96c4d7f218d1486d1": "0.4.0",
    "ecf3b17a3fc95482ff754fb5f532f957987c5920302e54fb935cf64e74531dda": "0.3.2",
    "3e9886a46c412feee3122c145e613ff2b3b135cb473dd683ea7f1102166906c6": "0.3.1",
    "880cf53c5622f1c91cf50b741f49b91dcd5a5bbb88d69de67b586976b3ea617e": "0.2.0",
    "bcbf9992e1038011081128e68a6407c520126655dee610ba47291797cd64df64": "0.3.0",
}

# Each process imports only its installed wheel. No grants cross the process boundary.
PROBE = """
import json, sys
from pathlib import Path
from warpbeam import WarpBeam, vault, __version__
step, version = sys.argv[1:]
assert __version__ == version
home = Path.cwd() / step
snapshot = Path.cwd() / "before"
if step == "seed":
    wb = WarpBeam(home)
    wb.ingest_text("lab", "limit", 1, "Limit 5 ms")
    wb.ingest_text("lab", "other", 1, "Separate control")
else:
    assert vault.verify(snapshot)["verified"]
    vault.transfer(home, "restore", snapshot)
    wb = WarpBeam(home)
    grants = wb.list_grants()
    assert grants and all(g["revoked"] for g in grants)
grant = wb.grant("tester", "lab", documents=["limit"], memory="trial", memory_write=True)
with wb.reader(grant["token"]) as reader:
    ref = reader.search("Limit")["results"][0]["ref"]
    assert not reader.search("Separate")["results"]
    if step == "seed":
        item = reader.pack_asset(dict(id="limit", items=[dict(ref=ref)],
            claims=[dict(id="rule", text="Limit 5 ms", by="lab", requires=[0])]))
        reader.save_memory(item)
    note = reader.read_memory("limit")
    assert note["audit"]["status"] == "current"
    link = note["link"]
    if step == "upgrade":
        from warpbeam.memory import scope_pin
        assert len(scope_pin(home, grant["token"])) == 64
        page = reader.list_documents(limit=1)
        assert page["total"] == 1 and page["next_offset"] is None
        assert page["documents"][0]["doc_id"] == "limit"
        wb.ingest_text("lab", "limit", 2, "Limit 3 ms")
        assert reader.search("Limit")["results"][0]["ref"] != ref
        assert "asset" not in reader.read_memory("limit")
        reader.withdraw_memory(**link)
        assert not reader.search_memory("")["items"]
if step == "seed":
    vault.transfer(home, "backup", snapshot)
else:
    wb.revoke(grant["id"])
if step == "upgrade":
    vault.transfer(home, "backup", Path.cwd() / "after")
print(json.dumps([ref, link]))
"""


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(previous, candidate, tmp):
    pin = digest(previous)
    if pin not in PREVIOUS:
        raise ValueError("expected a published 0.2.0, 0.3.0, 0.3.1, 0.3.2 or 0.4.0 wheel")
    env = dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp), PIP_NO_INDEX="1",
               PIP_CONFIG_FILE=os.devnull, PIP_DISABLE_PIP_VERSION_CHECK="1")

    def run(*args):
        return subprocess.check_output(args, cwd=tmp, env=env, timeout=90, text=True,
                                       stdin=subprocess.DEVNULL).strip()

    def install(name, wheel):
        folder = tmp / name
        venv.EnvBuilder(with_pip=False).create(folder)
        python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run(sys.executable, "-Im", "pip", "--python", python, "install", "--no-index", "--no-deps", wheel)
        return python

    old = install("previous", previous)
    new = install("candidate", candidate)
    before = run(old, "-IBc", PROBE, "seed", PREVIOUS[pin])

    def frozen():
        return {p: digest(p) for root in ("before", "seed") for p in (tmp / root).iterdir() if p.is_file()}

    baseline = frozen()
    upgraded = run(new, "-IBc", PROBE, "upgrade", "0.4.1")
    rolled_back = run(old, "-IBc", PROBE, "rollback", PREVIOUS[pin])
    if frozen() != baseline or not before == upgraded == rolled_back:
        raise RuntimeError("original, backup, citation or notebook changed")
    print(json.dumps(dict(upgrade="passed", rollback="passed", original_unchanged=True,
                          previous_sha256=pin, candidate_sha256=digest(candidate))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("previous", type=Path, help="published 0.2.0, 0.3.0, 0.3.1, 0.3.2 or 0.4.0 wheel")
    parser.add_argument("candidate", type=Path, help="trusted 0.4.1 wheel")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        verify(args.previous.resolve(), args.candidate.resolve(), Path(directory))
