"""Local owner UI. No HTTP listener and no model calls."""
from datetime import datetime
import sqlite3
import time

from . import access, clients
from .contracts import SourceError

PALETTE = {
    "brand_bg": "#0f2b36",
    "brand_fg": "#ffffff",
    "brand_sub": "#a5ddd1",
    "canvas": "#f4f7f8",
    "surface": "#ffffff",
    "code_bg": "#edf5f5",
    "ink": "#14262e",
    "muted": "#475c66",
    "accent": "#0d6e6e",
    "accent_hover": "#0a5656",
    "danger": "#b42318",
    "danger_hover": "#8f1b12",
    "info_bg": "#e6f4f4",
    "info_fg": "#0f3d3e",
    "ok_bg": "#e7f6ee",
    "ok_fg": "#0d4d2c",
    "warn_bg": "#fef4e6",
    "warn_fg": "#7a4100",
    "err_bg": "#fdecec",
    "err_fg": "#8a1c1c",
}

ERROR_GUIDANCE = {
    "service_conflict": "系统服务定义与当前安装不符。为保护已有配置，已停止操作。请从原安装检查服务。",
    "service_manager_error": "无法访问用户服务。请检查 Windows 任务计划程序或 Linux 用户级 systemd。",
    "capacity_changed": "并发上限已变更。请先刷新；调整上限需要移除服务后重新启用。",
    "service_timeout": "代理未按时响应。请刷新检查状态，再检查系统服务日志。",
    "unsafe_service_path": "安装或数据库路径包含不安全的字符，或配置目录权限不符合要求。",
    "invalid_capacity": "并发上限应为 1 到 256 之间的整数。",
    "service_interpreter": "此环境缺少后台 Python 解释器。请从完整的安装环境启动。",
    "invalid_host": "请选择可信的宿主可执行文件。委派目标需与宿主不同。",
    "host_required": "请选择实际启动 MCP 的程序。脚本启动器请指定解释器和入口脚本。",
    "host_script_required": "请同时选择 Node 程序和实际的入口脚本。",
    "select_documents": "请选取 1 到 128 篇文档。",
    "credential_unavailable": "无法访问凭据。请核对系统账户和凭据库，Windows 需要 pywin32。",
    "empty_library": "请先向资料库导入文档，再选择要共享的范围。",
    "scope_changed": "范围或文档版本已变化，请刷新后重新核对。",
    "broker_dependencies": "此系统暂不支持本机代理，Windows 需要 pywin32 和 psutil。",
    "broker_running": "本机代理已启动，请使用原窗口。",
    "invalid_event": "项目标识限字母、数字、点、下划线和短横线，需以字母或数字开头。",
    "invalid_identity": "名称格式无效：Agent、知识域和文档 ID 仅支持 ASCII 字母、数字及 . _ -（不能含空格或路径字符），长度 1–128。",
    "invalid_grant": "授权参数无效：请确认角色为 reader 或 manager，有效期为 1–1440 分钟，文档 ID 不超过 128 个。",
    "invalid_ttl": "有效期无效：请输入 1–1440 之间的整数（单位：分钟）。",
    "invalid_profile": "该授权已撤销、过期，或本地凭据文件不可用。请重新签发授权并更新客户端配置。",
    "invalid_target": "不支持的目标客户端，请在下拉列表中重新选择。",
    "invalid_client_config": "目标客户端配置文件无法解析或为符号链接，已中止写入以保护原有配置。请检查该文件格式，或改用「复制配置」手动合并。",
    "manual_merge_required": "该客户端配置不支持自动合并（或需要在客户端设置页添加）。请点击「复制配置」手动合并，保留现有条目。",
    "unauthorized": "本地凭据已失效或未授权，请重新签发授权。",
    "denied": "当前角色或文档范围不允许执行此操作。",
    "conflict": "目标文档已有新版本，当前变更申请已冲突失效。请刷新列表查看最新状态。",
    "missing": "所选授权或待审批记录已不存在（可能已被处理或过期），请点击刷新。",
    "queue_full": "该授权的待审批队列已满（上限 50 条），请先审批或拒绝现有申请。",
    "no_selection": "请先在列表中选择一条记录。",
    "review_required": "请先点击待审批记录并核对完整变更内容，再执行批准或拒绝。",
}

