"""Read one owner-approved, post-delete Parquet partition. No default discovery or writes."""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

from warpbeam.contracts import identity
from .catalog import Catalog, CatalogError, Target, fingerprint, require


@dataclass(frozen=True)
class Partition:
    binding: str
    epoch: int
    catalog_id: str
    table_id: str
    snapshot: str
    partition: str
    as_of: int
    unit: str
    size: int
    sha256: str
    # The publisher has applied deletes before export, including equality deletes.
    delete_receipt: str
    retention_ref: str
    recovery_epoch: int
    watermark: int
    columns: tuple = ("item_key", "partition", "amount")
    schema: str = "parquet-projected/1"
    query: str = "known-sum/1"
    engine: str = "pyarrow-24.0.0"
    deletes: str = "applied-at-source"


@dataclass(frozen=True)
class Control:
    rows: int
    unknown: int
    known_sum: int


@dataclass(frozen=True)
class Request:
    run: str
    owner: str
    source: Partition
    expected: Control
    max_bytes: int = 8 * 1024**2
    max_rows: int = 10000
    timeout_ms: int = 10000
    purpose: str = "isolated-comparison"
    recipient: str = "local-owner"
    retention: str = "aggregate-only"


@dataclass(frozen=True)
class Permit:
    """Independent current release and reader decision, supplied by the owner host."""
    request_digest: str
    revision: str
    snapshot: str
    recovery_epoch: int
    watermark: int
    valid_from: int
    expires: int
    active: bool


def _uint(value, low=0, high=2**63 - 1):
    require(type(value) is int and low <= value <= high, "invalid_request")


def ticket(request: Request) -> str:
    """Validate without accessing any files. The digest grants no rights."""
    require(type(request) is Request and type(request.source) is Partition
            and type(request.expected) is Control, "invalid_request")
    m, expected = request.source, request.expected
    for value in (request.run, request.owner, m.binding, m.catalog_id, m.table_id, m.snapshot,
                  m.partition, m.unit, m.retention_ref):
        identity(value)
    require(m.partition not in ("unknown", "all") and m.unit in ("pages", "units", "items", "kg")
            and m.columns == ("item_key", "partition", "amount")
            and m.schema == "parquet-projected/1" and m.query == "known-sum/1"
            and m.engine == "pyarrow-24.0.0" and m.deletes == "applied-at-source"
            and request.recipient == "local-owner"
            and (request.purpose, request.retention) in (("isolated-comparison", "aggregate-only"),
                                                        ("owner-recall", "approved-aggregate")),
            "invalid_request")
    for field in (m.sha256, m.delete_receipt):
        require(type(field) is str and re.fullmatch("[0-9a-f]{64}", field), "invalid_request")
    for n in (m.epoch, m.recovery_epoch, m.watermark, m.as_of):
        _uint(n, 1)
    _uint(request.max_bytes, 1, 32 * 1024**2)
    _uint(request.max_rows, 1, 100000)
    _uint(request.timeout_ms, 1, 30000)
    _uint(m.size, 1, request.max_bytes)
    _uint(expected.rows, 0, request.max_rows)
    _uint(expected.unknown, 0, expected.rows)
    _uint(expected.known_sum)
    require(expected.rows > expected.unknown or expected.known_sum == 0, "invalid_request")
    return fingerprint(["partition-check/1", asdict(request)])


def _remaining(deadline):
    left = deadline - time.monotonic()
    require(left > 0, "time_budget")
    return left


def _validate(request, permit, previous=None):
    m = request.source
    now = int(time.time())
    require(type(permit) is Permit and permit.active is True and permit.request_digest == ticket(request)
            and (previous is None or previous == permit)
            and type(permit.valid_from) is int and type(permit.expires) is int
            and m.as_of <= now and permit.valid_from <= now < permit.expires <= permit.valid_from + 3600
            and permit.snapshot == m.snapshot and type(permit.recovery_epoch) is int
            and permit.recovery_epoch == m.recovery_epoch and type(permit.watermark) is int
            and permit.watermark == m.watermark, "unavailable")
    identity(permit.revision)


