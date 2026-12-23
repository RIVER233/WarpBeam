"""Opt-in per-user services. No shell, command templates, or remote control API."""
from pathlib import Path
import os
import re
import stat
import subprocess
import sys
import time

from .contracts import SourceError
from .host_broker import channel, responsive

ACTIONS = ("status", "enable", "start", "stop", "restart", "disable")
DEFAULT_LIMIT = 32


def validate_path(path, windows=False):
    text = str(path)
    if (not text or any(ord(c) < 32 or ord(c) == 127 for c in text)
            or (windows and ('"' in text or "%" in text or "$(" in text
                             or text.startswith(("\\\\", "//"))))):
        raise SourceError("unsafe_service_path")
    return text


def systemd_argument(value):
    # A single systemd word. Escape specifiers, variable expansion and C escapes.
    return '"' + (validate_path(value).replace("\\", "\\\\").replace('"', '\\"')
                  .replace("%", "%%").replace("$", "$$")) + '"'


def limit(value):
    if type(value) is not int or not 1 <= value <= 256:
        raise SourceError("invalid_capacity")
    return value


class Definition:
    def __init__(self, home, capacity=DEFAULT_LIMIT):
        validate_path(home, os.name == "nt")
        self.home = Path(home).resolve()
        self.channel = channel(self.home)
        self.name = "WarpBeam-Reader-" + self.channel
        self.capacity = limit(capacity)
        self.windows = os.name == "nt"
        exe = Path(sys.executable).absolute()  # Preserve the selected virtual environment.
        if self.windows:
            exe = exe.with_name("pythonw.exe")
        self.exe = validate_path(exe, self.windows)
        self.args = ["-I", "-B", "-m", "warpbeam.cli", "--home",
                     validate_path(self.home, self.windows), "broker",
                     "--library-id", self.channel, "--capacity", str(self.capacity)]

    def unit(self):
        command = " ".join(map(systemd_argument, [self.exe, *self.args]))
        return f"""[Unit]
Description=WarpBeam local reader {self.channel}
StartLimitIntervalSec=60
StartLimitBurst=3

[Service]
Type=exec
ExecStart={command}
Restart=on-failure
RestartSec=4
TimeoutStopSec=10
UMask=0077
NoNewPrivileges=yes
RestrictAddressFamilies=AF_UNIX
TasksMax={self.capacity + 32}
LimitNOFILE={max(512, self.capacity * 16)}
StandardInput=null

[Install]
WantedBy=default.target
"""