PROBE_GUIDANCE = {
    "invalid_profile": "连接检测未通过：该授权已撤销、过期或凭据文件缺失。请重新签发授权。",
    "unauthorized": "连接检测未通过：本地授权已失效，请重新签发授权。",
    "executable_not_found": "连接检测未通过：找不到配置中的 Python 解释器。请重新注册配置或检查虚拟环境路径。",
    "package_not_installed": "连接检测未通过：当前 Python 隔离环境未安装 warpbeam 包。请在该环境中运行 pip install . 后重试。",
    "timeout": "连接检测超时：本地 MCP 服务未在规定时间内响应，请检查磁盘锁或数据库状态。",
    "stderr_not_empty": "连接检测未通过：MCP 服务向 stderr 输出了额外日志，可能干扰 stdio 协议。",
    "handshake_failed": "连接检测未通过：未收到完整的 MCP initialize / tools/list 响应。",
    "mcp_error": "连接检测未通过：MCP 服务返回协议错误。",
    "process_failed": "连接检测未通过：MCP 服务进程异常退出，请检查知识库目录权限。",
    "spawn_failed": "连接检测未通过：无法启动本地 MCP 进程，请检查解释器执行权限。",
}


def format_error(exc):
    if isinstance(exc, SourceError):
        code = str(exc)
        return ERROR_GUIDANCE.get(code, f"操作失败（{code}）。请检查输入参数或刷新列表后重试。")
    if isinstance(exc, ValueError):
        return ERROR_GUIDANCE["invalid_ttl"]
    if isinstance(exc, sqlite3.Error):
        return "数据库暂不可用或被占用，请稍后重试并确认知识库目录可写。"
    if isinstance(exc, OSError):
        return f"文件或目录访问失败（{exc.strerror or exc}），请检查目录权限与路径是否存在。"
    return "操作未完成，请检查输入参数、目录权限和数据库状态。"


def launch(home):
    try:
        import tkinter as tk
    except ImportError:
        raise SourceError("tk_unavailable") from None
    try:
        root = tk.Tk()
    except tk.TclError:
        raise SourceError("display_unavailable") from None
    Panel(root, home)
    root.mainloop()


