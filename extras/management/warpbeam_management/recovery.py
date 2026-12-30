"""Owner-only recovery sets. The independent manifest pin is the trust boundary."""
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import tempfile

from warpbeam import memory, vault, __version__
from warpbeam.contracts import unique_keys

from .catalog import CatalogError, now, require
from .observe import _static as check_static


@dataclass(frozen=True)
class Component:
    path: Path
    kind: str                  # sqlite, attachment, record or rebuildable_index
    sha256: str                # obtained from the approved frozen inventory
    batch: str | None = None


def regular(path):
    return not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1


def directory(path):
    return not path.is_symlink() and path.is_dir() and path.resolve() == path.absolute()


def label(value):
    require(isinstance(value, str) and re.fullmatch("[a-z][a-z0-9_-]{0,47}", value)
            and not re.fullmatch("con|prn|aux|nul|(?:com|lpt)[1-9]", value), "invalid_label")
    return value


def load(path, digest):
    require(regular(path) and path.stat().st_size <= 256 * 1024, "invalid_manifest")
    with path.open("rb") as file:
        data = file.read(256 * 1024 + 1)
    require(len(data) <= 256 * 1024, "invalid_manifest")
    require(hashlib.sha256(data).hexdigest() == digest, "pin_mismatch")
    try:
        return json.loads(data, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        raise CatalogError("invalid_manifest") from None


def space(root, size):
    require(shutil.disk_usage(root).free >= size + 8 * 1024**2, "insufficient_space")


def _static(path):
    check_static(path, sidecars="not_frozen", invalid="invalid_sqlite")


def _integrity(path):
    _static(path)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "invalid_sqlite")


def _copy_file(source, dest, size, code="source_changed"):
    # Never follow a growing file past its approved size.
    require(regular(source) and source.stat().st_size == size, code)
    with source.open("rb") as src, dest.open("xb") as dst:
        while size:
            chunk = src.read(min(size, 256 * 1024))
            require(chunk, code)
            dst.write(chunk)
            size -= len(chunk)
        require(not src.read(1), code)
        dst.flush()
        os.fsync(dst.fileno())


def _copy(source, target, digest, size):
    _copy_file(source, target, size, "component_changed")
    require(target.stat().st_size == size and vault.digest(target) == digest, "component_changed")


def build(catalog, binding, target, bundle, components, *, watermark, batch=None):
    """Called only by an owner with a whole-vault capability and explicit external inventory."""
    info = catalog.check(binding, target, "backup_all")
    bundle = Path(bundle).absolute()
    require(directory(bundle.parent) and not os.path.lexists(bundle)
            and not bundle.resolve().is_relative_to(target.path.resolve()), "new_destination_required")
    require(type(watermark) is int and watermark >= 0 and len(components) <= 512, "invalid_inventory")
    if batch is not None:
        label(batch)
    rows = {}
    for name, item in components.items():
        path = Path(item.path)
        label(name)
        require(item.kind in ("sqlite", "attachment", "record", "rebuildable_index")
                and regular(path) and path.resolve() == path.absolute(), "invalid_component")
        if item.kind == "sqlite":
            _static(path)
        if item.batch is not None:
            label(item.batch)
        rows[name] = dict(kind=item.kind, size=path.stat().st_size, sha256=item.sha256,
                          batch=item.batch)
    require(len({b for b in [batch, *(r["batch"] for r in rows.values())] if b}) <= 1,
            "batch_conflict")
    db_size = sum(f.stat().st_size for db in (vault.DB, vault.QUEUE)
                  for f in (target.path / db, target.path / (db + "-wal")) if f.is_file())
    space(bundle.parent, 3 * db_size + sum(r["size"] for r in rows.values()))
    with tempfile.TemporaryDirectory(dir=bundle.parent) as tmp:
        stage = Path(tmp) / "set"
        stage.mkdir(mode=0o700)
        (stage / "parts").mkdir()
        vault.transfer(target.path, "backup", stage / "native")
        for name, row in rows.items():
            path = Path(components[name].path)
            _copy(path, stage / "parts" / name, row["sha256"], row["size"])
            if row["kind"] == "sqlite":
                _static(path)
        op = secrets.token_hex(16)
        manifest = dict(schema="recovery/1", version=__version__, operation=op, binding=binding,
                        epoch=info["epoch"], domain=info["scope"], watermark=watermark,
                        batch=batch, captured=now(), components=rows,
                        native=vault.digest(stage / "native/manifest.json"))
        file = stage / "recovery.json"
        file.write_text(json.dumps(manifest, sort_keys=True), encoding="utf8")
        pin = vault.digest(file)
        verify(stage, pin)
        catalog.check(binding, target, "backup_all")
        require(not os.path.lexists(bundle), "new_destination_required")
        stage.rename(bundle)
    return dict(operation=op, pin=pin)


