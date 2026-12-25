"""Local, owner-initiated export, independent of parser service credentials."""
from importlib.util import find_spec
from pathlib import Path
import json
from queue import SimpleQueue
import subprocess
import threading
import sys

from . import paddle_vl

INSTALL = (
    "在启动 GUI 的 Python 环境中安装匹配的 torch 和 torchvision，"
    "再在 WarpBeam 仓库根目录执行以下命令并重启 GUI。\n\n"
    'python -m pip install ".[paddle]"\n\n'
    "从 Hugging Face 的 PaddlePaddle 主页手动下载以下两个模型的完整文件，"
    "保留目录名，再选择它们的共同父目录。\n"
    f"{paddle_vl.ENGINE}\n{paddle_vl.LAYOUT}\n\n"
    "本地导出使用第一张 GPU，不会自动下载模型、上传 PDF 或修改索引。\n\n"
    "vLLM 可选，Windows 需 WSL Ubuntu。在 Ubuntu 的 ~/.local/share/warpbeam 下准备 "
    "paddle、vllm 两个环境和 models 目录。详见 docs/guides/document-quality.md。"
)


def missing_packages():
    return [name for name in ("paddleocr", "pypdfium2", "transformers", "torch", "torchvision")
            if find_spec(name) is None]


def worker_command():
    args = ["-IBu", "-m", "warpbeam.vllm_local"]
    if sys.platform == "win32":
        return ["wsl.exe", "-d", "Ubuntu", "--cd", "~", "--exec",
                "./.local/share/warpbeam/paddle/bin/python", *args]
    return [sys.executable, *args]


