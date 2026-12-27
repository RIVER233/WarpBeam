"""Disposable P6 comparison. No production catalog, caller SQL or cleanup target."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import tempfile
from time import perf_counter_ns

from warpbeam import vault
from warpbeam_management.catalog import CatalogError, fingerprint
from warpbeam_management.recovery import regular, require


def versions(sample):
    """Two disjoint batches. One deliberately missing page count, then a correction."""
    require(4 <= len(sample) <= 64, "sample_size")
    rows = []
    for i, (digest, size, pages) in enumerate(sample):
        require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)
                and type(size) is int and 0 < size < 2**40
                and type(pages) is int and 0 < pages < 100000, "invalid_pdf_metric")
        rows.append((digest, 1 if i < len(sample)//2 else 2, size, pages))
    require(len({r[0] for r in rows}) == len(rows), "duplicate_pdf")
    missing = [(*rows[0][:3], None)] + rows[1:]
    return missing[:len(rows)//2], missing, rows


def inventory(root):
    files = {}
    for path in sorted(root.rglob("*")):
        require(not path.is_symlink(), "unexpected_link")
        if path.is_dir():
            continue
        require(regular(path) and not path.name.endswith(".wal"), "not_frozen")
        files[path.relative_to(root).as_posix()] = (path.stat().st_size, vault.digest(path))
    require(files, "empty_backup")
    return files


def verify(root, expected):
    require(inventory(root) == expected, "component_mismatch")


def retention(candidates, held, active):
    require(held is not None and active is False and not set(candidates).intersection(held),
            "retention_conflict")


def _sql(path):
    return "'" + path.as_posix().replace("'", "''") + "'"


def _clock():
    return perf_counter_ns() // 1000


def _open(root, extensions, lake, restore=False):
    import duckdb

    db = duckdb.connect(config=dict(threads="1", memory_limit="128MiB", max_temp_directory_size="0B",
                                    extension_directory=str(extensions), autoinstall_known_extensions="false",
                                    autoload_known_extensions="false"))
    if lake:
        db.execute("LOAD ducklake")
        source = "ducklake:" + (root / "catalog.db").as_posix()
        override = ", OVERRIDE_DATA_PATH true" if restore else ""
        db.execute("ATTACH '" + source.replace("'", "''") + "' AS trial (DATA_PATH " + _sql(root / "data") +
                   ", DATA_INLINING_ROW_LIMIT 0" + override + ")")
        if not restore:
            db.execute("CREATE TABLE trial.docs(id VARCHAR, batch INTEGER, bytes BIGINT, pages INTEGER)")
            db.execute("ALTER TABLE trial.docs SET PARTITIONED BY (batch)")
    db.execute("CREATE TEMP TABLE incoming(id VARCHAR, batch INTEGER, bytes BIGINT, pages INTEGER)")
    return db


def _snapshots(db):
    return {r[0] for r in db.execute("SELECT snapshot_id FROM trial.snapshots()").fetchall()}


def _identity(db):
    rows = db.execute("SELECT table_uuid FROM trial.table_info() WHERE table_name='docs'").fetchall()
    require(len(rows) == 1, "wrong_table")
    return str(rows[0][0])


def _publish(db, root, lake, step, rows, parts):
    db.execute("DELETE FROM incoming")
    db.executemany("INSERT INTO incoming VALUES(?,?,?,?)", rows)
    if lake:
        if step < 3:
            db.execute("INSERT INTO trial.docs SELECT * FROM incoming")
        else:
            db.execute("""UPDATE trial.docs SET pages=i.pages FROM incoming i
                          WHERE docs.batch=1 AND docs.id=i.id AND docs.pages IS NULL""")
        return max(_snapshots(db))
    # Immutable data files, publish each version's exact file list last.
    path = root / f"part-{step}.parquet"
    db.execute("COPY incoming TO " + _sql(path) + " (FORMAT PARQUET, COMPRESSION ZSTD)")
    parts[2 if step == 2 else 1] = (path.name, vault.digest(path))
    manifest = root / f"v{step}.json"
    staging = manifest.with_suffix(".tmp")
    staging.write_text(json.dumps(list(parts.values())), encoding="utf8")
    staging.rename(manifest)
    return step


def _read(db, root, lake, version):
    if lake:
        require(version in _snapshots(db), "snapshot_missing")
        return db.execute(f"SELECT * FROM trial.docs AT (VERSION => {int(version)}) ORDER BY id").fetchall()
    manifest = root / f"v{version}.json"
    require(manifest.is_file(), "snapshot_missing")
    files = []
    for name, digest in json.loads(manifest.read_bytes()):
        require(re.fullmatch(r"part-[1-3]\.parquet", name) and regular(root / name)
                and vault.digest(root / name) == digest, "part_mismatch")
        files.append(str(root / name))
    return db.execute("SELECT * FROM read_parquet(?) ORDER BY id", [files]).fetchall()


def _replay(db, root, lake, pins, truth):
    start = _clock()
    for version, expected in zip(pins, truth, strict=True):
        require(_read(db, root, lake, version) == sorted(expected), "wrong_rows")
    return _clock() - start


def _parquet_files(root):
    return {p for p in root.rglob("*.parquet")}


def _maintain(db, root, lake, pins, latest, held, active):
    # No writes before the owner fence. Only a private, relocated disposable copy.
    retention(pins, held, active)
    start = _clock()
    if lake:
        db.execute("CALL ducklake_rewrite_data_files('trial', delete_threshold=>0.01)")
        keep = max(_snapshots(db))
        require(keep > pins[-1], "rewrite_missing")
        expire = pins
    else:
        keep = pins[-1]
        expire = pins[:-1]
    require(_read(db, root, lake, keep) == sorted(latest), "bad_rewrite")
    rewrite_us = _clock() - start
    files = _parquet_files(root)
    start = _clock()
    if lake:
        sql = "CALL ducklake_expire_snapshots('trial', versions=>" + str(expire)
        preview = db.execute("SELECT snapshot_id FROM ducklake_expire_snapshots('trial', versions=>"
                             + str(expire) + ", dry_run=>true)").fetchall()
        require({r[0] for r in preview} == set(expire) and set(expire) <= _snapshots(db), "bad_preview")
        db.execute(sql + ")")
        require(not _snapshots(db).intersection(expire), "not_expired")
    else:
        for v in expire:
            (root / f"v{v}.json").unlink()
    require(_parquet_files(root) == files, "premature_cleanup")
    try:
        _read(db, root, lake, pins[1])
    except CatalogError as exc:
        require(str(exc) == "snapshot_missing", "wrong_error")
    else:
        raise CatalogError("expired_read")
    expire_us = _clock() - start
    start = _clock()
    if lake:
        sql = "CALL ducklake_cleanup_old_files('trial', cleanup_all=>true"
        obsolete = {Path(r[0]) for r in db.execute(sql + ", dry_run=>true)").fetchall()}
        require(obsolete and obsolete <= files and _parquet_files(root) == files, "bad_cleanup_preview")
        db.execute(sql + ")")
    else:
        used = {root / name for p in root.glob("v*.json") for name, _ in json.loads(p.read_bytes())}
        obsolete = files - used
        for p in obsolete:
            p.unlink()
    require(obsolete and _parquet_files(root) == files - obsolete, "wrong_cleanup")
    require(_read(db, root, lake, keep) == sorted(latest), "lost_latest")
    return dict(rewrite_and_check_us=rewrite_us, expire_us=expire_us, cleanup_and_check_us=_clock()-start,
                cleaned_files=len(obsolete), kept_version=keep, expired_versions=expire)


def _trial(truth, extensions, lake, tmp):
    import duckdb

    source, backup, target = (tmp / d for d in ("source", "backup", "restored"))
    source.mkdir()
    held = set()
    start = _clock()
    with closing(_open(source, extensions, lake)) as db:
        setup_us = _clock() - start
        db.execute("SELECT ?::BIGINT", [1]).fetchone()  # Warm parameter binding outside publish timings.
        info = {}
        if lake:
            info["extension"] = db.execute("""SELECT extension_version FROM duckdb_extensions()
                WHERE extension_name='ducklake'""").fetchone()[0]
        parts, pins, publish_us = {}, [], []
        first, both, corrected = truth
        for step, batch in enumerate((first, both[len(first):], corrected[:len(first)]), 1):
            start = _clock()
            pins.append(_publish(db, source, lake, step, batch, parts))
            publish_us.append(_clock()-start)
        require(len(set(pins)) == 3, "snapshot_collision")
        table = _identity(db) if lake else None
        # The second report pins the old partition even after the correction.
        held.add(pins[1])
        try:
            _maintain(db, source, lake, pins, corrected, held, False)
        except CatalogError as exc:
            require(str(exc) == "retention_conflict", "wrong_error")
        else:
            raise CatalogError("protected_expired")
        replay_us = [_replay(db, source, lake, pins, truth) for _ in range(3)]

    start = _clock()
    original = inventory(source)
    shutil.copytree(source, backup)
    verify(backup, original)
    backup_us = _clock() - start
    source.rename(tmp / "offline")
    require(not source.exists(), "source_online")
    # Hide one component at a time on an incomplete staging copy, never in the backup.
    failures = []
    shutil.copytree(backup, tmp / "staging")
    for label, match in (("metadata", (".db", ".json")), ("data", (".parquet",)),
                         ("delete", ("-delete.parquet",))):
        if label == "delete" and not lake:
            continue
        name = next(n for n in original if n.endswith(match) and
                    (label != "data" or not n.endswith("-delete.parquet")))
        path = tmp / "staging" / name
        path.rename(tmp / "missing")
        try:
            verify(tmp / "staging", original)
        except CatalogError as exc:
            require(str(exc) == "component_mismatch", "wrong_error")
            failures.append(label)
        else:
            raise CatalogError("accepted_incomplete")
        (tmp / "missing").rename(path)
    start = _clock()
    shutil.copytree(backup, target)
    verify(target, original)
    with closing(_open(target, extensions, lake, restore=True)) as db:
        require(not lake or _identity(db) == table, "wrong_table")
        _replay(db, target, lake, pins, truth)
        restore_us = _clock() - start
        held.remove(pins[1])  # Simulate explicit release after verified recovery.
        maintenance = _maintain(db, target, lake, pins, corrected, held, False)
    with closing(_open(target, extensions, lake, restore=True)) as db:
        _replay(db, target, lake, [maintenance["kept_version"]], [corrected])
    # A separate backup can still reproduce a retired report after live cleanup.
    archive = tmp / "archive"
    shutil.copytree(backup, archive)
    verify(archive, original)
    with closing(_open(archive, extensions, lake, restore=True)) as db:
        require(not lake or _identity(db) == table, "wrong_table")
        _replay(db, archive, lake, [pins[1]], [both])
        # Logical exit cost: three standalone Parquet exports, no source catalog on read.
        start = _clock()
        exports = []
        for pin in pins:
            rows = _read(db, archive, lake, pin)
            db.execute("DELETE FROM incoming")
            db.executemany("INSERT INTO incoming VALUES (?,?,?,?)", rows)
            dest = tmp / f"export-{pin}.parquet"
            db.execute("COPY incoming TO " + _sql(dest) + " (FORMAT PARQUET, COMPRESSION ZSTD)")
            exports.append(dest)
        export_us = _clock() - start
    with closing(duckdb.connect(config=dict(threads="1", autoinstall_known_extensions="false",
                                            autoload_known_extensions="false"))) as plain:
        for path, expected in zip(exports, truth, strict=True):
            require(plain.execute("SELECT * FROM read_parquet(?) ORDER BY id", [str(path)]).fetchall()
                    == sorted(expected), "export_mismatch")
    require(not source.exists(), "used_original")
    verify(backup, original)
    after = inventory(target)
    return dict(**info, snapshots=pins, setup_us=setup_us, publish_us=publish_us, replay_us=replay_us,
                export_us=export_us, export_bytes=sum(p.stat().st_size for p in exports),
                backup_us=backup_us, restore_and_replay_us=restore_us, backup_files=len(original),
                backup_bytes=sum(n for n, _ in original.values()),
                metadata_bytes=sum(n for p, (n, _) in original.items() if not p.endswith(".parquet")),
                delete_files=sum(p.endswith("-delete.parquet") for p in original),
                missing_blocked=failures, restored_versions=len(pins), held_blocked=True,
                latest_reopened=True, retired_report_recovered=True,
                cleanup=maintenance, final_files=len(after), final_bytes=sum(n for n, _ in after.values()))


def compare(sample, extensions, *, reverse=False):
    """Only accept hashes, sizes and page counts. Return aggregate evidence."""
    import duckdb

    truth = versions(sample)
    require(duckdb.__version__ == "1.5.2" and extensions.is_dir(), "unsupported_environment")
    report = dict(schema="lake-trial/1", duckdb=duckdb.__version__, documents=len(sample),
                  pdf_bytes=sum(r[1] for r in sample),
                  reports=[dict(rows=len(v), known_pages=sum(r[3] or 0 for r in v),
                                missing=sum(r[3] is None for r in v)) for v in truth])
    order = ("manifest", "ducklake")
    for name in reversed(order) if reverse else order:
        with tempfile.TemporaryDirectory(prefix="lake-trial-") as temp:
            report[name] = _trial(truth, extensions.resolve(), name == "ducklake", Path(temp).resolve())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Synthetic isolated comparison only")
    parser.add_argument("--extensions", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(compare([(fingerprint(i), 100+i, 5+i) for i in range(8)], args.extensions)))
