"""Native per-user desktop interface. No HTTP service is started."""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import ttk
from .dialogs import FileDialog as filedialog, MessageBox as messagebox, SimpleDialog as simpledialog
from tkinter.scrolledtext import ScrolledText

from .core import GITronError, commits, connect, create_project, delete_project, export_plan, import_plan_json, move_commit_day, project, set_project_state, set_remote, update_commit
from .web import _diff
from .worker import run_due, verify_remote

THEME = {
    "bg_canvas": "#09090B",
    "bg_sidebar": "#0C0C0F",
    "bg_surface": "#111115",
    "bg_elevated": "#17171C",
    "bg_selected": "#1E1E25",
    "bg_input": "#0D0D10",
    "border_subtle": "#1F1F26",
    "border_focus": "#383844",
    "text_primary": "#ECECEF",
    "text_secondary": "#9494A0",
    "text_muted": "#565662",
    "cell_rest": "#0D0D10",
    "cell_pending": "#16161C",
    "cell_catchup": "#24242D",
    "cell_pushed": "#3A3A48",
    "diff_add_fg": "#A8B5A2",
    "diff_del_fg": "#B89696",
    "diff_hunk_fg": "#6E6E7A",
}
BG = THEME["bg_canvas"]
PANEL = THEME["bg_sidebar"]
CARD = THEME["bg_surface"]
TEXT = THEME["text_primary"]
MUTED = THEME["text_secondary"]
ACCENT = TEXT
AMBER = MUTED


def configure_theme(root: tk.Misc) -> None:
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(background=BG)
    for option, value in {"Background": BG, "Foreground": TEXT, "selectBackground": THEME["bg_selected"],
                          "selectForeground": TEXT, "activeBackground": THEME["bg_elevated"],
                          "activeForeground": TEXT, "insertBackground": TEXT, "borderWidth": 0,
                          "highlightThickness": 0, "relief": "flat", "troughColor": THEME["bg_input"],
                          "highlightBackground": THEME["border_subtle"], "highlightColor": THEME["border_focus"]}.items():
        root.option_add("*" + option, value)
    root.option_add("*TCombobox*Listbox.background", THEME["bg_input"])
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", THEME["bg_selected"])
    style.configure(".", background=BG, foreground=TEXT, borderwidth=0, relief="flat",
                    lightcolor=THEME["border_subtle"], darkcolor=THEME["border_subtle"],
                    bordercolor=THEME["border_subtle"], focuscolor=THEME["border_focus"],
                    font=("DejaVu Sans", 10))
    for name, background in (("TFrame", BG), ("Panel.TFrame", PANEL), ("Card.TFrame", CARD)):
        style.configure(name, background=background, borderwidth=0, relief="flat")
    for name, background, foreground, size, weight in (
        ("TLabel", BG, TEXT, 10, "normal"), ("Muted.TLabel", BG, MUTED, 10, "normal"),
        ("Panel.TLabel", PANEL, TEXT, 10, "normal"), ("PanelMuted.TLabel", PANEL, MUTED, 9, "normal"),
        ("Card.TLabel", CARD, TEXT, 10, "normal"), ("Hero.TLabel", BG, TEXT, 23, "bold"),
        ("Title.TLabel", BG, TEXT, 19, "bold"), ("Section.TLabel", BG, MUTED, 9, "bold"),
        ("CardValue.TLabel", CARD, TEXT, 16, "normal"), ("CardCaption.TLabel", CARD, MUTED, 9, "normal")):
        style.configure(name, background=background, foreground=foreground, font=("DejaVu Sans", size, weight))
    for name in ("TButton", "Accent.TButton", "Danger.TButton"):
        style.configure(name, background=THEME["bg_elevated"], foreground=TEXT, borderwidth=0,
                        relief="flat", padding=(13, 9), font=("DejaVu Sans", 9),
                        focuscolor=THEME["border_focus"])
        style.map(name, background=[("disabled", CARD), ("pressed", THEME["bg_selected"]), ("active", THEME["bg_selected"])],
                  foreground=[("disabled", THEME["text_muted"]), ("active", TEXT)],
                  bordercolor=[("focus", THEME["border_focus"]), ("active", THEME["border_focus"])])
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(name, fieldbackground=THEME["bg_input"], background=THEME["bg_input"],
                        foreground=TEXT, insertcolor=TEXT, arrowcolor=MUTED, borderwidth=0, relief="flat",
                        selectbackground=THEME["bg_selected"], selectforeground=TEXT, padding=(10, 9))
        style.map(name, fieldbackground=[("readonly", THEME["bg_input"])],
                  foreground=[("disabled", THEME["text_muted"]), ("readonly", TEXT)],
                  bordercolor=[("focus", THEME["border_focus"])],
                  lightcolor=[("focus", THEME["border_focus"])], darkcolor=[("focus", THEME["border_focus"])])
    style.configure("TCheckbutton", background=BG, foreground=MUTED, indicatorbackground=THEME["bg_input"],
                    indicatorforeground=TEXT, indicatorrelief="flat", borderwidth=0)
    style.map("TCheckbutton", background=[("active", BG)], foreground=[("active", TEXT)],
              indicatorbackground=[("selected", THEME["bg_selected"]), ("active", THEME["bg_elevated"])],
              indicatorforeground=[("selected", TEXT)])
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=MUTED,
                    borderwidth=0, relief="flat", rowheight=32, font=("DejaVu Sans", 9))
    style.map("Treeview", background=[("selected", THEME["bg_selected"])], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background=CARD, foreground=MUTED, relief="flat", borderwidth=0,
                    padding=(7, 9), font=("DejaVu Sans", 9))
    style.map("Treeview.Heading", background=[("active", THEME["bg_elevated"])])
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(name, background=THEME["border_focus"], troughcolor=THEME["bg_input"],
                        arrowcolor=MUTED, borderwidth=0, relief="flat")
        style.map(name, background=[("active", THEME["cell_pushed"])])
    style.configure("TPanedwindow", background=BG, borderwidth=0)
    style.configure("Sash", background=THEME["border_subtle"], sashthickness=1)
    style.configure("Horizontal.TProgressbar", background=THEME["cell_pushed"], troughcolor=THEME["bg_input"],
                    bordercolor=BG, lightcolor=THEME["cell_pushed"], darkcolor=THEME["cell_pushed"], borderwidth=0)


