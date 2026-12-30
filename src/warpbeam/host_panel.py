"""Owner-only connection controls in the existing Tk setup window."""
from argparse import Namespace
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys

from . import clients, host_broker, pairing, user_service
from .contracts import SourceError
from .store import SourceStore


STATES = {"active": "有效", "paused": "已暂停", "expired": "已到期", "revoked": "已撤销"}


def date(value):
    return datetime.fromtimestamp(value).strftime("%m-%d %H:%M")


def detect(target):
    path = shutil.which(target.lower())
    if not path:
        return "", ""
    path = Path(path).resolve()
    if target == "DSH":
        node = path.parent/"node/node24/bin/node"
        js = path.parent/"node_modules/@deepseek-ai/dsh/lib/bin.js"
        if node.is_file() and js.is_file():
            return str(node), str(js)
    if sys.platform == "win32" and path.suffix.lower() != ".exe":
        return "", ""
    return str(path), ""


class HostPanel:
    def __init__(self, owner):
        import tkinter as tk
        from tkinter import ttk
        self.owner, self.home = owner, owner.home
        self.service = {}
        self.rows = {}
        self.tab = tab = ttk.Frame(owner.book, padding=14)
        owner.book.add(tab, text="  宿主与动态授权  ")
        bar = ttk.Frame(tab)
        bar.pack(fill="x")
        self.status = tk.StringVar(value="尚未连接")
        limits = ttk.Frame(bar)
        limits.pack(side="right")
        ttk.Label(limits, text="并发上限", style="Muted.TLabel").pack(side="left", padx=6)
        self.capacity = tk.StringVar(value=str(user_service.DEFAULT_LIMIT))
        self.capacity_box = ttk.Combobox(limits, textvariable=self.capacity, width=5,
                                         values=[4, 8, 16, 32, 64, 128, 256], state="readonly")
        self.capacity_box.pack(side="left")
        service_bar = ttk.Frame(tab, style="Card.TFrame", padding=(10, 6))
        service_bar.pack(fill="x", pady=(9, 3))
        ttk.Label(service_bar, textvariable=self.status, style="Card.TLabel").pack(side="left", padx=4)
        controls = ttk.Frame(service_bar, style="Card.TFrame")
        controls.pack(side="right")
        self.login_button = owner.button(controls, "登录自启", lambda: self.control("enable"))
        self.power_button = owner.button(controls, "启动", self.power)
        self.remove_button = owner.button(controls, "移除服务", lambda: self.control("disable"))
        owner.button(bar, "＋ 连接宿主", self.create, "Primary.TButton")
        owner.button(bar, "刷新", owner.refresh)
        self.tree = owner.table(tab, ("宿主", "项目", "知识域", "只读文档", "最近使用", "无操作到期", "状态"), 6)
        self.tree.tag_configure("active", foreground="#09685a")
        self.tree.tag_configure("paused", foreground="#99610b")
        for state in ("expired", "revoked"):
            self.tree.tag_configure(state, foreground="#76838b")
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.show())
        for col, width in zip(self.tree["columns"], (112,110,110,92,115,115,82)):
            self.tree.column(col, width=width, anchor="center")
        card = ttk.Frame(tab, style="Card.TFrame", padding=14)
        card.pack(fill="x", pady=(4, 10))
        self.title = tk.StringVar()
        self.details = tk.StringVar()
        ttk.Label(card, textvariable=self.title, style="Card.TLabel",
                  font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w")
        ttk.Label(card, textvariable=self.details, style="CardMuted.TLabel", wraplength=810,
                  justify="left").pack(anchor="w", pady=(6, 0))
        actions = ttk.Frame(tab)
        actions.pack(fill="x")
        self.actions = [
            owner.button(actions, "修改范围", self.change),
            owner.button(actions, "暂停", self.toggle),
            owner.button(actions, "复制配置", self.copy),
            owner.button(actions, "注册到 Codex", self.register),
            owner.button(actions, "检查程序", self.inspect),
            owner.button(actions, "撤销", self.revoke, "Danger.TButton")]
        self.hint = tk.StringVar()
        ttk.Label(tab, textvariable=self.hint, style="Muted.TLabel", wraplength=830).pack(anchor="w", pady=9)

    def run(self, action, **values):
        return pairing.command(self.home, Namespace(action=action, **values))

    def power(self):
        self.control("stop" if self.service.get("running") else "start")

    def control(self, action):
        prompts = {
            "enable": "在当前账户登录时自动启动本库的授权代理？关闭窗口后继续运行。",
            "start": "启动本库的后台代理？关闭窗口后继续运行，不改变登录自启设置。",
            "stop": "停止本库的后台代理并断开所有宿主？登录自启设置保持不变。",
            "disable": "停止并移除本库的用户服务？已配对的授权保留，可单独撤销。",
        }
        if self.confirm("本机授权服务", prompts[action]):
            capacity = int(self.capacity.get()) if action in ("start","enable") else None
            user_service.manage(self.home, action, capacity)
            self.owner.refresh()

    def service_status(self):
        try:
            state = self.service = user_service.manage(self.home, "status")
        except SourceError:
            self.service = {}
            self.status.set("无法确认服务状态 · 请检查用户服务管理器")
            for btn in (self.login_button, self.power_button, self.remove_button):
                btn.configure(state="disabled")
            return
        managed, live, login = state["installed"], state["running"], state["autostart"]
        external = live and not managed
        if managed:
            self.capacity.set(str(state["capacity"]))
        self.capacity_box.configure(state="disabled" if managed or external else "readonly")
        self.power_button.configure(text="停止" if live else "启动",
                                    state="disabled" if external else "normal")
        self.login_button.configure(text="已开启自启" if login else "开启登录自启",
                                    state="disabled" if login or external else "normal")
        self.remove_button.configure(state="normal" if managed else "disabled")
        if external:
            self.status.set("外部代理正在运行 · 请从原终端管理")
        elif managed:
            mode = "后台运行中" if live else "已停止"
            startup = "登录自启" if login else "手动启动"
            self.status.set(f"本机服务   ·   {mode}   ·   {startup}   ·   关闭窗口不影响运行")
        else:
            self.status.set("本机服务未启用   ·   仅用于验证宿主的动态授权")

    def refresh(self):
        prev = self.tree.selection()
        rows = self.run("pairs")["pairs"]
        self.rows = {r["id"]:r for r in rows}
        self.tree.delete(*self.tree.get_children())
        self.service_status()
        for r in sorted(rows, key=lambda x: (x["state"] != "active", -x["last_used"])):
            self.tree.insert("", "end", iid=r["id"], tags=(r["state"],), values=(
                ("↳ " if r["parent"] else "") + r["agent"], r["project"], r["domain"],
                f'{len(r["documents"])} 篇', date(r["last_used"]), date(r["idle_deadline"]),
                STATES[r["state"]]))
        if rows:
            chosen = prev[0] if prev and prev[0] in self.rows else self.tree.get_children()[0]
            self.tree.selection_set(chosen)
            self.tree.see(chosen)
        self.show()
        return self.rows

    def show(self):
        selected = self.tree.selection()
        r = self.rows.get(selected[0]) if selected else None
        for b in self.actions:
            b.configure(state="disabled")
        if not r:
            self.title.set("选择要连接的宿主与文档")
            self.details.set("动态配对仅在选定文档内搜索、读段和核对引用。新增文档默认不可见。\n"
                             "按页回读和批量检索请使用已启用相应工具的固定授权。")
            self.hint.set("首次使用请点「连接宿主」。临时授权和管理权限在「固定授权」中配置。")
            return
        host = r["host"]
        active = r["state"] == "active"
        live = active or r["state"] == "paused"
        for b, ok in zip(self.actions, [live and not r["parent"], live and not r["parent"],
                                        active, active and r["agent"] == "Codex", bool(host), r["state"]!="revoked"]):
            if ok:
                b.configure(state="normal")
        self.actions[1].configure(text="恢复" if r["state"] == "paused" else "暂停")
        who = self.rows.get(r["parent"], {}).get("agent", "")
        delegation = ("来自 " + who if who else
                      "可转授给 " + r["delegate_to"] if r["delegate_to"] else "不可转授")
        self.title.set(f'{r["agent"]}   ·   {r["project"]}   /   {r["domain"]}     {delegation}')
        route = Path(host["exe"]).name + "  ·  " + host["digest"][:12] if host else "旧配对 · 未绑定程序"
        docs = ", ".join(r["documents"])
        self.details.set(f'{route}     |     {r["leases"]} 个短期凭据     |     最迟 {date(r["expires"])} 到期\n'
                         + (docs[:160]+"…" if len(docs)>160 else docs))
        self.hint.set("基础只读 · 连续 7 天未使用将到期。暂停或调整范围会断开现有会话，并撤销子授权。"
                      if host else "建议重新连接并核对宿主程序，再撤销旧配对。")

    def current(self):
        return self.rows[self.owner.selected(self.tree)]

    def finish(self, key, message):
        self.owner.refresh()
        self.tree.selection_set(key)
        self.tree.see(key)
        self.show()
        self.hint.set(message)

    def confirm(self, title, message):
        if len(message) < 500:
            return self.owner.dialog.askokcancel(title, message, parent=self.owner.root)
        import tkinter as tk
        from tkinter import ttk
        parent = self.owner.root.grab_current() or self.owner.root
        review = tk.Toplevel(parent)
        review.title(title)
        review.transient(parent)
        text = self.owner.text(review, 18)
        text.configure(width=76)
        self.owner.set_text(text, message)
        approved = tk.BooleanVar(review, value=False)
        def approve():
            approved.set(True)
            review.destroy()
        ttk.Button(review, text="确认", command=approve).pack(side="right", padx=12, pady=10)
        ttk.Button(review, text="取消", command=review.destroy).pack(side="right")
        review.grab_set()
        review.wait_window()
        if parent != self.owner.root:
            parent.grab_set()
        return approved.get()

    def toggle(self):
        r = self.current()
        pause = r["state"] == "active"
        if self.confirm("暂停连接" if pause else "恢复连接",
                        r["agent"] + (" 将断开，已转授的临时权限同时失效。" if pause else " 将可重新连接，原子授权不会恢复。")):
            self.run("pause" if pause else "resume", id=r["id"])
            self.finish(r["id"], "已暂停" if pause else "已恢复，请在宿主中重新连接。")

    def revoke(self):
        r = self.current()
        if self.confirm("撤销连接", f'永久撤销 {r["agent"]} 对 {r["project"]} 的访问及子授权？\n宿主中的启动配置不会自动删除。'):
            result = self.run("unpair", id=r["id"])
            self.finish(r["id"], "已撤销，请在原账户清理凭据。" if result.get("cleanup_pending") else "已撤销，旧配置已失效。")

    def copy(self):
        r = self.current()
        target = "DSH" if r["agent"] == "DSH" else "Codex"
        result = self.run("pair-config", id=r["id"], target=target)
        text = result["toml"] if target=="Codex" else json.dumps(result, ensure_ascii=False, indent=2)
        self.owner.root.clipboard_clear()
        self.owner.root.clipboard_append(text)
        self.hint.set(f"已复制 {target} 启动配置，不含令牌。请在对应客户端中加载。")

    def register(self):
        r = self.current()
        cfg = self.owner._target_path("Codex")
        if self.confirm("注册到 Codex", f'将添加 {r["server"]} 至\n{cfg}\n其他配置保持不变。'):
            clients.register(self.home, r["id"], "Codex", cfg, paired=True, binding=r["id"])
            self.hint.set("已注册到 Codex，请重载 MCP。")

    def inspect(self):
        r = self.current()
        lines = []
        for item in (r["host"], r["recipient_host"]):
            if item:
                same = json.loads(host_broker.pin(item["exe"], item.get("script"))) == item
                lines.append(("程序匹配" if same else "程序已变更，请重新连接") + "\n" +
                             item["exe"] + "\n" + item.get("script","") + "\nSHA-256  " + item["digest"])
        self.owner.dialog.showinfo("已批准的程序", "\n\n".join(lines), parent=self.owner.root)

    def create(self):
        return self.editor(None)

    def change(self):
        return self.editor(self.current())

    def editor(self, current):
        import tkinter as tk
        from tkinter import ttk, filedialog
        top = tk.Toplevel(self.owner.root)
        top.title("修改只读范围" if current else "连接本机宿主")
        top.transient(self.owner.root)
        top.columnconfigure(1, weight=1)
        top.minsize(610, 440)
        top.configure(padx=18, pady=14)
        with SourceStore(self.home, readonly=True).connect() as db:
            domains = [d for d, in db.execute("SELECT DISTINCT source_id FROM heads WHERE payload IS NOT NULL ORDER BY 1")]
        if not domains:
            top.destroy()
            raise SourceError("empty_library")
        fields = {}
        def field(label, key, value, options=None, browse=False):
            row = len(fields)
            ttk.Label(top, text=label).grid(row=row, column=0, sticky="w", padx=(0,12), pady=4)
            var = fields[key] = tk.StringVar(top, value=value)
            widget = (ttk.Combobox(top, textvariable=var, values=options, state="readonly")
                      if options else ttk.Entry(top, textvariable=var, width=48))
            widget.grid(row=row, column=1, sticky="ew", pady=4)
            if browse:
                def choose():
                    path = filedialog.askopenfilename(parent=top)
                    if path:
                        var.set(path)
                ttk.Button(top, text="选择…", command=choose).grid(row=row, column=2, padx=(5,0))
            return var
        if not current:
            target = field("宿主", "name", "Codex", ["Codex","DSH"])
            exe, script = detect("Codex")
            field("启动程序", "host_exe", exe, browse=True)
            field("入口脚本（Node）", "host_script", script, browse=True)
            field("项目标识", "project", "default")
            field("有效天数", "days", "30", ["1","7","14","30"])
            def change_host(*_):
                path, js = detect(target.get())
                fields["host_exe"].set(path)
                fields["host_script"].set(js)
            target.trace_add("write", change_host)
            domain = field("知识域", "domain", domains[0], domains)
            handoff = field("允许转授", "delegate_to", "关闭", ["关闭", "DSH", "Codex"])
            field("接收程序", "delegate_exe", "", browse=True)
            field("接收入口脚本", "delegate_script", "", browse=True)
            def update_recipient(*_):
                enabled = handoff.get() != "关闭"
                path, js = detect(handoff.get()) if enabled else ("", "")
                fields["delegate_exe"].set(path)
                fields["delegate_script"].set(js)
                for k in ("delegate_exe", "delegate_script"):
                    for widget in top.grid_slaves(row=list(fields).index(k)):
                        if enabled:
                            widget.grid()
                        else:
                            widget.grid_remove()
                if enabled:
                    for widget in top.winfo_children():
                        if getattr(widget, "optional_receiver", False):
                            widget.grid()
            for k in ("delegate_exe", "delegate_script"):
                for widget in top.grid_slaves(row=list(fields).index(k)):
                    widget.optional_receiver = True
            handoff.trace_add("write", update_recipient)
            target.trace_add("write", lambda *_: handoff.set("关闭"))
            update_recipient()
        else:
            domain = tk.StringVar(top, value=current["domain"])
        row = len(fields)
        ttk.Label(top, text="选取文档 · 可多选，最多 128 篇。后续新版可读，其他新增文档不可见。").grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(8,4))
        row += 1
        search = tk.StringVar(top)
        count = tk.StringVar(top)
        ttk.Label(top, text="查找文档 ID").grid(row=row, column=0, sticky="w")
        ttk.Entry(top, textvariable=search).grid(row=row, column=1, sticky="ew", pady=4)
        ttk.Label(top, textvariable=count).grid(row=row, column=2, padx=5)
        box = tk.Listbox(top, height=8, selectmode="multiple", exportselection=False, relief="flat")
        box.grid(row=row+1, column=0, columnspan=3, sticky="nsew")
        top.rowconfigure(row+1, weight=1)
        scroll = ttk.Scrollbar(top, command=box.yview)
        scroll.grid(row=row+1, column=2, sticky="nse")
        box.configure(yscrollcommand=scroll.set)
        chosen = set(current["documents"] if current else [])
        def remember(*_):
            chosen.difference_update(box.get(0, "end"))
            chosen.update(box.get(i) for i in box.curselection())
            count.set(f"已选 {len(chosen)}")
        def populate(*_, reset=False):
            if reset:
                chosen.clear()
            else:
                remember()
            box.delete(0, "end")
            with SourceStore(self.home, readonly=True).connect() as db:
                matches = [d for d, in db.execute("""SELECT doc_id FROM heads WHERE source_id=?
                        AND payload IS NOT NULL AND instr(lower(doc_id),lower(?))>0
                        ORDER BY doc_id LIMIT 501""", (domain.get(), search.get().strip()))]
            if matches:
                box.insert("end", *matches[:500])
            for i,doc in enumerate(matches[:500]):
                if doc in chosen:
                    box.selection_set(i)
            count.set(f"已选 {len(chosen)}" + (" · 前500篇" if len(matches)>500 else ""))
        domain.trace_add("write", lambda *_: populate(reset=True))
        search.trace_add("write", populate)
        box.bind("<<ListboxSelect>>", remember)
        populate()
        foot = ttk.Frame(top)
        foot.grid(row=row+2, column=0, columnspan=3, sticky="ew", pady=(12,0))
        if not current:
            autostart = tk.BooleanVar(top, value=self.service.get("autostart", False)
                                      or not self.service.get("installed"))
            if not self.service.get("running") or self.service.get("installed"):
                ttk.Checkbutton(foot, text="登录时启动，关闭窗口后保持运行", variable=autostart,
                                state="disabled" if self.service.get("autostart") else "normal").pack(side="right")

        def submit():
            remember()
            docs = sorted(chosen)
            if not docs or len(docs)>128:
                raise SourceError("select_documents")
            if current:
                key = current["id"]
                preview = self.run("rescope", id=key, doc=docs, confirm=None)
                summary = ("新增：" + (", ".join(preview["added"]) or "无") +
                           "\n移除：" + (", ".join(preview["removed"]) or "无"))
                if not preview["ends_sessions"]:
                    top.destroy()
                    return
                if not self.confirm("确认变更", summary + "\n原会话和子授权将失效。"):
                    return
                self.run("rescope", id=key, doc=docs, confirm=preview["confirm"])
            else:
                values = {k:v.get().strip() or None for k,v in fields.items()}
                values["days"] = int(values["days"])
                spec = host_broker.pin(values["host_exe"], values["host_script"])
                dest = None
                if values["delegate_to"] == "关闭":
                    values["delegate_to"] = None
                    policy = "不允许转授"
                else:
                    dest = host_broker.pin(values["delegate_exe"], values["delegate_script"])
                    policy = ("允许向 " + handoff.get() + " 转授选中范围内任意单篇，最长 15 分钟。\n" +
                              values["delegate_exe"] + "\n" + (values["delegate_script"] or ""))
                text = (f'{target.get()} · {domain.get()} · {values["days"]} 天\n'
                        + values["host_exe"] + "\n" + (values["host_script"] or "")
                        + "\n只读：" + ", ".join(docs) + "\n" + policy + "\n仅批准可信程序。")
                external = self.service.get("running") and not self.service.get("installed")
                if not external:
                    text += ("\n启用当前账户的登录自启服务。" if autostart.get()
                             else "\n启动后台服务，不新增登录触发器。")
                if not self.confirm("确认程序和范围", text):
                    return
                result = self.run("pair", **values, doc=docs, expected_host=spec,
                                  expected_target=dest)
                key = result["id"]
                if not external:
                    try:
                        user_service.manage(self.home, "enable" if autostart.get() else "start",
                                            int(self.capacity.get()))
                    except SourceError:
                        self.run("unpair", id=key)
                        raise
            top.destroy()
            self.finish(key, "已保存。可注册到 Codex 或复制配置，重连后生效。")
        self.owner.button(foot, "核对并保存", submit, "Primary.TButton")
        self.owner.button(foot, "取消", top.destroy)
        top.grab_set()
        return top, fields, box, submit
