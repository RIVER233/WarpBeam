"""Offline checks. No test in this module registers a login trigger."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from warpbeam import user_service as service
from warpbeam.cli import parser, run
from warpbeam.contracts import SourceError


class ServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home/"sources.sqlite").touch()

    def test_definition_uses_only_fixed_argv(self):
        spec = service.Definition(self.home, 12)
        self.assertEqual(spec.args[:6], ["-I","-B","-m","warpbeam.cli","--home",str(self.home.resolve())])
        self.assertEqual(spec.args[6:], ["broker","--library-id",spec.channel,"--capacity","12"])
        self.assertRegex(spec.name, r"^WarpBeam-Reader-[0-9a-f]{32}$")
        self.assertNotEqual(spec.name, service.Definition(self.home/"other").name)
        self.assertEqual(spec.name, service.Definition(self.home/".").name)
        self.assertIn("RestrictAddressFamilies=AF_UNIX", spec.unit())
        self.assertIn("NoNewPrivileges=yes", spec.unit())
        self.assertEqual(spec.unit().count("\nExecStart="), 1)

    def test_no_command_or_directive_interpolation(self):
        for value in ["x\n[Service]", "x\rExecStart=", "\x00", "a\tb"]:
            with self.assertRaises(SourceError):
                service.systemd_argument(value)
        for text in ["%TEMP%", "$(Arg0)", '"', r"\\host\share", "//server/lib"]:
            with self.assertRaises(SourceError):
                service.validate_path(text, windows=True)
        self.assertEqual(service.systemd_argument('A %h $HOME "β" \\ end'),
                         '"A %%h $$HOME \\"β\\" \\\\ end"')
        with self.assertRaises(SourceError):
            service.manage(self.home, "not-an-action")
        for value in (True, 0, -1, 257, 3.5, "12"):
            with self.assertRaisesRegex(SourceError, "invalid_capacity"):
                service.Definition(self.home, value)

    def test_systemctl_without_shell_or_inherited_overrides(self):
        backend = service.Systemd(service.Definition(self.home))
        with patch.dict(os.environ, {"SYSTEMD_PAGER":"ignored", "LD_PRELOAD":"ignored"}), \
                patch.object(subprocess,"run",return_value=Mock(returncode=0, stdout="ok")) as invoke:
            self.assertEqual(backend.ctl("show", backend.name), "ok")
        argv = invoke.call_args.args[0]
        opts = invoke.call_args.kwargs
        self.assertEqual(argv[:2], ["/usr/bin/systemctl", "--user"])
        self.assertFalse(opts.get("shell"))
        self.assertNotIn("LD_PRELOAD", opts["env"])
        self.assertNotIn("SYSTEMD_PAGER", opts["env"])
        self.assertNotIn(str(self.home), str(argv))

    @unittest.skipUnless(sys.platform.startswith("linux"), "systemd backend")
    def test_foreign_definitions_and_dropins_never_adopted(self):
        backend=service.Systemd(service.Definition(self.home))
        backend.path=self.home/backend.name
        backend.path.write_text(backend.spec.unit()+"\n# changed\n")
        with patch.object(backend,"ctl") as ctl:
            with self.assertRaisesRegex(SourceError,"service_conflict"):
                backend.remove()
            ctl.assert_not_called()
        backend.path.write_text(backend.spec.unit())
        with patch.object(backend,"ctl",return_value=f"FragmentPath={backend.path}\nDropInPaths=override\nNeedDaemonReload=no"):
            with self.assertRaisesRegex(SourceError,"service_conflict"):
                backend.inspect()
        self.assertTrue(backend.path.is_file())
        path = self.home/"other.service"
        path.symlink_to(backend.path)
        backend.path = path
        with self.assertRaisesRegex(SourceError,"service_conflict"):
            backend.inspect()

    def test_library_mismatch_fails_before_listening(self):
        args=parser().parse_args(["--home",str(self.home),"broker","--library-id","wrong"])
        with patch("warpbeam.host_broker.Broker") as broker:
            with self.assertRaisesRegex(SourceError,"service_conflict"):
                run(args)
            broker.assert_not_called()

    def test_status_and_capacity_are_idempotent(self):
        backend=Mock(backend="test")
        backend.inspect.return_value=(True,8)
        with patch.object(service,"Systemd",return_value=backend), \
             patch.object(service,"Scheduler",return_value=backend), \
             patch.object(service,"responsive",return_value=True):
            result=service.manage(self.home,"enable")
            self.assertTrue(result["running"] and result["autostart"])
            with self.assertRaisesRegex(SourceError,"capacity_changed"):
                service.manage(self.home,"enable",12)
        backend.start.assert_not_called()
        backend.create.assert_not_called()
        backend.enable.assert_not_called()

    def test_failed_initial_start_cannot_leave_autostart(self):
        backend = Mock()
        backend.inspect.side_effect = [None, (False,32), (False,32)]
        backend.start.side_effect = SourceError("service_manager_error")
        with patch.object(service,"Systemd",return_value=backend), \
             patch.object(service,"Scheduler",return_value=backend), \
             patch.object(service,"responsive",return_value=False):
            with self.assertRaisesRegex(SourceError,"service_manager_error"):
                service.manage(self.home,"enable")
        backend.create.assert_called_once_with()
        backend.enable.assert_not_called()
        backend.remove.assert_called_once_with()

    def test_setup_only_enables_service_on_request(self):
        with patch("warpbeam.lifecycle.run", return_value={"profile":"example"}), \
             patch.object(service,"manage",side_effect=SourceError("service_conflict")) as manage:
            argv=["--home",str(self.home),"agent","setup","codex"]
            self.assertEqual(run(parser().parse_args(argv))[1], 0)
            manage.assert_not_called()
            data, code=run(parser().parse_args(argv+["--enable-service"]))
            self.assertNotEqual(code,0)
            self.assertEqual(data, {"profile":"example","service":{"error":"service_conflict"}})
            manage.assert_called_once_with(self.home,"enable")
