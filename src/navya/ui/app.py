"""Tkinter window: task box, live switch, controls, approvals and activity log."""

from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from navya.approvals import ApprovalRequest
from navya.ui.session import MODES, UiSession
from navya.voice import listen_once

BG, PANEL, TEXT, MUTED = "#0f1419", "#1a2129", "#e6edf3", "#8b98a5"
ACCENT, OK, WARN, BAD = "#4c8dff", "#3fb950", "#e3a008", "#f85149"
FONT = "Segoe UI"


class NavyaApp:
    """All widgets live on the Tk thread; work runs on one background thread."""

    def __init__(
        self,
        root: tk.Tk | tk.Toplevel,
        base_dir: Path | None = None,
        confirm: Callable[[str, str], bool] | None = None,
        approval_dialog: Callable[[ApprovalRequest], bool] | None = None,
        listen: Callable[[], str] = listen_once,
    ) -> None:
        self.root = root
        self.listen = listen
        self.confirm = confirm or (lambda t, m: messagebox.askyesno(t, m, default="no"))
        self.approval_dialog = approval_dialog or self._approval_window
        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.session = UiSession(
            lambda text, kind: self._events.put(("log", (text, kind))),
            self._approve_from_worker,
            base_dir,
        )
        self.live = tk.BooleanVar(root, value=False)
        self.mode = tk.StringVar(root, value=MODES[0])
        self.status = tk.StringVar(root, value="Ready.")
        self._busy = False
        self._build()
        self._poll()

    # ----- layout -------------------------------------------------------
    def _build(self) -> None:
        root = self.root
        root.title("Navya")
        scale = max(1.0, root.winfo_fpixels("1i") / 96)
        root.geometry(f"{int(820 * scale)}x{int(600 * scale)}")
        root.minsize(700, 480)
        root.configure(bg=BG)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=TEXT, font=(FONT, 10))
        style.configure("TButton", background=PANEL, padding=(14, 7), borderwidth=0)
        style.map("TButton", background=[("active", "#26303b"), ("disabled", BG)],
                  foreground=[("disabled", MUTED)])
        style.configure("Run.TButton", background=ACCENT, foreground="white")
        style.map("Run.TButton", background=[("active", "#3a7bec"), ("disabled", PANEL)])
        style.configure("TCheckbutton", background=BG)
        style.map("TCheckbutton", background=[("active", BG)])
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL, arrowcolor=TEXT)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL)],
                  foreground=[("readonly", TEXT)])

        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=20, pady=(16, 8))
        tk.Label(header, text="Navya", bg=BG, fg=TEXT, font=(FONT, 20, "bold")).pack(side="left")
        tk.Label(header, text="local desktop agent", bg=BG, fg=MUTED, font=(FONT, 10)).pack(
            side="left", padx=10, pady=(8, 0))
        self.badge = tk.Label(header, font=(FONT, 9, "bold"), padx=12, pady=4)
        self.badge.pack(side="right")
        self._show_badge()

        box = tk.Frame(root, bg=BG)
        box.pack(fill="x", padx=20)
        self.speak_button = ttk.Button(box, text="Speak", command=self.speak)
        self.speak_button.pack(side="right", padx=(10, 0), fill="y")
        self.goal = tk.Text(box, width=1, height=3, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                            relief="flat", wrap="word", font=(FONT, 12), padx=12, pady=10)
        self.goal.pack(side="left", fill="x", expand=True)
        self.goal.bind("<Control-Return>", self._on_enter)

        options = tk.Frame(root, bg=BG)
        options.pack(fill="x", padx=20, pady=(10, 0))
        ttk.Combobox(options, textvariable=self.mode, values=MODES, state="readonly",
                     width=24).pack(side="left")
        self.live_check = ttk.Checkbutton(options, text="Allow real actions", variable=self.live,
                                          command=self.toggle_live)
        self.live_check.pack(side="left", padx=16)

        actions = tk.Frame(root, bg=BG)
        actions.pack(fill="x", padx=20, pady=10)
        self.run_button = ttk.Button(actions, text="Run  (Ctrl+Enter)", style="Run.TButton",
                                     command=self.start)
        self.run_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="Stop", command=self.session.stop,
                                      state="disabled")
        self.stop_button.pack(side="right")
        self.resume_button = ttk.Button(actions, text="Resume", command=self.session.resume,
                                        state="disabled")
        self.resume_button.pack(side="right", padx=8)
        self.pause_button = ttk.Button(actions, text="Pause", command=self.session.pause,
                                       state="disabled")
        self.pause_button.pack(side="right")

        tk.Label(root, textvariable=self.status, bg=BG, fg=MUTED, anchor="w").pack(
            side="bottom", fill="x", padx=20, pady=8)
        area = tk.Frame(root, bg=PANEL)
        area.pack(fill="both", expand=True, padx=20)
        self.log = tk.Text(area, width=1, height=1, bg=PANEL, fg=TEXT, relief="flat", wrap="word", font=(FONT, 10),
                           padx=14, pady=12, state="disabled")
        scroll = ttk.Scrollbar(area, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        for kind, colour in {"info": MUTED, "step": ACCENT, "result": OK, "warning": WARN,
                             "error": BAD, "answer": TEXT}.items():
            self.log.tag_configure(kind, foreground=colour)
        self.log.tag_configure("heading", font=(FONT, 11, "bold"), spacing1=10)
        self._write("Dry run is on: tasks are planned and read-only steps run, but nothing is "
                    "changed until you allow real actions.", "info")
        self.goal.focus_set()

    def _on_enter(self, _event: object) -> str:
        self.start()
        return "break"

    def _show_badge(self) -> None:
        live = self.live.get()
        self.badge.configure(text="LIVE ACTIONS" if live else "DRY RUN",
                             bg=BAD if live else PANEL, fg="white" if live else OK)

    def _write(self, text: str, kind: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", kind)
        self.log.configure(state="disabled")
        self.log.see("end")

    # ----- actions ------------------------------------------------------
    def toggle_live(self) -> None:
        if self.live.get() and not self.confirm(
            "Allow real actions?",
            "Navya will be able to create files and control allowlisted apps. "
            "You will still approve each action.",
        ):
            self.live.set(False)
        self._show_badge()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for button in (self.run_button, self.speak_button, self.live_check):
            button.configure(state="disabled" if busy else "normal")
        for button in (self.pause_button, self.resume_button, self.stop_button):
            button.configure(state="normal" if busy else "disabled")

    def start(self) -> None:
        goal = self.goal.get("1.0", "end").strip()
        if self._busy or not goal:
            return
        self._set_busy(True)
        self.status.set("Working...")
        mode, live = self.mode.get(), self.live.get()

        def work() -> None:
            self._events.put(("done", self.session.run(goal, mode, live)))

        threading.Thread(target=work, daemon=True).start()

    def speak(self) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self.status.set("Listening... speak now.")

        def work() -> None:
            try:
                self._events.put(("heard", self.listen()))
            except RuntimeError as exc:
                self._events.put(("unheard", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    # ----- worker <-> window -------------------------------------------
    def _approve_from_worker(self, request: ApprovalRequest) -> bool:
        answered = threading.Event()
        answer = [False]
        self._events.put(("approve", (request, answered, answer)))
        answered.wait(timeout=120)
        return answer[0]

    def _approval_window(self, request: ApprovalRequest) -> bool:
        window = tk.Toplevel(self.root, bg=BG)
        window.title("Approve this action?")
        window.transient(self.root)
        window.attributes("-topmost", True)
        for label, value in (("Action", request.operation), ("Target", request.target),
                             ("Effect", request.consequence)):
            tk.Label(window, text=label, bg=BG, fg=MUTED, anchor="w").pack(
                fill="x", padx=20, pady=(12, 0))
            tk.Label(window, text=value, bg=BG, fg=TEXT, anchor="w", justify="left",
                     wraplength=440, font=(FONT, 11)).pack(fill="x", padx=20)
        chosen = [False]

        def choose(value: bool) -> None:
            chosen[0] = value
            window.destroy()

        row = tk.Frame(window, bg=BG)
        row.pack(fill="x", padx=20, pady=16)
        ttk.Button(row, text="Approve once", style="Run.TButton",
                   command=lambda: choose(True)).pack(side="right")
        deny = ttk.Button(row, text="Deny", command=lambda: choose(False))
        deny.pack(side="right", padx=8)
        deny.focus_set()
        window.bind("<Escape>", lambda _e: choose(False))
        window.grab_set()
        self.root.wait_window(window)
        return chosen[0]

    def _poll(self) -> None:
        if not self.root.winfo_exists():
            return
        try:
            while not self._events.empty():
                kind, value = self._events.get_nowait()
                if kind == "log":
                    self._write(*value)
                elif kind == "approve":
                    request, answered, answer = value
                    try:
                        answer[0] = self.approval_dialog(request)
                    finally:
                        answered.set()
                elif kind == "done":
                    self._set_busy(False)
                    self.status.set(f"Finished: {value.replace('_', ' ')}.")
                elif kind == "heard":
                    self._set_busy(False)
                    self.goal.delete("1.0", "end")
                    self.goal.insert("1.0", value)
                    self.status.set("Check the text, then press Run.")
                else:
                    self._set_busy(False)
                    self.status.set(value)
        finally:
            self.root.after(50, self._poll)


def main() -> None:
    """Open the window and block until it is closed."""

    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined,unused-ignore]
    root = tk.Tk()
    NavyaApp(root)
    root.mainloop()