class NewProjectDialog(ttk.Frame):
    def __init__(self, master, submit):
        super().__init__(master)
        self.submit = submit
        master.workspace_shell.pack_forget()
        self.pack(fill="both", expand=True)
        master.title("GITron · New project")
        self.fields = {}
        viewport = ttk.Frame(self)
        viewport.pack(fill="both", expand=True)
        self.form_canvas = tk.Canvas(viewport, background=BG, borderwidth=0, highlightthickness=0, relief="flat")
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=self.form_canvas.yview)
        scrollbar.pack(side="right", fill="y")
        self.form_canvas.pack(side="left", fill="both", expand=True)
        self.form_canvas.configure(yscrollcommand=scrollbar.set)
        form = ttk.Frame(self.form_canvas, padding=(40, 28))
        window = self.form_canvas.create_window(0, 0, window=form, anchor="n")
        form.bind("<Configure>", lambda event: self.form_canvas.configure(scrollregion=(0, 0, self.form_canvas.winfo_width(), form.winfo_reqheight())))
        self.form_canvas.bind("<Configure>", lambda event: (
            self.form_canvas.itemconfigure(window, width=min(820, event.width)),
            self.form_canvas.coords(window, event.width / 2, 0)))
        ttk.Label(form, text="NEW PROJECT", style="Section.TLabel").pack(anchor="w")
        ttk.Label(form, text="Create a verified timeline", style="Title.TLabel").pack(anchor="w", pady=(8, 16))
        ttk.Label(form, text="All verification happens on your computer. No API key or workflow PDF is needed.",
                  wraplength=700).pack(anchor="w", pady=(0, 16))
        for key, label, value in (("source", "Project folder or ZIP", ""),
                                  ("plan", "Commit plan JSON (leave blank to use recorded checkpoints)", ""),
                                  ("timezone", "Default timezone (when absent from plan)", "Asia/Kolkata"),
                                  ("remote", "Git remote (optional until activation)", ""),
                                  ("branch", "Branch", "main")):
            ttk.Label(form, text=label).pack(anchor="w", pady=(8, 2))
            variable = tk.StringVar(value=value)
            self.fields[key] = variable
            ttk.Entry(form, textvariable=variable).pack(fill="x")
            if key == "source":
                buttons = ttk.Frame(form)
                buttons.pack(fill="x", pady=4)
                ttk.Button(buttons, text="Choose folder", command=lambda: self._choose("folder")).pack(side="left")
                ttk.Button(buttons, text="Choose ZIP", command=lambda: self._choose("zip")).pack(side="left", padx=8)
                ttk.Button(buttons, text="Copy Agent Prompt", command=self._prompt).pack(side="right")
            elif key == "plan":
                ttk.Button(form, text="Choose commit_plan.json", command=lambda: self._choose("plan")).pack(anchor="w", pady=4)
        self.schedule_panel = ttk.Frame(form)
        def toggle_schedule():
            if self.schedule_panel.winfo_manager():
                self.schedule_panel.pack_forget()
            else:
                self.schedule_panel.pack(fill="x", before=self.schedule_note, pady=8)
        ttk.Button(form, text="Edit schedule overrides", command=toggle_schedule).pack(anchor="w", pady=(16, 4))
        self.schedule_fields = {}
        for index, (key, label) in enumerate((("start_date", "Start date · YYYY-MM-DD"), ("total_days", "Timeline days"),
                                              ("rest_weekdays", "Rest weekdays · 0=Mon … 6=Sun"),
                                              ("weekday_window", "Weekday hours · HH:MM-HH:MM"),
                                              ("weekend_window", "Weekend hours · HH:MM-HH:MM"))):
            ttk.Label(self.schedule_panel, text=label, style="Muted.TLabel").grid(row=index, column=0, sticky="w", padx=(0, 20), pady=5)
            variable = tk.StringVar()
            self.schedule_fields[key] = variable
            ttk.Entry(self.schedule_panel, textvariable=variable).grid(row=index, column=1, sticky="ew", pady=5)
        self.schedule_panel.columnconfigure(1, weight=1)
        self.schedule_note = ttk.Label(form, text="Blank overrides use the plan's schedule. Enter dates here before Copy Agent Prompt to include them in the prompt. Checkpoint-only plans default to 30 days, Sundays off.",
                                       style="Muted.TLabel", wraplength=700)
        self.schedule_note.pack(anchor="w", pady=8)
        self.auto_include = tk.BooleanVar(value=True)
        self.auto_include_changed = False
        self.auto_include.trace_add("write", lambda *_: setattr(self, "auto_include_changed", True))
        ttk.Checkbutton(form, text="Include uncovered files automatically (configs first, other files last)",
                        variable=self.auto_include).pack(anchor="w", pady=12)
        self.create_status = tk.StringVar(value="Dates, rest days and working hours come from the plan's schedule.")
        ttk.Label(form, textvariable=self.create_status, wraplength=700).pack(anchor="w", pady=10)
        actions = ttk.Frame(self, padding=(30, 16))
        actions.pack(fill="x", side="bottom")
        ttk.Button(actions, text="Back to workspace", command=self.destroy).pack(side="right")
        self.create_button = ttk.Button(actions, text="Verify & create draft", style="Accent.TButton", command=self._create)
        self.create_button.pack(side="right", padx=10)

    def destroy(self):
        master = self.master
        super().destroy()
        if master.winfo_exists() and master.workspace_shell.winfo_exists():
            master.workspace_shell.pack(fill="both", expand=True)
            master.title("GITron · Workspace")

    def _choose(self, kind):
        path = (filedialog.askdirectory(parent=self) if kind == "folder" else
                filedialog.askopenfilename(parent=self, filetypes=[("Project ZIP" if kind == "zip" else "Commit plan", "*.zip" if kind == "zip" else "*.json")]))
        if path:
            self.fields["plan" if kind == "plan" else "source"].set(path)

    def _prompt(self):
        from .core import generate_agent_plan_prompt
        source = self.fields["source"].get()
        try:
            requested_schedule = self._schedule_overrides()
        except ValueError as exc:
            self._create_failed(exc)
            return
        def copied(text):
            if self.winfo_exists():
                self.clipboard_clear()
                self.clipboard_append(text)
                self.create_status.set("Agent prompt copied. Give it to your coding agent, then select its commit_plan.json.")
        self.submit(lambda: generate_agent_plan_prompt(source, requested_schedule), copied, self._create_failed)

    def _schedule_overrides(self):
        values = {}
        for key, variable in self.schedule_fields.items():
            override = variable.get().strip()
            if override:
                values[key] = (int(override) if key == "total_days" else
                               [int(day.strip()) for day in override.split(",")] if key == "rest_weekdays" else override)
        return values

    def _create(self):
        from .core import verify_and_compile_plan
        values = {key: variable.get().strip() for key, variable in self.fields.items()}
        try:
            plan = json.loads(pathlib.Path(values["plan"]).read_bytes()) if values["plan"] else {}
            if not isinstance(plan, dict):
                raise GITronError("Plan must be a JSON object")
            plan["auto_include_uncovered"] = (self.auto_include.get() if self.auto_include_changed else plan.get("auto_include_uncovered", True))
            schedule = plan.setdefault("schedule", {})
            for key, value in self._schedule_overrides().items():
                schedule[key] = value
                if key == "total_days":
                    schedule.pop("end_date", None)
        except (OSError, ValueError, TypeError) as exc:
            self._create_failed(exc)
            return
        self.create_button.state(["disabled"])
        self.create_status.set("Freezing source, checking the plan and replaying commits…")
        started = self.submit(lambda: verify_and_compile_plan(values["source"], plan,
                              timezone=values["timezone"], remote=values["remote"], branch=values["branch"]),
                              self._created, self._create_failed)
        if not started:
            self.create_button.state(["!disabled"])
            self.create_status.set("Another operation is running. Try again when it finishes.")

    def _created(self, _project_id):
        if self.winfo_exists():
            self.destroy()

    def _create_failed(self, exc):
        if not self.winfo_exists():
            return
        self.create_button.state(["!disabled"])
        self.create_status.set(str(exc))
        self.lift()
        messagebox.showerror("Plan verification", str(exc), parent=self)