class Panel:
    def __init__(self, root, home, config_paths=None):
        import tkinter as tk
        from tkinter import ttk, messagebox
        self.root, self.home, self.dialog = root, home, messagebox
        self.config_paths = dict(config_paths or {})
        self.reviewed = None
        root.title("WarpBeam · 配置与权限")
        root.minsize(900, 640)
        root.configure(bg=PALETTE["canvas"])

        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        if root.tk.call("tk", "windowingsystem") == "win32":
            from tkinter import font
            for name in ("TkDefaultFont", "TkTextFont", "TkHeadingFont"):
                font.nametofont(name).configure(family="Microsoft YaHei UI", size=10)
        style.configure("TNotebook", borderwidth=0, background=PALETTE["canvas"])
        style.configure("TNotebook.Tab", padding=(12, 8), borderwidth=0)
        style.map("TNotebook.Tab", background=[("selected","#d7efeb"),("!selected","#e9eef0")],
                  foreground=[("selected","#065d58"),("!selected",PALETTE["muted"])])
        style.configure("TFrame", background=PALETTE["canvas"])
        style.configure("Card.TFrame", background=PALETTE["surface"])
        style.configure("TLabel", background=PALETTE["canvas"], foreground=PALETTE["ink"])
        style.configure("Card.TLabel", background=PALETTE["surface"], foreground=PALETTE["ink"])
        style.configure("Muted.TLabel", background=PALETTE["canvas"], foreground=PALETTE["muted"])
        style.configure("CardMuted.TLabel", background=PALETTE["surface"], foreground=PALETTE["muted"])
        style.configure("Treeview", rowheight=29, background=PALETTE["surface"],
                        fieldbackground=PALETTE["surface"], foreground=PALETTE["ink"])
        style.configure("Treeview", borderwidth=0, rowheight=34)
        style.map("Treeview", background=[("selected","#daf1ed")], foreground=[("selected","#0b514e")])
        style.configure("Treeview.Heading", padding=(8, 7), relief="flat", background="#e9eff2",
                        foreground="#385561", borderwidth=0)
        style.configure("TButton", padding=(11, 7), relief="flat", background="#e3ecef",
                        foreground=PALETTE["ink"], borderwidth=0)
        style.map("TButton", background=[("active","#d0e3e8")],foreground=[("disabled","#778992")])
        style.configure("Primary.TButton", padding=(12, 6),
                        background=PALETTE["accent"], foreground=PALETTE["brand_fg"])
        style.map("Primary.TButton",
                  background=[("active", PALETTE["accent_hover"]), ("pressed", PALETTE["accent_hover"])],
                  foreground=[("active", PALETTE["brand_fg"])])
        style.configure("Danger.TButton", padding=(10, 6),
                        background=PALETTE["danger"], foreground=PALETTE["brand_fg"])
        style.map("Danger.TButton",
                  background=[("active", PALETTE["danger_hover"]), ("pressed", PALETTE["danger_hover"])],
                  foreground=[("active", PALETTE["brand_fg"])])

        header = tk.Frame(root, bg=PALETTE["brand_bg"], padx=22, pady=14)
        header.pack(fill="x")
        head_left = tk.Frame(header, bg=PALETTE["brand_bg"])
        head_left.pack(side="left", fill="x", expand=True)
        tk.Label(head_left, text="WarpBeam  ·  配置与权限",
                 bg=PALETTE["brand_bg"], fg=PALETTE["brand_fg"],
                 font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
        tk.Label(head_left, text=f"知识库目录：{home}",
                 bg=PALETTE["brand_bg"], fg=PALETTE["brand_sub"]).pack(anchor="w", pady=(2, 0))
        self.summary_var = tk.StringVar(root, value="有效授权 0 · 待审批 0")
        tk.Label(header, textvariable=self.summary_var,
                 bg="#194252", fg=PALETTE["brand_fg"], padx=12, pady=6).pack(side="right", anchor="center")

        self.book = ttk.Notebook(root)
        self.book.pack(fill="both", expand=True, padx=16, pady=12)
        grants = ttk.Frame(self.book, padding=12)
        review = ttk.Frame(self.book, padding=12)
        from .host_panel import HostPanel
        self.hosts = HostPanel(self)
        self.book.add(grants, text="  固定授权  ")
        self.book.add(review, text="  待审批 (0)  ")
        self.review_tab = review
        self._parser_tab()

        self.fields = {}
        card = ttk.Frame(grants, style="Card.TFrame", padding=12)
        card.pack(fill="x", pady=(0, 8))
        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x")
        for col, (name, label, values, default) in enumerate((
                ("target", "客户端", clients.TARGETS, "Codex"),
                ("agent", "Agent 名称", (), "assistant"),
                ("domain", "知识域", (), "papers"),
                ("role", "角色", ("reader", "manager"), "reader"),
                ("ttl", "有效期（分钟）", (), "60"))):
            form.columnconfigure(col, weight=1)
            ttk.Label(form, text=label, style="Card.TLabel").grid(row=0, column=col, sticky="w")
            var = self.fields[name] = tk.StringVar(root, value=default)
            options = dict(textvariable=var, width=14)
            widget = (ttk.Combobox(form, values=values, state="readonly", **options)
                      if values else ttk.Entry(form, **options))
            widget.grid(row=1, column=col, sticky="ew", padx=(0, 8), pady=5)
        scope = ttk.Frame(card, style="Card.TFrame")
        scope.pack(fill="x", pady=(4, 2))
        ttk.Label(scope, text="文档 ID（英文逗号分隔，留空覆盖整个域）", style="Card.TLabel").pack(side="left")
        self.docs = ttk.Entry(scope)
        self.docs.pack(side="left", expand=True, fill="x", padx=10)
        self.button(scope, "签发并生成配置", self.issue, style="Primary.TButton")
        ttk.Label(card, text="reader 只读  ·  manager 可提交变更且面板签发的写权限均需人工审批  ·  每个客户端请单独签发",
                  style="CardMuted.TLabel").pack(anchor="w", pady=(4, 0))

        self.grants = self.table(grants, ("Agent", "知识域", "角色", "文档范围", "到期时间", "状态"), height=5)
        self.grants.tag_configure("active", foreground=PALETTE["ok_fg"])
        self.grants.tag_configure("expired", foreground=PALETTE["warn_fg"])
        self.grants.tag_configure("revoked", foreground=PALETTE["muted"])

        bar = ttk.Frame(grants)
        bar.pack(fill="x")
        self.button(bar, "注册到客户端", self.register, style="Primary.TButton")
        self.button(bar, "检测连接", self.probe)
        self.button(bar, "复制配置", self.copy)
        self.button(bar, "移除客户端配置", self.unregister)
        self.button(bar, "撤销授权", self.revoke, style="Danger.TButton")
        self.button(bar, "刷新", self.refresh)

        self.hint = tk.StringVar(root)
        self.banner = tk.Label(grants, textvariable=self.hint, anchor="w", justify="left",
                               padx=10, pady=6, bg=PALETTE["info_bg"], fg=PALETTE["info_fg"],
                               wraplength=840)
        self.banner.pack(fill="x", pady=(8, 0))
        self.output = self.text(grants, 7)

        self.queue = self.table(review, ("Agent", "知识域", "文档", "操作", "基准版本"), height=6)
        self.detail = self.text(review, 12)
        self.queue.bind("<<TreeviewSelect>>", lambda _: self.safe(self.inspect))
        actions = ttk.Frame(review)
        actions.pack(fill="x")
        self.button(actions, "刷新", self.refresh)
        self.button(actions, "拒绝", lambda: self.decide(False), style="Danger.TButton")
        self.button(actions, "批准并执行", lambda: self.decide(True), style="Primary.TButton")

        self.grants.bind("<<TreeviewSelect>>", lambda _: self._on_grant_select())
        self.fields["target"].trace_add("write", lambda *_: self._on_grant_select())
        root.bind("<F5>", lambda _: self.safe(self.refresh))
        self.safe(self.refresh)

    def _parser_tab(self):
        import tkinter as tk
        from tkinter import ttk
        from . import services_config as services

        tab = ttk.Frame(self.book, padding=20)
        self.book.add(tab, text="  文档解析  ")
        tab.columnconfigure(1, weight=1)
        ttk.Label(tab, text="PDF 解析服务", font=("TkDefaultFont", 13, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
        self.parser_fields = {}
        for row, (field, title) in enumerate((
                ("provider", "解析器"), ("base_url", "服务地址"), ("mode", "模式或模型"),
                ("language", "文档语言"), ("api_key", "替换密钥")), 1):
            ttk.Label(tab, text=title).grid(row=row, column=0, sticky="w", padx=(0, 20), pady=6)
            var = self.parser_fields[field] = tk.StringVar(tab)
            if field == "provider":
                widget = ttk.Combobox(tab, textvariable=var, state="readonly",
                                      values=services.PARSER_PROVIDERS)
                widget.bind("<<ComboboxSelected>>", self._switch_parser)
            else:
                widget = ttk.Entry(tab, textvariable=var, show="*" if field == "api_key" else "",
                                   exportselection=False)
            widget.grid(row=row, column=1, sticky="ew")
        self.parser_status = tk.StringVar(tab)
        ttk.Label(tab, textvariable=self.parser_status, style="Muted.TLabel").grid(
            row=6, column=1, sticky="w", pady=6)
        ttk.Label(tab, text="切换服务或地址会清除原密钥。留空可保留同一地址的密钥。"
                  "保存不会上传文件或提高额度。", wraplength=720).grid(
            row=7, column=1, sticky="w", pady=6)
        bar = ttk.Frame(tab)
        bar.grid(row=8, column=1, sticky="w", pady=12)
        self.button(bar, "保存配置", self.save_parser, style="Primary.TButton")
        self.button(bar, "重新加载", self.load_parser)
        self.button(bar, "清除密钥", lambda: self.save_parser(clear=True), style="Danger.TButton")
        self.load_parser()
        from .paddle_panel import PaddlePanel
        self.paddle = PaddlePanel(self, tab)

    def _switch_parser(self, event=None):
        from .services_config import PARSER_DEFAULTS
        fields = self.parser_fields
        for k, value in PARSER_DEFAULTS[fields["provider"].get()].items():
            fields[k].set(value)
        fields["api_key"].set("")
        self.parser_status.set("尚未保存")

    def load_parser(self):
        from .services_config import public_config
        parser = public_config(self.home)["parser"]
        for field, var in self.parser_fields.items():
            var.set(parser.get(field, "") if field != "api_key" else "")
        configured = parser["has_api_key"] or parser.get("credential") == "windows"
        self.parser_status.set("已配置凭据" if configured else "未配置密钥")

    def save_parser(self, clear=False):
        from . import services_config as services
        patch = {k: v.get().strip() for k, v in self.parser_fields.items()}
        self.parser_fields["api_key"].set("")
        if clear:
            if not self.dialog.askokcancel("清除密钥", "确认清除当前解析服务的凭据？", parent=self.root):
                return
            patch = {"clear_api_key": True}
        elif patch["provider"] != "builtin":
            try:
                services.destination(patch)
            except ValueError:
                raise SourceError("invalid_parser_url") from None
        services.save_parser_config(self.home, patch)
        self.load_parser()
        self.parser_status.set("已保存 · " + self.parser_status.get())

    def set_banner(self, text, level="info"):
        colors = {
            "info": (PALETTE["info_bg"], PALETTE["info_fg"]),
            "ok": (PALETTE["ok_bg"], PALETTE["ok_fg"]),
            "warn": (PALETTE["warn_bg"], PALETTE["warn_fg"]),
            "error": (PALETTE["err_bg"], PALETTE["err_fg"]),
        }[level]
        self.banner.configure(bg=colors[0], fg=colors[1])
        self.hint.set(text)

    def safe(self, fn):
        try:
            return fn()
        except (ValueError, OSError, sqlite3.Error) as exc:
            msg = format_error(exc)
            self.set_banner(msg, "error")
            self.dialog.showerror("操作未完成", msg, parent=self.root)
            return None

    def button(self, parent, name, fn, style="TButton"):
        from tkinter import ttk
        btn = ttk.Button(parent, text=name, style=style, command=lambda: self.safe(fn))
        btn.pack(side="left", padx=3)
        return btn

    def table(self, parent, headings, height=5):
        from tkinter import ttk
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True, pady=6)
        view = ttk.Treeview(frame, columns=headings, show="headings", height=height, selectmode="browse")
        for name in headings:
            view.heading(name, text=name)
            view.column(name, width=128, minwidth=64)
        scroll = ttk.Scrollbar(frame, command=view.yview)
        view.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        view.pack(fill="both", expand=True)
        return view

    def text(self, parent, height):
        from tkinter.scrolledtext import ScrolledText
        box = ScrolledText(parent, height=height, wrap="char", padx=10, pady=8,
                           bg=PALETTE["code_bg"], fg=PALETTE["ink"], relief="flat", state="disabled")
        box.pack(fill="both", expand=True, pady=6)
        return box

    @staticmethod
    def set_text(box, content):
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", content)
        box.configure(state="disabled")

    @staticmethod
    def selected(table):
        if not table.selection():
            raise SourceError("no_selection")
        return table.selection()[0]

    def _target_path(self, target):
        if target in self.config_paths:
            return self.config_paths[target]
        return clients.default_config_path(target)

    def _on_grant_select(self):
        if not self.grants.selection():
            self.set_text(self.output, "")
            return
        key = self.grants.selection()[0]
        target = self.fields["target"].get()
        try:
            snippet = clients.render(self.home, key, target)
        except SourceError as exc:
            self.set_text(self.output, "")
            status = clients.inspect_config(self.home, key, target, self._target_path(target))
            if status["state"] in ("registered", "outdated"):
                self.set_banner(
                    f"该授权已失效，但在 {target} 配置中仍检测到旧条目 {status['name']}。可点击「移除客户端配置」清理。",
                    "warn",
                )
            else:
                self.set_banner(format_error(exc), "warn")
            return
        self.set_text(self.output, snippet)
        self._update_status_hint(key, target)

    def _update_status_hint(self, key, target):
        status = clients.inspect_config(self.home, key, target, self._target_path(target))
        state = status["state"]
        path_text = status["path"] or ""
        if state == "registered":
            self.set_banner(f"已注册到 {target}（{status['name']} → {path_text}）。可点击「检测连接」验证 MCP 握手，或重载客户端。", "ok")
        elif state == "outdated":
            self.set_banner(f"{target} 配置中已有 {status['name']}，但启动命令与当前环境不一致。建议点击「注册到客户端」更新。", "warn")
        elif state == "manual_only":
            self.set_banner("DSH 需在 Settings → MCP 中添加下方 servers 条目（保留原有服务），可先点击「复制配置」或「检测连接」。", "info")
        elif state == "invalid_config":
            self.set_banner(f"无法解析 {path_text}，自动写入已禁用。请检查该文件或点击「复制配置」手动合并。", "warn")
        else:
            self.set_banner(f"尚未注册到 {target}（目标文件：{path_text}）。可点击「注册到客户端」自动写入，或「复制配置」手动合并。", "info")

    def refresh(self):
        self.reviewed = None
        prev_grant = self.grants.selection()[0] if self.grants.selection() else None
        for table in (self.grants, self.queue):
            table.delete(*table.get_children())
        self.set_text(self.output, "")
        active_count = 0
        pairs = self.hosts.refresh()
        active_count = sum(p["state"]=="active" for p in pairs.values())
        grant_rows = [g for g in access.listings(self.home) if g["id"] not in pairs]
        for g in grant_rows:
            if g["revoked"]:
                state, tag = "已撤销", "revoked"
            elif g["expires"] <= time.time():
                state, tag = "已过期", "expired"
            else:
                state, tag = "有效", "active"
                active_count += 1
            if state != "有效" and not (self.home / "profiles").is_symlink():
                clients.secret(self.home, g["id"]).unlink(missing_ok=True)
            until = datetime.fromtimestamp(g["expires"]).strftime("%m-%d %H:%M")
            self.grants.insert("", "end", iid=g["id"], tags=(tag,), values=(
                g["agent"], g["domain"], g["role"] + (" + direct" if g["direct"] else ""),
                ", ".join(g["documents"] or ["全域"]), until, state))
        pending_rows = access.pending(self.home)
        for q in pending_rows:
            self.queue.insert("", "end", iid=q["id"], values=tuple(
                q[k] for k in ("agent", "domain", "doc_id", "action", "base")))
        self.summary_var.set(f"有效授权 {active_count} · 待审批 {len(pending_rows)}")
        self.book.tab(self.review_tab, text=f"  待审批 ({len(pending_rows)})  ")
        if not pending_rows:
            self.set_text(self.detail, "当前没有待审批变更。当 manager 角色的 Agent 提交新增、替换或撤回申请时，将显示在这里。")
        else:
            self.set_text(self.detail, "请在上方列表选择一条待审批申请，核对完整内容后再决定批准或拒绝。")
        if prev_grant and self.grants.exists(prev_grant):
            self.grants.selection_set(prev_grant)
            self._on_grant_select()
        elif not grant_rows:
            self.set_banner("暂无授权记录。填写上方客户端、Agent 与知识域后，点击「签发并生成配置」即可开始。", "info")
            self.set_text(self.output, "签发授权后，这里将显示对应客户端的 MCP 启动配置（不含明文令牌）。")
        else:
            self.set_banner("请在上方列表选择一条授权，查看配置、自动注册到客户端或检测连接。", "info")

    def issue(self):
        f = {k: v.get().strip() for k, v in self.fields.items()}
        try:
            ttl_minutes = int(f["ttl"])
        except ValueError:
            raise SourceError("invalid_ttl") from None
        if not 1 <= ttl_minutes <= 1440:
            raise SourceError("invalid_ttl")
        raw = self.docs.get().strip()
        docs = [x.strip() for x in raw.split(",")] if raw else None
        summary = (f"客户端：{f['target']}\n"
                   f"Agent：{f['agent']}  /  角色：{f['role']}  /  有效期：{ttl_minutes} 分钟\n"
                   f"范围：{f['domain']}  ·  {raw or '整个域（包含未来新增文档）'}")
        if not self.dialog.askokcancel("确认授权范围", summary, parent=self.root):
            return
        key = clients.issue(self.home, f["agent"], f["domain"], f["role"], [],
                            ttl_minutes * 60, docs)
        self.refresh()
        self.grants.selection_set(key)
        self.root.after_idle(lambda: self.safe(self.show))

    def show(self):
        key = self.selected(self.grants)
        target = self.fields["target"].get()
        snippet = clients.render(self.home, key, target)
        self.set_text(self.output, snippet)
        self._update_status_hint(key, target)
        return snippet

    def copy(self):
        snippet = self.show()
        self.root.clipboard_clear()
        self.root.clipboard_append(snippet)
        self.set_banner("已复制到剪贴板。 " + self.hint.get(), "ok")

    def register(self):
        key = self.selected(self.grants)
        target = self.fields["target"].get()
        clients.load(self.home, key)
        cfg = self._target_path(target)
        if cfg is None:
            raise SourceError("manual_merge_required")
        name = clients.server_name(key)
        summary = (f"将向以下客户端配置文件写入或更新单个 MCP 服务条目：\n\n"
                   f"客户端：{target}\n服务名：{name}\n配置文件：{cfg}\n\n"
                   f"原有其他配置与服务条目将保持不变。确认继续？")
        if not self.dialog.askokcancel("确认注册到客户端", summary, parent=self.root):
            return None
        result = clients.register(self.home, key, target, path=cfg)
        self.show()
        action = "已更新" if result["status"] == "updated" else "已写入"
        self.set_banner(f"{action} {target} 配置（{result['name']} → {result['path']}）。请重载客户端，或点击「检测连接」立即验证。", "ok")
        return result

    def unregister(self):
        key = self.selected(self.grants)
        target = self.fields["target"].get()
        cfg = self._target_path(target)
        if cfg is None:
            raise SourceError("manual_merge_required")
        name = clients.server_name(key)
        summary = (f"将从以下客户端配置文件中移除 WarpBeam 条目：\n\n"
                   f"客户端：{target}\n服务名：{name}\n配置文件：{cfg}\n\n"
                   f"不会影响其他 MCP 服务。确认移除？")
        if not self.dialog.askokcancel("确认移除客户端配置", summary, parent=self.root):
            return None
        result = clients.unregister(key, target, path=cfg)
        if result["status"] == "removed":
            self.set_banner(f"已从 {target} 配置中移除 {result['name']}（{result['path']}）。", "ok")
        else:
            self.set_banner(f"{target} 配置中未找到 {result['name']}，无需移除。", "info")
        return result

    def probe(self):
        key = self.selected(self.grants)
        target = self.fields["target"].get()
        cfg = self._target_path(target)
        self.set_banner("正在执行本地 MCP stdio 握手检测（不调用外部模型）…", "info")
        self.root.update_idletasks()
        result = clients.probe(self.home, key, target=target, path=cfg)
        if result["ok"]:
            if result["source"] == "registered_config":
                self.set_banner(
                    f"连接检测通过（已注册配置）：{result['server_name']} {result['server_version']} · "
                    f"协议 {result['protocol_version']} · 发现 {result['tool_count']} 个工具 · {result['elapsed_ms']} ms。",
                    "ok",
                )
            else:
                suffix = (f"请先点击「注册到客户端」写入 {target} 配置并重载客户端。"
                          if cfg is not None else "请点击「复制配置」并手动添加到客户端。")
                self.set_banner(
                    f"本地启动命令可用（{result['server_name']} {result['server_version']} · "
                    f"{result['tool_count']} 个工具 · {result['elapsed_ms']} ms），但尚未注册到 {target}——{suffix}",
                    "warn",
                )
        else:
            msg = PROBE_GUIDANCE.get(result["code"], f"连接检测未通过（{result['code']}）。")
            if result.get("detail"):
                msg += f" 详情：{result['detail']}"
            self.set_banner(msg, "error")
            self.dialog.showerror("连接检测未通过", msg, parent=self.root)
        return result

    def revoke(self):
        key = self.selected(self.grants)
        if not self.dialog.askokcancel("撤销授权", "停止后续访问并关闭此授权的待审申请？", parent=self.root):
            return
        access.revoke(self.home, key)
        target = self.fields["target"].get()
        cfg = self._target_path(target)
        cleaned = False
        if cfg is not None:
            status = clients.inspect_config(self.home, key, target, cfg)
            if status["state"] in ("registered", "outdated"):
                if self.dialog.askokcancel(
                    "同步移除客户端配置",
                    f"检测到 {target} 配置（{cfg}）中仍有条目 {status['name']}。\n是否一并移除该失效条目？",
                    parent=self.root,
                ):
                    clients.unregister(key, target, path=cfg)
                    cleaned = True
        self.refresh()
        self.set_banner("授权已撤销" + ("，并已同步移除客户端配置条目。" if cleaned else "。"), "ok")

    def inspect(self):
        self.reviewed = None
        if self.queue.selection():
            key = self.selected(self.queue)
            item = access.inspect(self.home, key)
            self.set_text(self.detail, f"{item['agent']}  /  {item['domain']}  /  {item['doc_id']}"
                          f"  /  {item['action']}  /  rev {item['base']}\n\n"
                          + (item["text"] if item["text"] is not None else "撤回文档"))
            self.reviewed = key

    def decide(self, approve):
        key = self.selected(self.queue)
        if key != self.reviewed:
            raise SourceError("review_required")
        if self.dialog.askokcancel("确认决定", "立即执行所选变更？" if approve else "拒绝所选变更？",
                                   parent=self.root):
            access.decide(self.home, key, approve)
            self.refresh()