def _authority(catalog, target, request, current, deadline, previous=None, *, stamp=None):
    m = request.source
    require(callable(current), "unavailable")
    with catalog._db(timeout=min(2, _remaining(deadline))) as db:
        for attempt in range(2):
            version = db.execute("PRAGMA data_version").fetchone()[0]
            row = catalog._checked(db, m.binding, target, "analyze")
            require(row["kind"] == "file" and row["role"] == "backup" and row["scope"] == "local"
                    and row["epoch"] == m.epoch, "unavailable")
            db.commit()  # Release the read lock before the independent, potentially slow lookup.
            before = _file_stamp(target)
            require(stamp is None or fingerprint(before) == stamp, "changed_input")
            require(before[2] == m.size, "unavailable")
            _remaining(deadline)
            try:
                permit = current(m.binding, m.table_id, m.partition, request.run)
            except Exception:
                _remaining(deadline)
                raise CatalogError("unavailable") from None
            _validate(request, permit, previous)
            # Do not silently use a file or catalog decision changed during the lookup.
            require(_file_stamp(target) == before, "changed_input")
            if db.execute("PRAGMA data_version").fetchone()[0] == version:
                _remaining(deadline)
                _valid_now(permit)
                return permit
            # A concurrent, unrelated catalog commit may not affect this binding. Recheck once.
            require(attempt == 0, "unavailable")
            previous = permit
            db.execute("BEGIN")


def _duration(request, timeout_ms):
    ticket(request)
    if timeout_ms is None:
        return request.timeout_ms
    _uint(timeout_ms, 1)
    return min(request.timeout_ms, timeout_ms)


def require_current(catalog, target, request, current, permit=None, *, timeout_ms=None) -> Permit:
    """Match a complete owner decision and catalog binding. Does not read data or recompute."""
    deadline = time.monotonic() + _duration(request, timeout_ms) / 1000
    return _authority(catalog, target, request, current, deadline, permit)


def _valid_now(permit):
    now = int(time.time())
    require(permit.valid_from <= now < permit.expires, "unavailable")
    return now


def admit(catalog: Catalog, target: Target, request: Request, current) -> dict:
    """Metadata-only preflight. Re-evaluate the authority for every actual read."""
    key = ticket(request)
    deadline = time.monotonic() + request.timeout_ms / 1000
    decision = _authority(catalog, target, request, current, deadline)
    return dict(status="metadata_only", request=key, decision=decision.revision, expires=decision.expires)


def _run(data, parameters, deadline):
    # Only the interpreter, standard runtime and fixed worker are mounted. Data travels via stdin.
    require(sys.platform == "linux" and hasattr(os, "O_NOFOLLOW") and Path("/usr/bin/bwrap").is_file(),
            "isolation_unavailable")
    prefix = Path(sys.prefix).resolve()
    require(prefix not in (Path("/"), Path.home()), "isolation_unavailable")
    worker = Path(__file__).with_name("_partition_worker.py")
    cmd = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session",
           "--clearenv", "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
           "--symlink", "usr/lib64", "/lib64", "--ro-bind", str(prefix), "/runtime",
           "--ro-bind", str(worker), "/read.py", "--proc", "/proc", "--dev", "/dev",
           "--tmpfs", "/tmp", "--chdir", "/tmp", "--setenv", "OPENBLAS_NUM_THREADS", "1",
           "--setenv", "OMP_NUM_THREADS", "1", "/runtime/bin/python" + str(sys.version_info.major),
           "-IB", "/read.py", *parameters]
    try:
        child = subprocess.run(cmd, input=data, capture_output=True, timeout=_remaining(deadline))
    except subprocess.TimeoutExpired:
        raise CatalogError("time_budget") from None
    except OSError:
        raise CatalogError("isolation_unavailable") from None
    require(child.returncode != 3, "engine_unavailable")
    require(child.returncode == 0 and len(child.stdout) <= 256, "invalid_partition")
    return child.stdout


