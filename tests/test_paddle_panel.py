"""Headless checks for the optional GUI export path."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from warpbeam import paddle_panel, paddle_vl


class PaddlePanelTests(unittest.TestCase):
    def setUp(self):
        self.panel = paddle_panel.PaddlePanel.__new__(paddle_panel.PaddlePanel)
        self.panel.owner = Mock()
        self.panel.worker = None
        self.panel.accelerated = False
        self.panel.status = Mock()
        self.panel.choose = Mock()
        self.panel.run = Mock()
        self.panel.toggle = Mock()
        self.panel.missing = []
        self.panel.models = None

    @patch("warpbeam.paddle_panel.subprocess.Popen")
    def test_missing_dependency_explains_install_without_launch(self, launch):
        with patch.object(paddle_panel, "find_spec", return_value=None):
            self.panel.missing = paddle_panel.missing_packages()
        self.panel.export()
        help_text = self.panel.owner.dialog.showinfo.call_args.args[1]
        self.assertIn(".[paddle]", help_text)
        self.assertIn(paddle_vl.LAYOUT, help_text)
        launch.assert_not_called()

    @patch("warpbeam.paddle_panel.subprocess.Popen")
    def test_local_only_and_no_overwrite(self, launch):
        ui = Mock()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"tkinter": ui}):
            root = self.panel.models = Path(tmp)
            ui.filedialog.askdirectory.return_value = str(root)
            self.panel.export()
            launch.assert_not_called()
            self.assertIn("model.safetensors", self.panel.status.set.call_args.args[0])
            for name in (paddle_vl.ENGINE, paddle_vl.LAYOUT):
                (root / name).mkdir()
                (root / name / "model.safetensors").touch()
            source, target = str(root / "a b.pdf"), str(root / "new.json")
            ui.filedialog.askopenfilename.return_value = source
            ui.filedialog.asksaveasfilename.return_value = str(root)
            self.panel.export()
            launch.assert_not_called()
            ui.filedialog.asksaveasfilename.return_value = target
            self.panel.export()
            self.assertEqual(launch.call_args.args[0][-5:],
                             ["warpbeam.paddle_vl", source, target, "--models", str(root)])
            self.panel.run.state.assert_called_with(["disabled"])
            launch.return_value.returncode = 1
            self.panel.owner.root.after.call_args.args[1]()
            self.panel.run.state.assert_called_with(["!disabled"])
            self.assertIn("失败", self.panel.status.set.call_args.args[0])

    @patch("warpbeam.paddle_panel.threading.Thread")
    @patch("warpbeam.paddle_panel.subprocess.Popen")
    def test_start_failure_returns_to_plain_export(self, launch, thread):
        self.assertIsNone(self.panel.worker)
        self.assertFalse(self.panel.accelerated)
        self.panel.toggle_server()
        command = launch.call_args.args[0]
        self.assertEqual(command[-1], "warpbeam.vllm_local")
        self.assertNotIn("--home", command)
        job = launch.return_value
        job.poll.return_value = 1
        job.stdin.closed = False
        self.panel.owner.root.after.call_args.args[1]()
        self.assertIsNone(self.panel.worker)
        self.assertFalse(self.panel.accelerated)
        self.panel.run.state.assert_called_with(["!disabled"])
        self.assertIn("安装说明", self.panel.status.set.call_args.args[0])

    def test_stop_only_closes_own_pipe(self):
        job = self.panel.worker = Mock()
        self.panel.toggle_server()
        job.stdin.close.assert_called_once()
        job.kill.assert_not_called()
        job.terminate.assert_not_called()

    @patch("warpbeam.paddle_panel.subprocess.Popen")
    def test_accelerated_export_uses_private_pipe(self, launch):
        import json
        ui = Mock()
        self.panel.worker = Mock()
        self.panel.accelerated = True
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"tkinter": ui}):
            target = str(Path(tmp) / "output.json")
            ui.filedialog.askopenfilename.return_value = "D:\\论文 & a.pdf"
            ui.filedialog.asksaveasfilename.return_value = target
            self.panel.export()
            launch.assert_not_called()
            self.assertEqual(json.loads(self.panel.worker.stdin.write.call_args.args[0]),
                             ["D:\\论文 & a.pdf", target])
            self.panel.toggle.state.assert_called_with(["disabled"])

    @patch("warpbeam.paddle_panel.subprocess.Popen", side_effect=FileNotFoundError)
    def test_missing_wsl_keeps_export_available(self, launch):
        self.panel.toggle_server()
        self.assertIn("安装说明", self.panel.status.set.call_args.args[0])
        self.assertIsNone(self.panel.worker)
        self.panel.run.state.assert_not_called()