class GITronDesktop(tk.Tk):
    def __init__(self):
        super().__init__()
        configure_theme(self)
        self.title("GITron · Studio")
        self.geometry("1320x820")
        self.minsize(1180, 720)
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.current_id: str | None = None
        self.current_item: dict | None = None
        self.current_rows: list[dict] = []
        self.status_text = tk.StringVar(value="Ready · data stays on this machine")
        self._layout()
        self.reload_projects()
        self.after(100, self._poll_events)
        self.after(30_000, self._refresh_periodically)
        self.after(1000, self._tick_countdown)

    def _layout(self):
        shell = ttk.Frame(self, padding=20)
        self.workspace_shell = shell
        shell.pack(fill="both", expand=True)
        top = ttk.Frame(shell)
        top.pack(fill="x", pady=(0, 19))
        ttk.Label(top, text="G", style="Section.TLabel", font=("DejaVu Sans", 26, "bold")).pack(side="left", padx=(0, 10))
        brand = ttk.Frame(top)
        brand.pack(side="left")
        ttk.Label(brand, text="GITron", style="Hero.TLabel").pack(anchor="w")
        ttk.Label(brand, text="Local plans · Verified execution", style="Muted.TLabel").pack(anchor="w")
        ttk.Button(top, text="＋  New plan", style="Accent.TButton", command=self.new_project).pack(side="right", padx=(8, 0))
        ttk.Button(top, text="Import plan", command=self.import_json).pack(side="right", padx=(8, 0))
        ttk.Button(top, text="↻  Refresh", command=self.reload_projects).pack(side="right")
        body = ttk.Frame(shell)
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body, style="Panel.TFrame", padding=17)
        left.pack(side="left", fill="y", padx=(0, 18))
        left.configure(width=245)
        left.pack_propagate(False)
        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True)
        ttk.Label(left, text="YOUR PROJECTS", style="PanelMuted.TLabel",
                  font=("DejaVu Sans", 9, "bold")).pack(anchor="w", pady=(0, 12))
        self.projects = ttk.Treeview(left, columns=("status",), show="tree headings", selectmode="browse", height=18)
        self.projects.heading("#0", text="Name")
        self.projects.heading("status", text="State")
        self.projects.column("#0", width=139)
        self.projects.column("status", width=75)
        self.projects.pack(fill="both", expand=True)
        self.projects.bind("<<TreeviewSelect>>", self._choose_project)
        ttk.Label(left, text="01  IMPORT  ·  02  REVIEW\n03  ACTIVATE  ·  04  REPLAY",
                  style="PanelMuted.TLabel", justify="left").pack(anchor="w", pady=(18, 0))
        ttk.Label(right, text="WORKSPACE / PLAN OVERVIEW", style="Section.TLabel").pack(anchor="w")
        self.header = ttk.Label(right, text="Create a plan to get started", style="Title.TLabel")
        self.header.pack(anchor="w")
        self.summary = ttk.Label(right, text="Choose a project folder or ZIP and its commit plan. Verify and review before activation.",
                                 style="Muted.TLabel", wraplength=900)
        self.summary.pack(anchor="w", pady=(5, 16))
        metrics = ttk.Frame(right)
        metrics.pack(fill="x", pady=(0, 15))
        self.metric_values = {}
        for title, key in (("COMMITS PUSHED", "pushed"), ("ACTIVE / REST DAYS", "days"),
                           ("CURRENT PHASE", "phase"), ("NEXT COMMIT", "next")):
            card = ttk.Frame(metrics, style="Card.TFrame", padding=(16, 11))
            card.pack(side="left", fill="x", expand=True, padx=(0, 9))
            ttk.Label(card, text=title, style="CardCaption.TLabel").pack(anchor="w")
            value = ttk.Label(card, text="—", style="CardValue.TLabel", wraplength=210)
            value.pack(anchor="w", pady=(4, 0))
            self.metric_values[key] = value
        self.plan_progress = ttk.Progressbar(right, mode="determinate", maximum=100)
        self.plan_progress.pack(fill="x", pady=(0, 16))
        heatcard = ttk.Frame(right, style="Panel.TFrame", padding=(14, 12))
        heatcard.pack(fill="x", pady=(0, 15))
        ttk.Label(heatcard, text="ACTIVITY CALENDAR", style="PanelMuted.TLabel").pack(anchor="w", pady=(0, 6))
        self.heatmap = tk.Canvas(heatcard, height=48, background=PANEL, highlightthickness=0)
        self.heatmap.pack(fill="x")
        ttk.Label(heatcard, text="■ Pushed    ■ Catch-up    ■ Pending    ■ Rest day    ■ Failed",
                  style="PanelMuted.TLabel").pack(anchor="w", pady=(7, 0))
        self.heatmap.bind("<Configure>", lambda _event: self.current_item and self._draw_heatmap(self.current_item, self.current_rows))
        actions = ttk.Frame(right)
        actions.pack(fill="x", pady=(0, 9))
        self.action_buttons = {}
        for label, callback, style in (("▶  Activate / Pause", self.change_state, "Accent.TButton"),
                                       ("Push next", self.push_next, "TButton"),
                                       ("Set remote", self.edit_remote, "TButton"),
                                       ("GitHub token", self.edit_token, "TButton"),
                                       ("Verify remote", self.check_remote, "TButton"),
                                       ("Export", self.export, "TButton"),
                                       ("Delete plan", self.delete_plan, "Danger.TButton")):
            button = ttk.Button(actions, text=label, style=style, command=callback)
            button.pack(side="left", padx=(0, 7))
            self.action_buttons[label] = button
        ttk.Label(right, text="COMMIT TIMELINE", style="Section.TLabel").pack(anchor="w", pady=(5, 7))
        pane = ttk.Panedwindow(right, orient="vertical")
        pane.pack(fill="both", expand=True)
        commit_panel = ttk.Frame(pane)
        diff_panel = ttk.Frame(pane)
        pane.add(commit_panel, weight=3)
        pane.add(diff_panel, weight=2)
        columns = ("day", "time", "phase", "message", "status", "sha")
        self.timeline = ttk.Treeview(commit_panel, columns=columns, show="headings", selectmode="browse", height=4)
        for column, width in (("day", 45), ("time", 160), ("phase", 150), ("message", 270),
                              ("status", 85), ("sha", 90)):
            self.timeline.heading(column, text=column.title())
            self.timeline.column(column, width=width, stretch=column in {"phase", "message"})
        self.timeline.pack(fill="both", expand=True)
        self.timeline.bind("<Double-1>", lambda _event: self.view_diff())
        self.timeline.bind("<<TreeviewSelect>>", lambda _event: self._show_selected_preview())
        self.timeline.tag_configure("PUSHED", foreground=ACCENT)
        self.timeline.tag_configure("CATCH_UP", foreground=AMBER)
        self.timeline.tag_configure("FAILED", foreground=THEME["text_primary"])
        secondary = ttk.Frame(commit_panel)
        secondary.pack(fill="x", side="bottom", before=self.timeline, pady=(6, 0))
        for label, callback in (("View diff", self.view_diff), ("Edit commit", self.edit_commit),
                                ("Move day", self.move_day), ("Install timer", self.install_timer)):
            ttk.Button(secondary, text=label, command=callback).pack(side="left", padx=(0, 7))
        ttk.Label(diff_panel, text="CHANGES", style="Section.TLabel").pack(anchor="w", pady=(13, 5))
        self.preview = ScrolledText(diff_panel, wrap="none", height=4, font=("DejaVu Sans Mono", 9),
                                    background=THEME["bg_input"], foreground=TEXT, insertbackground=TEXT,
                                    borderwidth=0, highlightthickness=1, highlightbackground=THEME["border_subtle"], highlightcolor=THEME["border_focus"],
                                    selectbackground=THEME["bg_selected"], relief="flat", padx=12, pady=9)
        self.preview.pack(fill="both", expand=True)
        self.preview.tag_configure("add", foreground=THEME["diff_add_fg"])
        self.preview.tag_configure("remove", foreground=THEME["diff_del_fg"])
        self.preview.tag_configure("hunk", foreground=THEME["diff_hunk_fg"])
        self.preview.configure(state="disabled")
        ttk.Label(shell, textvariable=self.status_text, style="Muted.TLabel").pack(fill="x", side="bottom", before=body, pady=(11, 0))
        self.progress = ttk.Progressbar(shell, mode="indeterminate", length=180)

    def _run(self, work, success=None, failure=None, label="Working…") -> bool:
        if self.busy:
            return False
        self.busy = True
        self.status_text.set(label)
        self.progress.pack(fill="x", pady=(5, 0))
        self.progress.start(12)

        def target():
            try:
                self.events.put((True, work(), success, failure))
            except Exception as exc:
                self.events.put((False, exc, success, failure))

        threading.Thread(target=target, daemon=True).start()
        return True

    def _poll_events(self):
        try:
            while True:
                okay, value, success, failure = self.events.get_nowait()
                self.busy = False
                self.progress.stop()
                self.progress.pack_forget()
                if okay:
                    self.status_text.set("Ready · data stays on this machine")
                    self.reload_projects(select=value if isinstance(value, str) and len(value) == 32 else self.current_id)
                    if success:
                        success(value)
                else:
                    self.status_text.set("Action failed")
                    self.reload_projects(select=self.current_id)
                    if failure:
                        failure(value)
                    else:
                        messagebox.showerror("GITron", str(value), parent=self)
        except queue.Empty:
            pass
        finally:
            self.after(100, self._poll_events)

    def _refresh_periodically(self):
        if not self.busy:
            self.reload_projects(select=self.current_id)
        self.after(30_000, self._refresh_periodically)

    def reload_projects(self, select: str | None = None):
        try:
            with connect() as db:
                rows = [dict(row) for row in db.execute("""SELECT p.id,p.name,p.status,
                         EXISTS(SELECT 1 FROM commits c WHERE c.project_id=p.id AND c.status='FAILED') AS has_error
                         FROM projects p ORDER BY p.created_at DESC""")]
            old_projects = self.projects.get_children()
            if old_projects:
                self.projects.delete(*old_projects)
            for row in rows:
                state = "ERROR" if row["has_error"] else row["status"]
                self.projects.insert("", "end", iid=row["id"], text=row["name"],
                                     values=(state,), tags=(state,))
            for status, color in {"DRAFT": MUTED, "ACTIVE": ACCENT, "PAUSED": AMBER,
                                  "COMPLETED": THEME["text_secondary"], "ERROR": THEME["text_primary"]}.items():
                self.projects.tag_configure(status, foreground=color)
            chosen = select or self.current_id
            if chosen and self.projects.exists(chosen):
                self.projects.selection_set(chosen)
                self.load_project(chosen)
            elif rows:
                self.projects.selection_set(rows[0]["id"])
                self.load_project(rows[0]["id"])
            else:
                self.current_id = None
                self.current_item = None
                self.current_rows = []
                self.header.configure(text="Create a plan to get started")
                self.summary.configure(text="Choose a project folder or ZIP and its commit plan. Verify and review before activation.")
                for value in self.metric_values.values():
                    value.configure(text="—")
                self.plan_progress.configure(value=0)
                old_commits = self.timeline.get_children()
                if old_commits:
                    self.timeline.delete(*old_commits)
                self.heatmap.delete("all")
                self._show_selected_preview()
                self._set_action_states(None)
        except (GITronError, OSError, subprocess.CalledProcessError) as exc:
            self.status_text.set(str(exc))

    def _choose_project(self, _event):
        selection = self.projects.selection()
        if selection:
            self.load_project(selection[0])

    def load_project(self, pid: str):
        with connect() as db:
            item = project(db, pid)
            rows = commits(db, pid)
        self.current_id, self.current_item, self.current_rows = pid, item, rows
        self._set_action_states(item)
        pushed = sum(row["status"] == "PUSHED" for row in rows)
        next_row = next((row for row in rows if row["status"] != "PUSHED"), None)
        countdown = self._countdown(next_row)
        section = next((section for section in item["workflow_sections"]
                        if next_row and section["title"] == next_row["phase"]), None)
        phase = section["title"] if section else next_row["phase"] if next_row else "Complete"
        stats = item["analysis_stats"]
        display_state = "ERROR" if any(row["status"] == "FAILED" for row in rows) else item["status"]
        self.header.configure(text=f"{item['name']} · {display_state}")
        self.summary.configure(text=f"{pushed}/{len(rows)} commits pushed · {item['days']} days · "
                                    f"{item['timezone']} · {stats.get('planning_mode', 'legacy')} · "
                                    f"{stats.get('files', 0)} files · {stats.get('parsed_files', 0)} sliced files · "
                                    f"{item['remote'] or 'Remote not set'}")
        self.metric_values["pushed"].configure(text=f"{pushed} / {len(rows)}")
        self.metric_values["days"].configure(text=f"{stats.get('active_days', item['days'])} / {len(item['rest_days'])}")
        self.metric_values["phase"].configure(text=phase[:24])
        self.metric_values["next"].configure(text=countdown)
        self.plan_progress.configure(value=100 * pushed / max(1, len(rows)))
        old_commits = self.timeline.get_children()
        if old_commits:
            self.timeline.delete(*old_commits)
        for row in rows:
            status = "CATCH_UP" if row.get("processing_state") == "CATCH_UP" or \
                     row["status"] == "PUSHED" and row.get("catchup") else row["status"]
            self.timeline.insert("", "end", iid=str(row["id"]), values=(
                row["day"], row["scheduled_at"][:19], row["phase"], row["message"],
                status, (row["sha"] or "")[:8]), tags=(status,))
        self._draw_heatmap(item, rows)
        self._show_selected_preview()

    def _set_action_states(self, item: dict | None) -> None:
        enabled = {
            "▶  Activate / Pause": bool(item and item["status"] in {"DRAFT", "ACTIVE", "PAUSED"}),
            "Push next": bool(item and item["status"] == "ACTIVE"),
            "Set remote": bool(item and item["status"] == "DRAFT"),
            "GitHub token": bool(item and item["remote"].startswith("https://github.com/")),
            "Verify remote": bool(item and item["remote"]),
            "Export": bool(item),
            "Delete plan": bool(item),
        }
        for label, button in self.action_buttons.items():
            button.state(["!disabled"] if enabled[label] else ["disabled"])

    @staticmethod
    def _countdown(row: dict | None) -> str:
        if not row:
            return "Complete"
        seconds = max(0, int((dt.datetime.fromisoformat(row["scheduled_at"]) -
                              dt.datetime.now(dt.timezone.utc)).total_seconds()))
        return "Due now" if seconds == 0 else f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"

    def _tick_countdown(self):
        if self.current_rows:
            next_row = next((row for row in self.current_rows if row["status"] != "PUSHED"), None)
            self.metric_values["next"].configure(text=self._countdown(next_row))
        self.after(1000, self._tick_countdown)

    def _draw_heatmap(self, item: dict, rows: list[dict]):
        self.heatmap.delete("all")
        colors = {"PUSHED": THEME["cell_pushed"], "CATCH_UP": THEME["cell_catchup"],
                  "FAILED": THEME["cell_catchup"], "REST_DAY": THEME["cell_rest"],
                  "COMMITTED": THEME["cell_catchup"], "PENDING": THEME["cell_pending"]}
        by_day: dict[int, str] = {}
        for row in rows:
            state = "CATCH_UP" if row.get("processing_state") == "CATCH_UP" or \
                    row["status"] == "PUSHED" and row.get("catchup") else row["status"]
            priority = {"PUSHED": 1, "CATCH_UP": 2, "PENDING": 3, "COMMITTED": 3, "FAILED": 4}
            previous = by_day.get(row["day"])
            if previous is None or priority[state] > priority[previous]:
                by_day[row["day"]] = state
        cell = 16
        columns = max(1, min(52, (self.heatmap.winfo_width() or 780) // 21))
        for day in range(1, item["days"] + 1):
            x = 5 + ((day - 1) % columns) * (cell + 5)
            y = 5 + ((day - 1) // columns) * (cell + 5)
            state = by_day.get(day, "REST_DAY" if day in item["rest_days"] else "EMPTY")
            rectangle = self.heatmap.create_rectangle(x, y, x + cell, y + cell,
                                                        fill=colors.get(state, THEME["cell_pending"]), outline=THEME["border_subtle"], width=1)
            self.heatmap.tag_bind(rectangle, "<Button-1>", lambda _event, chosen=day: self._select_day(chosen))
            if state in {"REST_DAY", "FAILED", "CATCH_UP"}:
                badge = self.heatmap.create_text(x + cell / 2, y + cell / 2, text={"REST_DAY": "–", "FAILED": "!", "CATCH_UP": "·"}[state], fill=MUTED)
                self.heatmap.tag_bind(badge, "<Button-1>", lambda _event, chosen=day: self._select_day(chosen))
        self.heatmap.configure(height=max(48, 10 + ((item["days"] - 1) // columns + 1) * (cell + 5)))

    def _select_day(self, day: int):
        if day in self.current_item["rest_days"]:
            self.status_text.set(f"Day {day}: planned rest day")
            return
        for row in self.current_rows:
            if row["day"] == day:
                self.timeline.selection_set(str(row["id"]))
                self.timeline.see(str(row["id"]))
                break

    def _workflow_context(self, row: dict) -> str:
        section = next((section for section in self.current_item["workflow_sections"]
                        if section["title"] == row["phase"]), None)
        if not section:
            return row["phase"]
        return (f"{section['title']} · PDF pages {section['page_range'][0]}–{section['page_range'][1]}\n"
                f"{section['architectural_summary']}\n"
                f"Entities: {', '.join(section['technical_entities'][:12]) or 'none detected'}")

    def _show_selected_preview(self):
        if not hasattr(self, "preview"):
            return
        row = self._selected_commit()
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        if row:
            heading = f"{row['message']}\n\n"
            self.preview.insert("end", heading, "hunk")
            for line in _diff(self.current_id, self.current_rows, row).splitlines(keepends=True):
                tag = "add" if line.startswith("+") and not line.startswith("+++") else \
                      "remove" if line.startswith("-") and not line.startswith("---") else \
                      "hunk" if line.startswith("@@") else ""
                self.preview.insert("end", line, tag)
        self.preview.configure(state="disabled")

    def _selected_commit(self) -> dict | None:
        selection = self.timeline.selection()
        return next((row for row in self.current_rows if selection and str(row["id"]) == selection[0]), None)

    def new_project(self):
        existing = getattr(self, "new_project_dialog", None)
        if existing and existing.winfo_exists():
            existing.lift()
            existing.focus_set()
            return
        self.new_project_dialog = NewProjectDialog(
            self, lambda work, success, failure: self._run(
                work, success=success, failure=failure, label="Freezing source and verifying plan…"))

    def import_json(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("GITron JSON plan", "*.json")])
        if path:
            try:
                data = pathlib.Path(path).read_bytes()
                document = json.loads(data)
                if isinstance(document, dict) and "blobs_base64" in document:
                    self._run(lambda: import_plan_json(data), label="Validating backup…")
                else:
                    self.new_project()
                    self.new_project_dialog.fields["plan"].set(path)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Import plan", str(exc), parent=self)

    def edit_commit(self):
        row = self._selected_commit()
        if not row or not self.current_id:
            return
        if self.current_item["status"] != "DRAFT":
            messagebox.showinfo("GITron", "Only draft commits can be edited.", parent=self)
            return
        message = simpledialog.askstring("Commit message", "Conventional Commit subject", initialvalue=row["message"], parent=self)
        if message is None:
            return
        phase = simpledialog.askstring("Workflow phase", "Phase name", initialvalue=row["phase"], parent=self)
        if phase is None:
            return
        scheduled = simpledialog.askstring("Scheduled time", "ISO time with UTC offset", initialvalue=row["scheduled_at"], parent=self)
        if scheduled is None:
            return
        try:
            with connect() as db:
                update_commit(db, self.current_id, row["id"], message=message, phase=phase, scheduled_at=scheduled)
            self.load_project(self.current_id)
        except GITronError as exc:
            messagebox.showerror("GITron", str(exc), parent=self)

    def move_day(self):
        row = self._selected_commit()
        if not row or not self.current_id or not self.current_item:
            return
        day = simpledialog.askinteger("Move commit", f"Target working day (1–{self.current_item['days']})",
                                      initialvalue=row["day"], minvalue=1, maxvalue=self.current_item["days"], parent=self)
        if day is None:
            return
        try:
            with connect() as db:
                move_commit_day(db, self.current_id, row["id"], day)
            self.load_project(self.current_id)
        except GITronError as exc:
            messagebox.showerror("GITron", str(exc), parent=self)

    def view_diff(self):
        row = self._selected_commit()
        if not row or not self.current_id:
            return
        window = tk.Toplevel(self)
        window.title(f"Day {row['day']} · {row['message']}")
        window.geometry("900x650")
        window.configure(background=BG)
        ttk.Label(window, text=f"DAY {row['day']}  /  {row['phase']}", style="Section.TLabel").pack(
            anchor="w", padx=18, pady=(16, 3))
        ttk.Label(window, text=row["message"], style="Title.TLabel").pack(anchor="w", padx=18, pady=(0, 12))
        ttk.Label(window, text=self._workflow_context(row) + f"\nGit SHA: {row['sha'] or 'pending'}",
                  style="Muted.TLabel", wraplength=850, justify="left").pack(anchor="w", padx=18, pady=(0, 12))
        view = ScrolledText(window, wrap="none", font=("DejaVu Sans Mono", 10),
                            background=THEME["bg_input"], foreground=TEXT, insertbackground=TEXT,
                                    borderwidth=0, highlightthickness=1, highlightbackground=THEME["border_subtle"], highlightcolor=THEME["border_focus"],
                            selectbackground=THEME["bg_selected"], relief="flat", padx=14, pady=12)
        view.pack(fill="both", expand=True, padx=18, pady=(0, 18))
        view.tag_configure("add", foreground=THEME["diff_add_fg"])
        view.tag_configure("remove", foreground=THEME["diff_del_fg"])
        view.tag_configure("hunk", foreground=THEME["diff_hunk_fg"])
        for line in _diff(self.current_id, self.current_rows, row).splitlines(keepends=True):
            tag = "add" if line.startswith("+") and not line.startswith("+++") else \
                  "remove" if line.startswith("-") and not line.startswith("---") else \
                  "hunk" if line.startswith("@@") else ""
            view.insert("end", line, tag)
        view.configure(state="disabled")

    def edit_remote(self):
        if not self.current_id or not self.current_item:
            return
        value = simpledialog.askstring("Remote", "Credential-free GitHub URL or local bare repository path",
                                       initialvalue=self.current_item["remote"], parent=self)
        if value is None:
            return
        try:
            with connect() as db:
                set_remote(db, self.current_id, value.strip())
            self.load_project(self.current_id)
        except GITronError as exc:
            messagebox.showerror("GITron", str(exc), parent=self)

    def edit_token(self):
        if not self.current_id or not self.current_item:
            return
        if not self.current_item["remote"].startswith("https://github.com/"):
            messagebox.showinfo("GITron", "Set a GitHub HTTPS remote to use a token, or use SSH authentication.", parent=self)
            return
        token = simpledialog.askstring("GitHub token", "Fine-grained GitHub token for this project",
                                       show="*", parent=self)
        if token is None:
            return
        try:
            from .auth import set_token
            set_token(self.current_id, token.strip())
            self.status_text.set("Token saved in the OS keyring")
        except GITronError as exc:
            messagebox.showerror("GITron", str(exc), parent=self)

    def change_state(self):
        if not self.current_id or not self.current_item:
            return
        current = self.current_item["status"]
        target = {"DRAFT": "ACTIVE", "ACTIVE": "PAUSED", "PAUSED": "ACTIVE"}.get(current)
        if not target:
            return
        if current == "DRAFT" and not messagebox.askyesno("Activate schedule",
                "Activate this reviewed plan? The background worker may push due commits to the configured remote.", parent=self):
            return
        if target == "ACTIVE":
            from .__main__ import activate_project
            pid = self.current_id
            def activated(result):
                if result["error"]:
                    state = result["status"].lower()
                    self.status_text.set(f"Schedule {state} · push needs attention: {result['error']}")
                    messagebox.showwarning("Push needs attention", result["error"], parent=self)
                else:
                    state = "completed" if result["status"] == "COMPLETED" else "active"
                    pushed = result["pushed_now"]
                    next_time = result["next_scheduled_at"] or "all commits pushed"
                    self.status_text.set(f"Schedule {state} · {pushed} commit(s) pushed now · next: {next_time}")
                    messagebox.showinfo("GITron schedule started",
                                        f"Schedule {state}. {pushed} due commit(s) pushed now.\nNext: {next_time}", parent=self)
            self._run(lambda: activate_project(pid), success=activated,
                      label="Starting schedule and checking due commits…")
            return
        try:
            with connect() as db:
                set_project_state(db, self.current_id, target)
            self.load_project(self.current_id)
            self.status_text.set("Schedule paused")
        except GITronError as exc:
            messagebox.showerror("GITron", str(exc), parent=self)

    def delete_plan(self):
        if not self.current_id or not self.current_item:
            return
        pid, name, state = self.current_id, self.current_item["name"], self.current_item["status"]
        if not messagebox.askyesno("Delete local plan",
                f"Delete '{name}' ({state}) and its local snapshots?\n\n"
                "This stops GITron's future pushes for this plan. Commits already on GitHub remain there.",
                parent=self):
            return
        self._run(lambda: {"deleted": delete_project(pid)},
                  success=lambda result: self.status_text.set(f"Deleted local plan: {result['deleted']}"),
                  label="Deleting local plan…")

    def push_next(self):
        if self.current_id and self.current_item and self.current_item["status"] == "ACTIVE":
            pid = self.current_id
            def finished(results):
                with connect() as db:
                    rows = commits(db, pid)
                failed = next((row for row in rows if row["status"] == "FAILED"), None)
                if failed:
                    self.status_text.set("Push failed · retry is scheduled")
                    messagebox.showwarning("Push needs attention", failed["error"], parent=self)
                else:
                    self.status_text.set(f"Pushed {len(results)} commit(s) · remote status refreshed")
            self._run(lambda: run_due(pid, force_next=True), success=finished,
                      label="Pushing next commit…")

    def export(self):
        if not self.current_id:
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json",
                                            filetypes=[("JSON", "*.json"), ("Markdown", "*.md"),
                                                       ("PDF", "*.pdf"), ("CSV", "*.csv")])
        if not path:
            return
        format = pathlib.Path(path).suffix.lower().lstrip(".")
        try:
            with connect() as db:
                body, _, _ = export_plan(db, self.current_id, format)
            pathlib.Path(path).write_bytes(body)
            self.status_text.set(f"Exported {path}")
        except (GITronError, OSError) as exc:
            messagebox.showerror("GITron", str(exc), parent=self)

    def install_timer(self):
        from .__main__ import install_timer
        self._run(install_timer, label="Installing background timer…")

    def check_remote(self):
        if not self.current_id:
            return
        pid = self.current_id
        def finished(result):
            if result["matches"] and result["expected_remote_sha"] != result["last_pushed_sha"]:
                message = (f"Remote branch matches the adopted merge {result['remote_sha'][:12]}. "
                           f"GITron's last planned commit is {result['last_pushed_sha'][:12]}.")
            elif result["matches"] and result["pushed_commits"]:
                message = (f"GitHub branch matches GITron's last pushed SHA: {result['remote_sha'][:12]}. "
                           f"{result['pushed_commits']}/{result['total_commits']} commits pushed.")
            elif result["matches"]:
                message = "The remote branch is empty; no GITron commits have been pushed yet."
            else:
                from .worker import remote_conflict_message
                message = remote_conflict_message(result["branch"],
                                                  result["expected_remote_sha"], result["remote_sha"])
            self.status_text.set(message)
            (messagebox.showinfo if result["matches"] else messagebox.showwarning)(
                "Remote verification", message, parent=self)
        self._run(lambda: verify_remote(pid), success=finished, label="Checking remote branch…")


def run_desktop() -> None:
    app = GITronDesktop()
    app.mainloop()