class PaddlePanel:
    def __init__(self, owner, tab):
        import tkinter as tk
        from tkinter import ttk

        self.owner = owner
        self.worker = None
        self.accelerated = False
        self.models = None
        self.missing = missing_packages()
        ttk.Separator(tab).grid(row=9, columnspan=2, sticky="ew", pady=8)
        ttk.Label(tab, text="本地导出", font=("TkDefaultFont", 11, "bold")).grid(
            row=10, column=0, sticky="w")
        bar = ttk.Frame(tab)
        bar.grid(row=10, column=1, sticky="w")
        ttk.Label(bar, text="PaddleOCR-VL-1.8（可选）").pack(side="left", padx=(0, 8))
        self.choose = owner.button(bar, "选择模型目录", self.select_models)
        self.run = owner.button(bar, "选择 PDF 并导出", self.export, style="Primary.TButton")
        self.toggle = owner.button(bar, "启动 vLLM", self.toggle_server)
        owner.root.bind("<Destroy>", self.on_destroy, add="+")
        owner.button(bar, "安装说明", self.help)
        self.status = tk.StringVar(tab)
        ttk.Label(tab, textvariable=self.status, style="Muted.TLabel", wraplength=690).grid(
            row=11, column=1, sticky="w", pady=6)
        self.ready()

    def on_destroy(self, event):
        if event.widget is self.owner.root and self.worker:
            self.worker.stdin.close()

    def toggle_server(self):
        if self.worker:
            self.worker.stdin.close()
            self.toggle.state(["disabled"])
            self.run.state(["disabled"])
            self.status.set("正在停止 vLLM，释放显存…")
            return
        try:
            proc = subprocess.Popen(worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    encoding="utf-8", errors="replace",
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            self.status.set("无法启动本地加速环境，请查看「安装说明」。")
            return
        self.worker = proc
        self.toggle.configure(text="停止 vLLM")
        self.run.state(["disabled"])
        self.choose.state(["disabled"])
        self.status.set("正在启动本机 vLLM，请等待模型加载…")
        events = SimpleQueue()

        def listen():
            with proc.stdout:
                for line in proc.stdout:
                    if line.startswith("WB_"):
                        events.put(line.strip())

        threading.Thread(target=listen, daemon=True).start()

        def poll():
            if proc.poll() is not None:
                stopped = proc.stdin.closed
                proc.stdin.close()
                self.worker = None
                self.accelerated = False
                self.toggle.configure(text="启动 vLLM")
                for button in (self.run, self.choose, self.toggle):
                    button.state(["!disabled"])
                self.status.set("vLLM 已停止，已切回普通导出。" if stopped else
                                "vLLM 未启动或已退出。请检查 Ubuntu、可选环境和显存，参见「安装说明」。")
                return
            if not events.empty() and not proc.stdin.closed:
                event = events.get()
                if event == "WB_READY":
                    self.accelerated = True
                    self.run.state(["!disabled"])
                    self.status.set("vLLM 已就绪 · 使用 Linux 本地模型。导出后请核对公式与上下标。")
                elif event in ("WB_DONE", "WB_ERROR"):
                    self.toggle.state(["!disabled"])
                    self.run.state(["!disabled"])
                    self.status.set(f"vLLM 已导出 {self.target}，请复核。" if event == "WB_DONE"
                                    else "vLLM 导出失败，请检查本地路径、权限、模型和显存。")
            self.owner.root.after(300, poll)

        self.owner.root.after(300, poll)

    def help(self):
        self.owner.dialog.showinfo("安装 PaddleOCR-VL-1.8", INSTALL, parent=self.owner.root)

    def ready(self):
        if self.missing:
            self.status.set("未安装 " + "、".join(self.missing) + "。请查看「安装说明」，不会自动下载。")
        elif not self.models:
            self.status.set("请选择两个模型的共同父目录。仅导出本地 JSON，不修改知识库。")
        else:
            try:
                paddle_vl.check_models(self.models)
            except FileNotFoundError as exc:
                self.status.set(f"缺少模型文件 {exc.filename}，请按「安装说明」手动下载。")
            else:
                self.status.set(f"模型目录：{self.models} · 仅导出 JSON，不修改知识库")
                return True
        return False

    def select_models(self):
        if self.missing:
            self.help()
            return
        from tkinter import filedialog
        folder = filedialog.askdirectory(parent=self.owner.root, title="选择两个模型的共同父目录",
                                         mustexist=True)
        if folder:
            self.models = Path(folder)
            return self.ready()
        return False

    def export(self):
        if not self.accelerated and not self.ready() and not self.select_models():
            return
        from tkinter import filedialog
        root = self.owner.root
        source = filedialog.askopenfilename(parent=root, title="选择本地 PDF", filetypes=[("PDF", "*.pdf")])
        if not source:
            return
        target = filedialog.asksaveasfilename(parent=root, title="导出到新文件", defaultextension=".json",
                                              initialfile=Path(source).stem + ".json", confirmoverwrite=False)
        if not target:
            return
        if Path(target).exists():
            self.status.set("文件已存在，请选择新的文件名。原文件未改动。")
            return
        if self.accelerated:
            self.worker.stdin.write(json.dumps([source, target]) + "\n")
            self.worker.stdin.flush()
            self.target = target
            self.run.state(["disabled"])
            self.toggle.state(["disabled"])
            self.status.set("vLLM 正在本地解析 PDF…")
            return
        # Keep model imports, offline flags and GPU allocations out of the GUI.
        job = subprocess.Popen(
            [sys.executable, "-P", "-m", "warpbeam.paddle_vl", source, target, "--models", str(self.models)],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.run.state(["disabled"])
        self.choose.state(["disabled"])
        self.toggle.state(["disabled"])
        self.status.set("正在本地解析 PDF，请等待导出完成。")

        def poll():
            if job.poll() is None:
                root.after(400, poll)
                return
            self.run.state(["!disabled"])
            self.choose.state(["!disabled"])
            self.toggle.state(["!disabled"])
            if job.returncode == 0:
                self.status.set(f"已导出 {target}。请用 quota local --result-file 预览后再应用。")
            else:
                self.status.set("导出失败。请检查模型、GPU、PDF 和输出权限，或查看「安装说明」。")

        root.after(400, poll)