def _runtime(deadline):
    require(_run(b"", ["--probe"], deadline) == b"ready", "isolation_unavailable")


def check_runtime():
    """Test the actual isolated interpreter without access to a source or a grant."""
    with _unchanged(Path(__file__)):
        _runtime(time.monotonic() + 10)
    return {"engine": "pyarrow-24.0.0", "status": "runtime_ready"}


def _compute(data, request, deadline):
    return Control(**json.loads(_run(data, [request.source.partition, str(request.max_rows)], deadline)))


def _stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


@contextmanager
def _unchanged(path):
    """Observe in-place writes across a read, even on filesystems with coarse timestamps."""
    import ctypes
    import select
    if sys.platform != "linux":
        raise CatalogError("isolation_unavailable")
    try:
        libc = ctypes.CDLL(None)
        watch = libc.inotify_add_watch
        fd = libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
    except (AttributeError, OSError):
        raise CatalogError("isolation_unavailable") from None
    require(fd >= 0, "isolation_unavailable")
    try:
        # IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_DELETE_SELF | IN_MOVE_SELF | IN_DONT_FOLLOW
        flags = 0x2 | 0x4 | 0x8 | 0x400 | 0x800 | 0x02000000
        require(watch(fd, os.fsencode(path), flags) >= 0, "isolation_unavailable")
        events = select.poll()
        events.register(fd, select.POLLIN)
        yield
        # Reject any queued event, including watch loss or overflow. No second file read.
        require(not events.poll(0), "changed_input")
    finally:
        os.close(fd)


def _file_stamp(target):
    try:
        return _stamp(target.path.lstat())
    except OSError:
        raise CatalogError("unavailable") from None


def compare(catalog: Catalog, target: Target, request: Request, current, *, timeout_ms=None) -> dict:
    """Read-only single attempt. A host may reduce the deadline without changing the request."""
    started = time.monotonic()
    deadline = started + _duration(request, timeout_ms) / 1000
    return _compare(catalog, target, request, current, started, deadline)


def _compare(catalog, target, request, current, started, deadline, *, previous=None, meter=None):
    key = ticket(request)
    m = request.source
    # Probe only the empty isolated runtime. No source handles before the latest permission.
    _runtime(deadline)
    grant = _authority(catalog, target, request, current, deadline, previous)
    with _unchanged(target.path):
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(target.path, flags), "rb", buffering=0) as stream:
                before = os.fstat(stream.fileno())
                require(stat.S_ISREG(before.st_mode) and before.st_size == m.size
                        and _stamp(before) == _stamp(target.path.lstat()), "unavailable")
                _authority(catalog, target, request, current, deadline, grant, stamp=fingerprint(_stamp(before)))
                # Never read beyond the approved length, even if the file grows mid-call.
                data = stream.read(m.size)
                if meter is not None:
                    meter(len(data), _stamp(before))
                require(len(data) == m.size and sha256(data).hexdigest() == m.sha256, "changed_input")
                actual = _compute(data, request, deadline)
                require(_stamp(before) == _stamp(os.fstat(stream.fileno())) == _stamp(target.path.lstat()),
                        "changed_input")
        except OSError:
            raise CatalogError("unavailable") from None
        require(actual == request.expected, "control_mismatch")
        result = asdict(actual)
        digest = fingerprint([key, grant.revision, result])
        _authority(catalog, target, request, current, deadline, grant, stamp=fingerprint(_stamp(before)))
        _remaining(deadline)
        return dict(schema="partition-check/1", status="matched", request=key, decision=grant.revision,
                    observed_at=_valid_now(grant), result=result, bytes_read=len(data),
                    elapsed_ms=int((time.monotonic() - started) * 1000), result_digest=digest)