class Systemd:
    backend = "systemd-user"

    def __init__(self, spec):
        self.spec = spec
        self.name = spec.name + ".service"
        self.path = Path.home()/".config"/"systemd"/"user"/self.name

    def ctl(self, *args):
        # Never follow a PATH override or run a pager, shell or password helper.
        env = {k: os.environ[k] for k in ("HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
               if k in os.environ}
        result = subprocess.run(["/usr/bin/systemctl", "--user", "--no-pager", "--no-ask-password", *args],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
                                env=env)
        if result.returncode:
            raise SourceError("service_manager_error")
        return result.stdout.strip()

    def inspect(self):
        if not os.path.lexists(self.path):
            return None
        info = self.path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o022 or info.st_size > 16384 or info.st_nlink != 1):
            raise SourceError("service_conflict")
        if self.path.parent.resolve() != self.path.parent:
            raise SourceError("service_conflict")
        data = self.path.read_bytes().decode("utf8")
        match = re.search(r' "--capacity" "([0-9]{1,3})"\n', data)
        if not match or data != Definition(self.spec.home, int(match[1])).unit():
            raise SourceError("service_conflict")
        self.verify_loaded()
        state = self.ctl("show", self.name, "-p", "UnitFileState", "--value")
        if state not in ("enabled", "disabled"):
            raise SourceError("service_conflict")
        return state == "enabled", int(match[1])

    def verify_loaded(self):
        props = dict(line.split("=", 1) for line in self.ctl(
            "show", self.name, "-p", "FragmentPath,DropInPaths,NeedDaemonReload").splitlines() if "=" in line)
        if (props.get("FragmentPath") != str(self.path) or props.get("DropInPaths")
                or props.get("NeedDaemonReload") != "no"):
            raise SourceError("service_conflict")

    def create(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.path.parent.stat()
        if (self.path.parent.resolve() != self.path.parent or info.st_uid != os.getuid()
                or info.st_mode & 0o022):
            raise SourceError("unsafe_service_path")
        # Reject shadowing a unit already supplied elsewhere.
        if self.ctl("show", self.name, "-p", "LoadState", "--value") != "not-found":
            raise SourceError("service_conflict")
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf8") as stream:
            stream.write(self.spec.unit())
        self.ctl("daemon-reload")
        self.verify_loaded()

    def enable(self):
        self.ctl("enable", self.name)

    def start(self):
        self.ctl("start", self.name)

    def stop(self):
        self.ctl("stop", self.name)

    def remove(self):
        if self.inspect() is None:
            return
        self.ctl("disable", self.name)
        self.path.unlink()
        self.ctl("daemon-reload")


class Scheduler:
    backend = "windows-user-task"

    def __init__(self, spec):
        import win32api
        import win32com.client
        import win32security
        import pywintypes
        self.error = pywintypes.com_error
        self.spec = spec
        self.service = win32com.client.Dispatch("Schedule.Service")
        self.service.Connect()
        self.folder = self.service.GetFolder("\\")
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
        sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        self.sid = win32security.ConvertSidToStringSid(sid)
        self.name = spec.name + "-" + self.sid
        self.description = "WarpBeam local reader " + spec.channel

    def task(self):
        try:
            return self.folder.GetTask(self.name)
        except self.error as exc:
            if exc.hresult == -2147024894 or (exc.excepinfo and exc.excepinfo[5] == -2147024894):
                return None
            raise

    def inspect(self):
        import win32security
        def same_user(value):
            if not value:
                return False
            if value == self.sid:
                return True
            sid = win32security.LookupAccountName(None, value)[0]
            return win32security.ConvertSidToStringSid(sid) == self.sid
        task = self.task()
        if task is None:
            return None
        definition = task.Definition
        if (definition.RegistrationInfo.Description != self.description
                or definition.Actions.Count != 1 or definition.Triggers.Count != 1
                or definition.Principal.LogonType != 3 or definition.Principal.RunLevel != 0
                or not same_user(definition.Principal.UserId)):
            raise SourceError("service_conflict")
        action, trigger = definition.Actions.Item(1), definition.Triggers.Item(1)
        if (action.Type != 0 or trigger.Type != 9 or not same_user(trigger.UserId)
                or Path(action.Path) != Path(self.spec.exe)
                or Path(action.WorkingDirectory) != Path(self.spec.exe).parent):
            raise SourceError("service_conflict")
        match = re.search(r" --capacity ([0-9]{1,3})$", action.Arguments)
        if not match or action.Arguments != subprocess.list2cmdline(
                Definition(self.spec.home, int(match[1])).args):
            raise SourceError("service_conflict")
        return bool(trigger.Enabled and task.Enabled), int(match[1])

    def create(self):
        definition = self.service.NewTask(0)
        definition.RegistrationInfo.Description = self.description
        definition.Principal.UserId = self.sid
        definition.Principal.LogonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
        definition.Principal.RunLevel = 0
        settings = definition.Settings
        settings.DisallowStartIfOnBatteries = False
        settings.StopIfGoingOnBatteries = False
        settings.ExecutionTimeLimit = "PT0S"
        settings.AllowDemandStart = True
        settings.MultipleInstances = 2  # IgnoreNew
        settings.RestartInterval = "PT1M"
        settings.RestartCount = 3
        trigger = definition.Triggers.Create(9)
        trigger.UserId = self.sid
        trigger.Enabled = False
        action = definition.Actions.Create(0)
        action.Path = self.spec.exe
        action.WorkingDirectory = str(Path(self.spec.exe).parent)
        action.Arguments = subprocess.list2cmdline(self.spec.args)
        self.folder.RegisterTaskDefinition(self.name, definition, 2, self.sid, None, 3)

    def enable(self):
        definition = self.task().Definition
        definition.Triggers.Item(1).Enabled = True
        definition.Settings.Enabled = True
        self.folder.RegisterTaskDefinition(self.name, definition, 4, self.sid, None, 3)

    def start(self):
        self.task().Run(None)

    def stop(self):
        task = self.task()
        if task.State in (2, 4):
            task.Stop(0)

    def remove(self):
        if self.inspect() is not None:
            self.folder.DeleteTask(self.name, 0)


def _wait(spec, expected):
    for _ in range(70):
        if responsive(spec.channel) == expected:
            return
        time.sleep(.1)
    raise SourceError("service_timeout")


def manage(home, action, capacity=None):
    if action not in ACTIONS or (capacity is not None and action not in ("enable","start")):
        raise SourceError("invalid_arguments")
    spec = Definition(home, DEFAULT_LIMIT if capacity is None else capacity)
    if not spec.windows and not sys.platform.startswith("linux"):
        raise SourceError("service_unsupported")
    try:
        backend = Scheduler(spec) if spec.windows else Systemd(spec)
        record = backend.inspect()
        live = responsive(spec.channel)
        if action in ("enable", "start", "restart"):
            if not (spec.home/"sources.sqlite").is_file() or (spec.home/"sources.sqlite").is_symlink():
                raise SourceError("missing")
            if not Path(spec.exe).is_file():
                raise SourceError("service_interpreter")
            if not record:
                if live:
                    raise SourceError("broker_running")
                if action == "restart":
                    raise SourceError("missing")
                backend.create()
            elif capacity is not None and capacity != record[1]:
                raise SourceError("capacity_changed")
            try:
                current = backend.inspect()
                if not current:
                    raise SourceError("service_conflict")
                if action == "restart":
                    backend.stop()
                    _wait(spec, False)
                if not live or action == "restart":
                    backend.start()
                _wait(spec, True)
                # Authorize future launches only after a successful first start.
                if action == "enable" and not current[0]:
                    backend.enable()
                    updated = backend.inspect()
                    if not updated or not updated[0]:
                        raise SourceError("service_manager_error")
                    _wait(spec, True)
            except Exception:
                if not record and backend.inspect():
                    backend.stop()
                    backend.remove()
                raise
        elif action in ("disable", "stop") and record:
            backend.stop()
            _wait(spec, False)
            if action == "disable":
                backend.remove()
        record = backend.inspect()
        return dict(backend=backend.backend, installed=bool(record),
                    autostart=bool(record and record[0]), running=responsive(spec.channel),
                    capacity=record[1] if record else None)
    except SourceError:
        raise
    except (ImportError, OSError, subprocess.SubprocessError, ValueError):
        raise SourceError("service_manager_error") from None
    except Exception:
        if not spec.windows:
            raise
        raise SourceError("service_manager_error") from None
