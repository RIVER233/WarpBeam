"""Local owner-side MCP broker. The bridge transmits bounded bytes, never pickle."""
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import struct
import sys
import threading
from multiprocessing.connection import Client, Listener

from . import clients
from .contracts import SourceError
from .store import SourceStore


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS host_bindings(
        id TEXT PRIMARY KEY, host TEXT NOT NULL, recipient TEXT, parent TEXT)""")


def _hash(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pin(executable, script=None):
    if not executable:
        raise SourceError("host_required")
    exe = Path(executable).resolve(strict=True)
    if not exe.is_file() or not os.access(exe, os.X_OK):
        raise SourceError("invalid_host")
    runtime = exe.stem.lower()
    if runtime in {"bash", "sh", "dash", "cmd", "powershell", "pwsh"}:
        raise SourceError("invalid_host")
    if (runtime in ("node", "nodejs") or runtime.startswith("python")) and not script:
        raise SourceError("host_script_required")
    result = dict(exe=str(exe), digest=_hash(exe))
    if script:
        entry = Path(script).resolve(strict=True)
        if not entry.is_file():
            raise SourceError("invalid_host")
        result.update(script=str(entry), script_digest=_hash(entry))
    return json.dumps(result, sort_keys=True)


def _peer(conn):
    """Get bridge PID from the kernel, then examine its direct parent."""
    if os.name == "nt":
        import psutil
        import win32pipe
        proc = psutil.Process(win32pipe.GetNamedPipeClientProcessId(conn.fileno()))
        parent = proc.parent()
        user = psutil.Process().username()
        # Windows venv redirects through its own python.exe. Only accept the
        # exact local redirector and the isolated WarpBeam bridge command.
        if (parent and sys.prefix != sys.base_prefix
                and Path(parent.exe()) == Path(sys.executable).with_name("python.exe")
                and parent.username() == user
                and parent.cmdline()[1:5] == ["-I", "-m", "warpbeam.cli", "bridge"]
                and proc.cmdline()[1:] == parent.cmdline()[1:]):
            parent = parent.parent()
        if not parent or proc.username() != user or parent.username() != user:
            raise SourceError("wrong_host")
        return Path(parent.exe()), parent.cmdline(), parent.pid, parent.create_time()
    with socket.fromfd(conn.fileno(), socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != os.getuid():
        raise SourceError("wrong_host")
    def fields(p):
        return (p/"stat").read_bytes().rsplit(b") ", 1)[1].split()
    parent = Path("/proc") / fields(Path("/proc") / str(pid))[1].decode()
    if parent.stat().st_uid != uid:
        raise SourceError("wrong_host")
    argv = [os.fsdecode(s) for s in (parent/"cmdline").read_bytes().split(b"\0")]
    return parent/"exe", argv, parent.name, fields(parent)[19]


def verify(conn, encoded):
    expected = json.loads(encoded)
    exe, argv, pid, created = _peer(conn)
    if (exe.resolve(strict=True) != Path(expected["exe"]) or
            _hash(exe) != expected["digest"]):
        raise SourceError("wrong_host")
    if "script" in expected:
        if (len(argv) < 2 or not Path(argv[1]).is_absolute()
                or Path(argv[1]).resolve(strict=True) != Path(expected["script"])
                or _hash(argv[1]) != expected["script_digest"]):
            raise SourceError("wrong_entry")
    if _peer(conn)[2:] != (pid, created):
        raise SourceError("wrong_host")
    return pid, created


def channel(home):
    return hashlib.sha256(os.fsencode(home.resolve())).hexdigest()[:32]


def _address(name):
    clients.server_name(name)
    if os.name == "nt":
        return "\\\\.\\pipe\\WarpBeam-" + name
    folder = Path("/tmp")/f"warpbeam-broker-{os.getuid()}"
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise SourceError("unsafe_credential_store")
    return str(folder/name)


def command(home, key):
    exe = Path(sys.executable)
    if os.name == "nt":
        exe = exe.with_name("python.exe")
    return [str(exe), "-I", "-m", "warpbeam.cli", "bridge", channel(home), key]


def responsive(name):
    """A data-free readiness request. There are no IPC lifecycle commands."""
    try:
        with Client(_address(name)) as conn:
            conn.send_bytes(b"?health")
            return conn.poll(.5) and conn.recv_bytes(8) == b"ready"
    except (EOFError, OSError, ValueError):
        return False


def bridge(name, key):
    from .service import MAX_FRAME
    clients.server_name(key)
    with Client(_address(name)) as conn:
        if os.name == "nt":
            import psutil
            import win32pipe
            pid = win32pipe.GetNamedPipeServerProcessId(conn.fileno())
            if psutil.Process(pid).username() != psutil.Process().username():
                raise SourceError("host_denied")
        conn.send_bytes(key.encode())
        if conn.recv_bytes(8) != b"ready":
            raise SourceError("host_denied")
        while line := sys.stdin.buffer.readline(MAX_FRAME+1):
            if len(line) > MAX_FRAME:
                raise SourceError("invalid_request")
            conn.send_bytes(line)
            data = conn.recv_bytes(16*1024*1024)
            if data != b"-":
                sys.stdout.buffer.write(data + b"\n")
                sys.stdout.buffer.flush()


class Broker:
    def __init__(self, home, capacity=32):
        self.home = home.resolve()
        self.address = _address(channel(home))
        self.closed = threading.Event()
        self.slots = threading.BoundedSemaphore(capacity + 8)
        self.sessions = threading.BoundedSemaphore(capacity)
        self.instance = None
        self.listener = None

    def start(self):
        if self.listener:
            return self
        if os.name == "nt":
            try:
                import win32pipe, psutil, win32event, win32api
                self.instance = win32event.CreateMutex(None, False, "Local\\WarpBeam-" + channel(self.home))
                if win32api.GetLastError() == 183:
                    self.instance.Close()
                    self.instance = None
                    raise SourceError("broker_running")
            except ImportError:
                raise SourceError("broker_dependencies") from None
        elif not sys.platform.startswith("linux"):
            raise SourceError("broker_dependencies")
        else:
            lock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                lock.bind("\0warpbeam-" + str(os.getuid()) + "-" + channel(self.home))
            except OSError:
                lock.close()
                raise SourceError("broker_running") from None
            self.instance = lock
        if os.name != "nt" and os.path.lexists(self.address):
            if not stat.S_ISSOCK(os.lstat(self.address).st_mode):
                raise SourceError("unsafe_credential_store")
            try:
                with Client(self.address):
                    raise SourceError("broker_running")
            except ConnectionRefusedError:
                os.unlink(self.address)
        self.listener = Listener(self.address, backlog=16)
        threading.Thread(target=self._listen, daemon=True).start()
        return self

    def _listen(self):
        while not self.closed.is_set():
            try:
                conn = self.listener.accept()
            except (OSError, ValueError):
                self.closed.set()
                return
            if self.closed.is_set() or not self.slots.acquire(False):
                conn.close()
            else:
                threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def close(self):
        self.closed.set()
        if self.listener:
            try:
                with Client(self.address):
                    pass
            except OSError:
                pass
            self.listener.close()
        if self.instance is not None:
            self.instance.Close() if os.name == "nt" else self.instance.close()
            self.instance = None

    def _serve(self, conn):
        from .mcp import Session, encode_reply, error
        from .pairing import Reader
        from .service import Service, decode, MAX_FRAME
        reader = None
        admitted = False
        try:
            if not conn.poll(5):
                return
            raw_key = conn.recv_bytes(32)
            if raw_key == b"?health":
                conn.send_bytes(b"ready")
                return
            admitted = self.sessions.acquire(False)
            if not admitted:
                return
            key = raw_key.decode("ascii")
            clients.server_name(key)
            with SourceStore(self.home, readonly=True).connect() as db:
                row = db.execute("SELECT host FROM host_bindings WHERE id=?", (key,)).fetchone()
            if not row:
                return
            identity = verify(conn, row[0])
            reader = Reader(self.home, key, verified=row[0])
            with Service(self.home, pool=True) as service:
                session = Session(service, reader.token)
                conn.send_bytes(b"ready")
                while not self.closed.is_set():
                    if not conn.poll(1):
                        continue
                    raw = conn.recv_bytes(MAX_FRAME)
                    if self.closed.is_set() or _peer(conn)[2:] != identity:
                        return
                    try:
                        msg = decode(raw)
                    except (ValueError, RecursionError):
                        reply = error(-32700, "Parse error")
                    else:
                        reply = reader.dispatch(session, msg)
                    data = b"-" if reply is None else encode_reply(reply)
                    if self.closed.is_set():
                        return
                    if reply is not None:
                        reader.check()
                    conn.send_bytes(data)
        except Exception:
            # Never reveal process, path or database details to unverified callers.
            return
        finally:
            conn.close()
            self.slots.release()
            if admitted:
                self.sessions.release()
            if reader:
                reader.close()
