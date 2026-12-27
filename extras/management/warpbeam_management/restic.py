"""Local restic adapter. No implicit initialization, retention or overwrite."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .catalog import CatalogError
from .recovery import directory, regular, require, space, verify


def _save(path, data):
    with path.open("x", encoding="utf8") as file:
        json.dump(data, file, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())


_SET_NAMES = {"bundle", "verified"}


class Restic:
    def __init__(self, binary, repository, password_file):
        self.binary, self.repo, self.secret = map(Path, (binary, repository, password_file))
        require(all(p.is_absolute() for p in (self.binary, self.repo, self.secret))
                and self.binary.is_file() and directory(self.repo) and regular(self.secret),
                "invalid_repository")

    def _run(self, cwd, *args):
        command = [self.binary, "--no-cache", "--repo", self.repo, "--password-file", self.secret, *args]
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
        with tempfile.TemporaryDirectory() as tmp:
            env.update(HOME=tmp, TMPDIR=tmp, TEMP=tmp, TMP=tmp, GOMAXPROCS="2")
            try:
                proc = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=300)
            except (OSError, subprocess.TimeoutExpired):
                raise CatalogError("restic_unknown") from None
        if proc.returncode == 3 and args[0] == "backup":
            raise CatalogError("incomplete_snapshot")
        require(proc.returncode == 0, "restic_failed")
        return proc.stdout

    def lookup(self, operation):
        require(re.fullmatch("[0-9a-f]{32}", operation), "invalid_operation")
        rows = json.loads(self._run(self.repo.parent, "snapshots", "--json", "--tag", operation))
        require(len(rows) <= 1, "ambiguous_snapshot")
        if not rows:
            return None
        require(re.fullmatch("[0-9a-f]{64}", rows[0]["id"]), "invalid_snapshot")
        return rows[0]["id"]

    def store(self, bundle, pin, journal):
        """A durable intent precedes backup. No automatic retry after lost acknowledgement."""
        bundle, journal = Path(bundle).absolute(), Path(journal).absolute()
        meta, missing = verify(bundle, pin)
        require(not missing and bundle.name in _SET_NAMES, "complete_bundle_required")
        require(directory(journal) and not any(p.resolve().is_relative_to(bundle)
                for p in (self.repo, self.secret, journal)), "invalid_layout")
        op = meta["operation"]
        size = sum(f.stat().st_size for f in bundle.rglob("*") if f.is_file())
        space(self.repo, size)
        intent = journal / op
        require(not os.path.lexists(intent), "operation_exists")
        intent.mkdir(mode=0o700)
        _save(intent / "intent.json", dict(operation=op, pin=pin, size=size))
        try:
            require(self.lookup(op) is None, "operation_exists")
            output = self._run(bundle.parent, "backup", "--json", "--force",
                               "--host", "warpbeam", "--tag", op, bundle.name)
            summaries = [r for r in map(json.loads, output.splitlines()) if r.get("message_type") == "summary"]
            require(len(summaries) == 1, "restic_unknown")
            reported = summaries[0].get("snapshot_id")
            snapshot = self.lookup(op)
            require(snapshot and reported and snapshot.startswith(reported), "restic_unknown")
        except CatalogError as exc:
            _save(intent / "failure.json", {"error": str(exc)})
            raise
        result = dict(operation=op, pin=pin, size=size, snapshot=snapshot)
        _save(intent / "receipt.json", result)
        return result

    def check(self):
        self._run(self.repo.parent, "check", "--read-data")

    def fetch(self, receipt, destination):
        """Require the independent successful receipt, never restore 'latest' or a tag alone."""
        snapshot, op = receipt["snapshot"], receipt["operation"]
        require(re.fullmatch("[0-9a-f]{64}", snapshot) and self.lookup(op) == snapshot, "invalid_snapshot")
        dest = Path(destination).absolute()
        require(directory(dest.parent) and not os.path.lexists(dest)
                and not dest.resolve().is_relative_to(self.repo.resolve()), "new_destination_required")
        space(dest.parent, receipt["size"])
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp) / "payload"
            stage.mkdir(mode=0o700)
            self._run(dest.parent, "restore", snapshot, "--target", stage)
            names = {f.name for f in stage.iterdir()}
            require(len(names) == 1 and names <= _SET_NAMES, "invalid_set")
            source = stage / names.pop()
            meta, rebuild = verify(source, receipt["pin"])
            require(meta["operation"] == op and not rebuild, "incomplete_snapshot")
            require(not os.path.lexists(dest), "new_destination_required")
            if source.name != "bundle":
                source.rename(stage / "bundle")
            stage.rename(dest)
        return dest / "bundle"