class MissingRequired(CatalogError):
    def __init__(self, names):
        self.names = sorted(names)
        super().__init__("missing_required")


def batch_status(meta):
    if meta["batch"] and all(r["batch"] == meta["batch"] for r in meta["components"].values()):
        return "declared_match"
    return "unknown"


def verify(bundle, pin):
    """Only a manifest previously pinned by the owner can specify the required set."""
    root = Path(bundle).absolute()
    require(directory(root) and {p.name for p in root.iterdir()} == {"recovery.json", "native", "parts"},
            "invalid_set")
    meta = load(root / "recovery.json", pin)
    # The previous development companion produced the same recovery/1 format.
    # Keep the original manifest and its independent pin intact during upgrade.
    require(meta["schema"] == "recovery/1" and meta["version"] in ("0.2.0", __version__),
            "unsupported_set")
    native, parts = root / "native", root / "parts"
    require(directory(native) and directory(parts) and all(regular(f) for f in native.iterdir()),
            "invalid_component")
    require(regular(native / "manifest.json") and vault.digest(native / "manifest.json") == meta["native"],
            "vault_mismatch")
    vault.verify(native)
    rows = meta["components"]
    require({p.name for p in parts.iterdir()} <= rows.keys(), "unexpected_component")
    absent = rows.keys() - {p.name for p in parts.iterdir()}
    required = [label(k) for k in absent if rows[k]["kind"] != "rebuildable_index"]
    if required:
        raise MissingRequired(required)
    rebuild = []
    for name, row in rows.items():
        file = parts / label(name)
        if not os.path.lexists(file):
            require(row["kind"] == "rebuildable_index", "missing_required")
            rebuild.append(name)
            continue
        require(regular(file) and file.stat().st_size == row["size"]
                and vault.digest(file) == row["sha256"], "component_changed")
        if row["kind"] == "sqlite":
            _integrity(file)
    return meta, rebuild


def restore(bundle, pin, destination):
    """Restore into a NEW quarantine. This operation never grants access."""
    root = Path(bundle).absolute()
    dest = Path(destination).absolute()
    require(directory(dest.parent) and not os.path.lexists(dest)
            and not dest.resolve().is_relative_to(root.resolve()), "new_destination_required")
    meta, rebuild = verify(root, pin)
    size = sum(f.stat().st_size for d in ("native", "parts") for f in (root / d).iterdir())
    space(dest.parent, 2 * size)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "isolated"
        stage.mkdir(mode=0o700)
        # Check the pinned bytes before enabling WAL changes the working copy's header.
        with vault.destination(root / "native", stage / "library") as library:
            vault.verify(root / "native", library)
            native_files = load(root / "native/manifest.json", meta["native"])["files"]
            require({p.name for p in library.iterdir()} == native_files.keys()
                    and all(vault.digest(library / name) == digest
                            for name, digest in native_files.items()), "vault_mismatch")
            with closing(sqlite3.connect(library / vault.DB)) as db, db:
                vault.restore_wal(db)
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_records'").fetchone():
                    require(hasattr(memory, "quarantine"), "notebook_upgrade_required")
                    memory.quarantine(db)
        (stage / "parts").mkdir()
        for name, row in meta["components"].items():
            if name not in rebuild:
                _copy(root / "parts" / name, stage / "parts" / name, row["sha256"], row["size"])
        require(not os.path.lexists(dest), "new_destination_required")
        stage.rename(dest)
    return meta, rebuild
