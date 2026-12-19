"""Navya desktop window: Windows 11 styling, task history, approvals and activity."""

from __future__ import annotations

import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, cast

from navya.approvals import ApprovalRequest
from navya.config import Settings
from navya.history import TaskHistory
from navya.memory import MemoryStore
from navya.prefs import POINTER_SPEEDS, Preferences
from navya.schedule import ScheduleStore, brief, describe
from navya.scheduler import Scheduler, SchedulerLock
from navya.speech import speak
from navya.spotlight import Spotlight, spotlight_enabled
from navya.tools.desktop import set_pointer_speed
from navya.ui.chat import ChatView, chat_font, friendly, set_text_size
from navya.ui.notice import Notice
from navya.ui.palette import (
    ACCENT,
    BAD,
    BG,
    CARD,
    MUTED,
    TEXT,
    THEMES,
    recolour,
    set_theme,
)
from navya.ui.palette import current as C
from navya.ui.palette import dark_title_bar as _dark_title_bar
from navya.ui.session import MODES, UiSession, default_mode
from navya.ui.settings_panel import SettingsPanel
from navya.voice import listen_once

FONT = "Segoe UI"
MODE_LABELS = ("Simple", "Local AI", "Cloud AI")
EXAMPLES = (
    ("Files", "What files are in my workspace?"),
    ("Web page", "Read https://docs.python.org/3/ and tell me the page title"),
    ("Calculator", "Use the calculator to multiply 12 by 3 and tell me the result"),
    ("Screen", "What does my screen say?"),
    ("WhatsApp (to me)", 'Send "hi, how are you?" to myself on WhatsApp'),
    ("Ask Claude", "Ask Claude to suggest a fun name for my desktop assistant"),
)
STATE_ICON = {"completed": "✓", "failed": "✕", "cancelled": "■", "needs_user_input": "…"}
MARKS = {"step": "  ○ ", "result": "  ✓ ", "skipped": "  – ", "error": "  ✕ ", "warning": "  ! "}
_TOOL_PREFIX = re.compile(r"^[a-z_]+\.[a-z_]+: ")


def default_ai_status() -> str:
    """A one-line summary of whether the local model is usable."""

    from navya.cli import ollama_models
    from navya.planners.openai_compat import NVIDIA_DEFAULT_MODEL

    parts = []
    if default_mode() == "Cloud AI agent":
        name = os.environ.get("NAVYA_NVIDIA_MODEL") or NVIDIA_DEFAULT_MODEL
        parts.append(f"Cloud AI: {name.split('/')[-1]}")
    model = os.environ.get("NAVYA_OLLAMA_MODEL")
    models = ollama_models()
    if models is None:
        parts.append("Local AI: Ollama not running")
    elif not model:
        parts.append("Local AI: no model chosen")
    else:
        ready = any(m == model or m.startswith(model + ":") for m in models)
        parts.append(f"Local AI: {model} {'ready' if ready else 'not downloaded'}")
    return "  ·  ".join(parts)


def _finish_sv_ttk(window: tk.Tk) -> None:
    """Load the missing parts of the Sun Valley theme after an interrupted load."""

    import sv_ttk

    folder = sv_ttk.TCL_THEME_FILE_PATH.parent
    style = ttk.Style(window)
    for name in ("light", "dark"):
        if f"sun-valley-{name}" not in style.theme_names():
            window.tk.call("source", str(folder / "theme" / f"{name}.tcl"))
    # The rest of sv.tcl (fonts and widget hooks) without its two source lines.
    rest = "\n".join(
        line for line in sv_ttk.TCL_THEME_FILE_PATH.read_text(encoding="utf-8").splitlines()
        if not line.startswith("source ")
    )
    handle, name = tempfile.mkstemp(suffix=".tcl", prefix="navya-theme-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(rest)
        window.tk.call("source", name)
    except tk.TclError:
        pass  # fonts or hooks already exist from the first attempt
    finally:
        Path(name).unlink(missing_ok=True)
    window._sv_ttk_loaded = True  # type: ignore[attr-defined]


_IDLE_HINT = "Message Navya…   Enter to send · Shift+Enter for a new line"
_BUSY_HINT = "Add a note while I work, e.g. “use the other file”…"


def greeting(hour: int | None = None) -> str:
    """'Good morning!' and friends, by the clock on this PC."""

    hour = time.localtime().tm_hour if hour is None else hour
    if 5 <= hour < 12:
        return "Good morning!"
    if 12 <= hour < 17:
        return "Good afternoon!"
    if 17 <= hour < 22:
        return "Good evening!"
    return "Hi there, night owl!"


def apply_theme(root: tk.Misc, mode: str = "dark") -> bool:
    """Use the Windows 11 theme (dark or light); never let a theme problem stop the window."""

    import sv_ttk

    window = cast(tk.Tk, root.nametowidget("."))  # the theme belongs to the interpreter
    style = ttk.Style(window)
    name = f"sun-valley-{mode}"
    for attempt in range(3):
        try:
            if name in style.theme_names():
                style.theme_use(name)
            elif attempt == 0 and not {"sun-valley-light", "sun-valley-dark"} & set(
                    style.theme_names()):
                sv_ttk.set_theme(mode, window)
            else:
                _finish_sv_ttk(window)
                style.theme_use(name)
            return True
        except (tk.TclError, OSError):
            time.sleep(0.2)  # a briefly locked file usually reads on the next try
    style.theme_use("clam")
    return False


class NavyaApp:
    """All widgets live on the Tk thread; work runs on one background thread."""

    def __init__(
        self,
        root: tk.Tk | tk.Toplevel,
        base_dir: Path | None = None,
        confirm: Callable[[str, str], bool] | None = None,
        approval_dialog: Callable[[ApprovalRequest], bool] | None = None,
        listen: Callable[[], str] = listen_once,
        ai_status: Callable[[], str] = default_ai_status,
        speaker: Callable[[str], Any] = speak,
        hotkey: str | None = None,
        routine_runner: Callable[[str], str] | None = None,
        schedule_every_ms: int = 20_000,
        teach_run: Callable[[], Any] | None = None,
        find_app: Callable[[str], tuple[str, str] | None] | None = None,
        spotlight: bool | None = None,
        brain_check: Callable[[str], tuple[bool, str]] | None = None,
        ask_text: Callable[[str, str, str], str | None] | None = None,
        notifier: Callable[[str, str], Any] | None = None,
    ) -> None:
        self.speaker = speaker
        self.root = root
        self.listen = listen
        self.confirm = confirm or (lambda t, m: messagebox.askyesno(t, m, default="no"))
        self.approval_dialog = approval_dialog or self._approval_window
        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.spotlight_on = tk.BooleanVar(root, value=spotlight_enabled() if spotlight is None
                                          else spotlight)
        self.spotlight = self._make_spotlight(root)
        self.receipt_window: tk.Toplevel | None = None
        self.receipt_path: Path | None = None
        self.show_receipts = os.environ.get("NAVYA_RECEIPTS", "1") != "0"
        self._receipt_image: Any = None
        self.session = UiSession(
            lambda text, kind: self._events.put(("log", (text, kind))),
            self._approve_from_worker,
            base_dir,
            spotlight=self.spotlight,
        )
        settings = Settings.default(base_dir)
        self._history_store = TaskHistory(
            settings.data_dir / "history.db", settings.history_retention_days
        )
        self._memory = MemoryStore(settings.data_dir / "memory.json")
        self._schedule = ScheduleStore(settings.data_dir / "schedule.json")
        self._schedule_lock = SchedulerLock(settings.data_dir / "scheduler.lock")
        self._schedule_every_ms = schedule_every_ms
        self._schedule_job: str | None = None
        self._routine_runner = routine_runner or self._default_routine_runner(base_dir)
        self.scheduler = Scheduler(
            self._schedule,
            lambda title, message, item: self._events.put(("notice", (title, message, item))),
            self._routine_runner,
        )
        self.notices: list[Notice] = []
        self.base_dir = base_dir
        self._teach_run_factory = teach_run
        self._find_app = find_app
        self._teach: Any = None
        self.teach_bar: tk.Toplevel | None = None
        self.teach_review: tk.Toplevel | None = None
        self.xray_window: Any = None
        self._data_dir = settings.data_dir
        self._workspace_root = settings.workspace_root
        self.live = tk.BooleanVar(root, value=False)
        self.mode = tk.StringVar(root, value=default_mode())
        self.speak_replies = tk.BooleanVar(root, value=False)
        self.conversation = tk.BooleanVar(root, value=False)
        self.status = tk.StringVar(root, value="Ready.")
        self._prefs_path = settings.data_dir / "ui.json"
        self.prefs = Preferences(self._prefs_path)
        if self.prefs.mode:  # the brain you picked in the welcome (or last time)
            self.mode.set(self.prefs.mode)
        self.mode.trace_add("write", lambda *_a: self._remember_mode())
        self.welcome: Any = None
        self._brain_check = brain_check
        self.ask_text = ask_text or self._ask_text_dialog
        self._notifier = notifier
        from navya.watch import shared_watcher

        shared_watcher().notify = lambda title, text: self._events.put(("watched", (title, text)))
        self.settings_panel: SettingsPanel | None = None
        self.turn_buttons: dict[str, Callable[[], None]] = {}
        self.theme = "dark"
        set_theme("dark")  # widgets are made dark, then switched if you chose light
        self._busy = False
        self._scale = max(1.0, root.winfo_fpixels("1i") / 96)
        self._build()
        self._apply_prefs()
        from navya.ui.quickbar import QuickBar

        self.quickbar = QuickBar(root, submit=self.quick_submit, open_main=self.show_main,
                                 scale=self._scale, listen=self.quick_listen)
        if self._saved_theme() == "light":
            self.set_ui_theme("light")
        self._refresh_history()
        self._schedule_job = self.root.after(1500, self._schedule_loop)
        if not self.prefs.welcomed and os.environ.get("NAVYA_WELCOME", "1") != "0":
            self.root.after(300, self.open_welcome)
        threading.Thread(
            target=lambda: self._events.put(("ai", ai_status())), daemon=True
        ).start()
        self._hotkey = None
        if hotkey:
            from navya.hotkey import HotkeyListener

            try:
                listener = HotkeyListener(hotkey, lambda: self._events.put(("summon", None)))
                if listener.start():
                    self._hotkey = listener
                    self.status.set(f"Ready. Press {hotkey.title()} anywhere to call Navya.")
            except ValueError as exc:
                self.status.set(f"Shortcut not set: {exc}")
        self.tray = None
        if hotkey and os.environ.get("NAVYA_TRAY", "1") != "0":
            from navya.ui.tray import TrayIcon

            icon = Path(__file__).resolve().parents[3] / "assets" / "navya.ico"
            tray = TrayIcon(lambda action: self._events.put(("tray", action)), icon)
            if tray.start():
                self.tray = tray
        self._quick_hotkey = None
        quick = os.environ.get("NAVYA_QUICKBAR_HOTKEY", "ctrl+alt+b") if hotkey else ""
        if quick:
            from navya.hotkey import HotkeyListener

            try:
                bar_listener = HotkeyListener(quick, lambda: self._events.put(("quickbar", None)))
                if bar_listener.start():
                    self._quick_hotkey = bar_listener
                    self.status.set(f"{self.status.get()} {quick.title()} opens the quick bar.")
                else:
                    self.status.set(f"{self.status.get()} {quick.title()} is used by another "
                                    "program; set NAVYA_QUICKBAR_HOTKEY for the quick bar.")
            except ValueError as exc:
                self.status.set(f"Quick bar shortcut not set: {exc}")
        self._poll()

    def tray_action(self, action: str) -> None:
        """A choice from the tray icon's menu."""

        if action == "open":
            self.show_main()
        elif action == "quickbar":
            self.toggle_quickbar()
        elif action == "stop":
            self.session.stop()
        elif action == "settings":
            self.show_main()
            self.open_settings()
        elif action == "quit":
            self.root.quit()  # main() closes everything once the loop ends

    def close(self) -> None:
        from navya.watch import shared_watcher

        shared_watcher().cancel_all()  # watches tell you through this window; they end with it
        tray = getattr(self, "tray", None)
        if tray is not None:
            tray.stop()
            self.tray = None
        bar_listener = getattr(self, "_quick_hotkey", None)
        if bar_listener is not None:
            bar_listener.stop()
        if getattr(self, "quickbar", None) is not None:
            self.quickbar.destroy()
        if self._hotkey is not None:
            self._hotkey.stop()
        if self._schedule_job is not None:
            self.root.after_cancel(self._schedule_job)
            self._schedule_job = None
        if self.xray_window is not None:
            self.xray_window.close()
            self.xray_window = None
        self._schedule_lock.release()
        self.overlay.destroy()
        if self.spotlight is not None:
            close = getattr(self.spotlight.view, "close", None)
            if close is not None:
                close()

    def _make_spotlight(self, root: tk.Misc) -> Spotlight | None:
        """The on-screen Spotlight; its switch can turn it off at any time."""

        try:
            from navya.ui.spotlight_view import TkSpotlightView, virtual_screen

            view = TkSpotlightView(root, post=lambda job: self._events.put(("call", job)))
        except (tk.TclError, OSError, AttributeError):
            return None
        light = Spotlight(view, screen=virtual_screen)
        light.enabled = self.spotlight_on.get()
        self.spotlight_on.trace_add("write", lambda *_a: setattr(
            light, "enabled", self.spotlight_on.get()))
        return light

    def show_receipt(self, path: Path) -> None:
        """Show the Task Receipt card, with Save and Open folder."""

        from PIL import Image, ImageTk

        if self.receipt_window is not None and self.receipt_window.winfo_exists():
            self.receipt_window.destroy()
        window = tk.Toplevel(self.root, bg=BG)
        window.title("Task receipt")
        window.transient(self.root)
        self.receipt_window = window
        with Image.open(path) as image:
            limit = int(window.winfo_screenheight() * 0.72)
            scale = min(1.0, limit / image.height, 720 * self._scale / image.width)
            shown = image.resize((int(image.width * scale), int(image.height * scale)),
                                 Image.Resampling.LANCZOS)
        self._receipt_image = ImageTk.PhotoImage(shown)
        tk.Label(window, image=self._receipt_image, bg=BG).pack(padx=16, pady=(16, 8))
        row = ttk.Frame(window, padding=(16, 0, 16, 16))
        row.pack(fill="x")
        ttk.Button(row, text="Close", command=window.destroy).pack(side="right")
        ttk.Button(row, text="Open folder", command=lambda: os.startfile(path.parent)).pack(
            side="right", padx=8)
        ttk.Button(row, text="Save a copy…", style="Accent.TButton",
                   command=lambda: self._save_receipt_copy(path)).pack(side="right")
        ttk.Label(row, text="Share it: it shows what Navya did and what left your PC.",
                  style="Muted.TLabel").pack(side="left")
        try:
            _dark_title_bar(window)
        except (OSError, AttributeError, tk.TclError):
            pass

    def _save_receipt_copy(self, path: Path) -> None:
        from tkinter import filedialog

        target = filedialog.asksaveasfilename(parent=self.receipt_window, defaultextension=".png",
                                              initialfile=path.name,
                                              filetypes=[("PNG image", "*.png")])
        if target:
            Path(target).write_bytes(path.read_bytes())

    def open_xray(self) -> None:
        """Open the live Privacy X-Ray viewer showing what Navya sees."""

        from navya.xray import NavyaXRayWindow

        if self.xray_window is not None and self.xray_window.window.winfo_exists():
            self.xray_window.window.deiconify()
            self.xray_window.window.lift()
            self.xray_window.refresh_once()
            return
        self.xray_window = NavyaXRayWindow(
            self.root,
            self._data_dir,
            on_log=lambda text, kind: self._events.put(("log", (text, kind))),
        )

    # ----- teach by showing ---------------------------------------------
    def teach(self) -> None:
        """Watch the user do a task once, then review it as a draft skill."""

        if self._busy or self._teach is not None:
            return
        if self._teach_run_factory is None:
            from navya.teach_recorder import LiveTeachRun

            self._teach_run_factory = LiveTeachRun
        try:
            self._teach = self._teach_run_factory()
        except Exception as exc:  # noqa: BLE001 - shown, never fatal
            self._write(f"Could not start watching: {exc}", "error")
            return
        if getattr(self._teach, "error", ""):
            self._write(self._teach.error, "error")
            self._teach = None
            return
        bar = tk.Toplevel(self.root, bg=BG)
        bar.title("Navya - Recording")
        bar.attributes("-topmost", True)
        if sys.platform == "win32":
            bar.attributes("-toolwindow", True)
        frame = tk.Frame(bar, bg=BG, padx=14, pady=10)
        frame.pack(fill="both")
        tk.Label(frame, text="\u25cf", fg="#ff5c5c", bg=BG, font=(FONT, 12)).pack(side="left")
        tk.Label(frame, text="Navya is watching. Do the task, then press Esc twice.", fg=TEXT,
                 bg=BG, font=(FONT, 10)).pack(side="left", padx=(6, 12))
        ttk.Button(frame, text="Stop", command=self._teach.stop).pack(side="left")
        bar.protocol("WM_DELETE_WINDOW", self._teach.stop)
        bar.update_idletasks()
        bar.geometry(f"+{(bar.winfo_screenwidth() - bar.winfo_reqwidth()) // 2}+12")
        self.teach_bar = bar
        if self.root.winfo_viewable():
            self.root.iconify()
        self.status.set("Watching: do the task, then press Esc twice.")
        self.root.after(150, self._teach_poll)

    def _teach_poll(self) -> None:
        if self._teach is None or not self.root.winfo_exists():
            return
        if not self._teach.recorder.stopped:
            self.root.after(150, self._teach_poll)
            return
        if self.teach_bar is not None:
            self.teach_bar.destroy()
            self.teach_bar = None
        if self.root.state() == "iconic":
            self.root.deiconify()
        self._teach_review()

    def _teach_review(self) -> None:
        from navya.privacy import is_private
        from navya.teach import build_steps, default_open_first
        from navya.tools.desktop import WindowInfo

        run, self._teach = self._teach, None
        steps, skipped = build_steps(
            run.recorder.events,
            private=lambda t: is_private(WindowInfo(0, t.window_title, t.process)))
        skipped = [s for s in skipped if "Navya itself" not in s]
        if not steps:
            self._write("Nothing Navya may repeat was recorded; no skill was made.", "warning")
            self.status.set("Ready.")
            return
        window = tk.Toplevel(self.root, bg=BG)
        window.title("Navya - Review what you showed")
        window.attributes("-topmost", True)
        body = ttk.Frame(window, padding=22)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="NAVYA SAW", style="Section.TLabel").pack(anchor="w")
        self.teach_keep: list[tk.BooleanVar] = []
        for number, step in enumerate(steps, start=1):
            ttk.Label(body, text=f"{number}. {step.describe()}",
                      wraplength=int(460 * self._scale)).pack(anchor="w", pady=(4, 0))
            if step.kind == "type":
                keep = tk.BooleanVar(window, value=False)
                self.teach_keep.append(keep)
                ttk.Checkbutton(body, text="Keep this text (otherwise you give it each time)",
                                variable=keep).pack(anchor="w", padx=(18, 0))
        for note in skipped:
            ttk.Label(body, text=f"Left out: {note}", style="Muted.TLabel",
                      wraplength=int(460 * self._scale)).pack(anchor="w", pady=(4, 0))
        form = ttk.Frame(body, padding=(0, 14, 0, 0))
        form.pack(fill="x")
        self.teach_name = tk.StringVar(window, value="")
        self.teach_description = tk.StringVar(window, value="")
        self.teach_open_first = tk.BooleanVar(
            window, value=default_open_first(steps, getattr(run, "open_before", set())))
        for row, (label, var) in enumerate((("Name (e.g. log-hours)", self.teach_name),
                                            ("What it does", self.teach_description))):
            ttk.Label(form, text=label, style="Muted.TLabel").grid(row=row, column=0, sticky="w",
                                                                   padx=(0, 12), pady=3)
            ttk.Entry(form, textvariable=var, width=36).grid(row=row, column=1, sticky="ew", pady=3)
        ttk.Checkbutton(form, text=f"Start by opening the app ({steps[0].process})",
                        variable=self.teach_open_first).grid(row=2, column=0, columnspan=2,
                                                             sticky="w", pady=(6, 0))
        self.teach_problem = tk.StringVar(window, value="")
        tk.Label(body, textvariable=self.teach_problem, bg=BG, fg=BAD, font=(FONT, 10),
                 wraplength=int(460 * self._scale), justify="left").pack(anchor="w", pady=(8, 0))
        buttons = ttk.Frame(body, padding=(0, 12, 0, 0))
        buttons.pack(fill="x")
        self.teach_save_button = ttk.Button(buttons, text="Save draft skill", style="Accent.TButton",
                                            command=lambda: self._teach_save(steps))
        self.teach_save_button.pack(side="right")
        ttk.Button(buttons, text="Discard", command=self._teach_close).pack(side="right", padx=8)
        window.protocol("WM_DELETE_WINDOW", self._teach_close)
        try:
            _dark_title_bar(window)
        except (OSError, AttributeError, tk.TclError):
            pass
        self.teach_review = window
        self.status.set("Review what Navya saw, name it, then save.")

    def _teach_save(self, steps: list[Any]) -> None:
        from navya import cli
        from navya.skill_learn import start_menu_app
        from navya.teach import TeachError, launches_for, save_taught_skill

        name = self.teach_name.get().strip()
        typed = [n for n, s in enumerate(steps) if s.kind == "type"]
        literal = {n for n, keep in zip(typed, self.teach_keep, strict=True) if keep.get()}
        description = self.teach_description.get().strip() or name.replace("-", " ")
        try:
            if not name:
                raise TeachError("Give the skill a name in lowercase letters, digits and dashes.")
            apps = launches_for(steps, self._find_app or start_menu_app)
            folder = save_taught_skill(cli.skills_root(self.base_dir), name, description, steps,
                                       apps, literal, self.teach_open_first.get())
        except TeachError as exc:
            self.teach_problem.set(str(exc))
            return
        self._teach_close()
        self._write(f"Draft skill '{name}' saved to {folder}. It is off until you enable it: "
                    f"navya skills enable {name}", "info")

    def _teach_close(self) -> None:
        if self.teach_review is not None:
            self.teach_review.destroy()
            self.teach_review = None
        self.status.set("Ready.")

    # ----- reminders and routines ---------------------------------------
    @staticmethod
    def _default_routine_runner(base_dir: Path | None) -> Callable[[str], str]:
        def run(goal: str) -> str:
            from navya import cli

            return cli.run_routine(goal, "auto", base_dir)

        return run

    def check_schedule(self) -> None:
        """Fire what is due, on a worker thread so a routine never freezes the window."""

        if not self._schedule_lock.acquire():
            self.status.set("Another Navya is handling reminders.")
            return
        threading.Thread(target=self.scheduler.tick, daemon=True).start()

    def _schedule_loop(self) -> None:
        if not self.root.winfo_exists():
            return
        self.check_schedule()
        self._schedule_job = self.root.after(self._schedule_every_ms, self._schedule_loop)

    def _show_notice(self, title: str, message: str, item: dict[str, Any]) -> None:
        snooze = None
        if title == "Reminder":
            def snooze() -> None:
                self.scheduler.snooze(item, 10)
                self._refresh_schedule()

        def closed(n: Notice) -> None:
            if n in self.notices:
                self.notices.remove(n)

        notice = Notice(self.root, title, message, on_snooze=snooze, on_close=closed)
        self.notices.append(notice)
        self._write(f"{title}: {message}", "info")
        if self.speak_replies.get():
            self.speaker(f"{title}. {message}")
        self._refresh_schedule()
        if item.get("kind") == "routine":
            self._refresh_history()

    def show_main(self) -> None:
        """Bring the window forward without starting to listen."""

        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.goal.focus_set()

    def toggle_quickbar(self) -> None:
        self.quickbar.toggle()

    def quick_submit(self, text: str) -> None:
        """Enter in the quick bar: a new request, or a note for the running task."""

        if self._busy:
            outcome = self.session.steer(text)
            if outcome == "noted":
                self.chat.user(text)
                self.chat.activity("Got it. I'll use that at my next step.", "info")
                self.quickbar.activity("Got it. I'll use that at my next step.")
            elif outcome == "fixed plan":
                self.quickbar.answer("Simple mode follows a fixed plan, so I can't change "
                                     "course mid-way. Stop it first, then ask again.")
            else:
                self.quickbar.answer("I'm busy listening; ask again in a moment.")
            return
        self._fill(text)
        self.start()
        self.quickbar.activity("Working on it…")

    def quick_listen(self) -> None:
        def work() -> None:
            try:
                self._events.put(("quick_heard", self.listen()))
            except RuntimeError as exc:
                self._events.put(("quick_unheard", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def summon(self) -> None:
        """Bring the window forward and start listening, like a wake shortcut."""

        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(400, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()
        self.goal.focus_set()
        if not self._busy:
            self.speak()

    # ----- layout -------------------------------------------------------
    def _build(self) -> None:
        root = self.root
        apply_theme(root)
        self._style_labels()
        root.title("Navya")
        root.geometry(f"{int(1080 * self._scale)}x{int(700 * self._scale)}")
        root.minsize(int(640 * self._scale), int(480 * self._scale))
        root.configure(bg=BG)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(1, weight=1)

        header = ttk.Frame(root, padding=(20, 14, 20, 6))
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        ttk.Label(header, text="Navya", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="local desktop agent", style="Muted.TLabel").pack(
            side="left", padx=10, pady=(8, 0))
        self.new_chat_button = ttk.Button(header, text="＋  New chat",
                                          command=self.new_conversation)
        self.new_chat_button.pack(side="left", padx=(18, 0))
        self.teach_button = ttk.Button(header, text="Teach by showing", command=self.teach)
        self.teach_button.pack(side="left", padx=(6, 0))
        self.badge = tk.Label(header, font=(FONT, 9, "bold"), padx=12, pady=4)
        self.badge.pack(side="right")
        self.settings_button = ttk.Button(header, text="⚙", width=3, command=self.open_settings)
        self.settings_button.pack(side="right", padx=(0, 10))
        self.theme_button = ttk.Button(header, text="☀  Light", command=self.toggle_theme)
        self.theme_button.pack(side="right", padx=(0, 10))
        self.xray_button = ttk.Button(header, text="Privacy X-Ray", command=self.open_xray)
        self.xray_button.pack(side="right", padx=(0, 10))
        self.ai_label = ttk.Label(header, text="Local AI: checking...", style="Muted.TLabel")
        self.ai_label.pack(side="right", padx=16)
        self._show_badge()

        self.sidebar = ttk.Frame(root, padding=(20, 8, 0, 12))
        self._build_sidebar(self.sidebar)
        main = ttk.Frame(root, padding=(20, 8, 20, 12))
        main.grid(row=1, column=1, sticky="nsew")
        self._build_main(main)
        self._build_overlay()
        self._layout(force=True)
        root.bind("<Configure>", self._on_resize, add="+")
        try:
            _dark_title_bar(root)
        except (OSError, AttributeError, tk.TclError):
            pass

    def _build_overlay(self) -> None:
        """A small always-on-top bar at the top of the screen while Navya works."""

        self.overlay = tk.Toplevel(self.root, bg=CARD)
        self.overlay.withdraw()
        self.overlay.overrideredirect(True)
        self.overlay.attributes("-topmost", True)
        try:
            self.overlay.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        self.overlay_text = tk.StringVar(self.root, value="Navya is starting...")
        bar = ttk.Frame(self.overlay, padding=(14, 8))
        bar.pack(fill="both", expand=True)
        ttk.Label(bar, text="Navya", style="Section.TLabel").pack(side="left")
        ttk.Label(bar, textvariable=self.overlay_text, width=48).pack(side="left", padx=10)
        self.overlay_stop = ttk.Button(bar, text="Stop", command=self.session.stop)
        self.overlay_stop.pack(side="right")
        ttk.Button(bar, text="Resume", command=self.session.resume).pack(side="right", padx=4)
        ttk.Button(bar, text="Pause", command=self.session.pause).pack(side="right")
        ttk.Label(bar, text="Move mouse: pause · Esc Esc: stop", style="Muted.TLabel").pack(
            side="right", padx=10)

    def _show_overlay(self, show: bool) -> None:
        if not show:
            self.overlay.withdraw()
            return
        self.overlay.update_idletasks()
        width = self.overlay.winfo_reqwidth()
        x = (self.overlay.winfo_screenwidth() - width) // 2
        self.overlay.geometry(f"+{max(x, 0)}+8")
        self.overlay.deiconify()
        self.overlay.lift()

    def _build_sidebar(self, frame: ttk.Frame) -> None:
        ttk.Label(frame, text="RECENT TASKS", style="Section.TLabel").pack(anchor="w")
        self.history = ttk.Treeview(frame, columns=("state", "goal"), show="", height=5,
                                    selectmode="browse")
        self.history.column("state", width=int(28 * self._scale), stretch=False, anchor="center")
        self.history.column("goal", width=int(230 * self._scale))
        self.history.pack(fill="both", expand=True, pady=(6, 16))
        self.history.bind("<<TreeviewSelect>>", self._reuse_history)
        self.history.bind("<Button-3>", self._history_menu_at)
        self.history_menu = tk.Menu(self.history, tearoff=False)
        self._menu_row = ""
        for label, action in (("Run again", "again"), ("Edit, then run", "edit"),
                              ("Make it a routine…", "routine")):
            self.history_menu.add_command(label=label, command=self._history_command(action))
        self.side_tabs = ttk.Notebook(frame)
        self.side_tabs.pack(fill="x", pady=(0, 16))
        remembered = ttk.Frame(self.side_tabs, padding=(0, 6, 0, 0))
        scheduled = ttk.Frame(self.side_tabs, padding=(0, 6, 0, 0))
        self.side_tabs.add(remembered, text="Remembered")
        self.side_tabs.add(scheduled, text="Scheduled")
        self.memory_list = ttk.Treeview(remembered, columns=("fact",), show="", height=3,
                                        selectmode="browse")
        self.memory_list.column("fact", width=int(258 * self._scale))
        self.memory_list.pack(fill="x", pady=(0, 4))
        self.forget_button = ttk.Button(remembered, text="Forget selected",
                                        command=self._forget_selected)
        self.forget_button.pack(anchor="e")
        self.schedule_list = ttk.Treeview(scheduled, columns=("item",), show="", height=3,
                                          selectmode="browse")
        self.schedule_list.column("item", width=int(258 * self._scale))
        self.schedule_list.pack(fill="x", pady=(0, 4))
        self.cancel_schedule_button = ttk.Button(scheduled, text="Cancel selected",
                                                 command=self._cancel_selected)
        self.cancel_schedule_button.pack(anchor="e")

    def _build_main(self, main: ttk.Frame) -> None:
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=1)

        self.chat = ChatView(main, self._scale)
        self.chat.grid(row=0, column=0, sticky="nsew")
        self.log = self.chat  # older callers read the conversation with get()

        # Shown only while Navya works.
        self.busy_bar = ttk.Frame(main)
        self.progress = ttk.Progressbar(self.busy_bar, mode="indeterminate")
        self.progress.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.stop_button = ttk.Button(self.busy_bar, text="■  Stop", command=self.session.stop,
                                      state="disabled")
        self.stop_button.pack(side="right")
        self.resume_button = ttk.Button(self.busy_bar, text="Resume", command=self.session.resume,
                                        state="disabled")
        self.resume_button.pack(side="right", padx=6)
        self.pause_button = ttk.Button(self.busy_bar, text="Pause", command=self.session.pause,
                                       state="disabled")
        self.pause_button.pack(side="right")

        self.composer = tk.Frame(main, bg=CARD, highlightthickness=1, highlightbackground=CARD,
                                 highlightcolor=ACCENT)
        self.composer.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.run_button = ttk.Button(self.composer, text="Send  ➤", style="Accent.TButton",
                                     command=self.start)
        self.run_button.pack(side="right", padx=(6, 10), pady=10)
        self.speak_button = ttk.Button(self.composer, text="🎤", width=3, command=self.speak)
        self.speak_button.pack(side="right", pady=10)
        self.goal = tk.Text(self.composer, width=1, height=2, bg=CARD, fg=TEXT,
                            insertbackground=TEXT, relief="flat", wrap="word",
                            font=chat_font(self.composer, "composer"),
                            padx=14, pady=10, highlightthickness=0)
        self.goal.pack(side="left", fill="both", expand=True)
        self.placeholder = tk.Label(self.composer, text=_IDLE_HINT, bg=CARD, fg=MUTED,
                                    font=chat_font(self.composer, "hint"), cursor="xterm")
        self.placeholder.bind("<Button-1>", lambda _e: self.goal.focus_set())
        self.goal.bind("<Return>", self._on_enter)
        self.goal.bind("<Control-Return>", self._on_enter)
        self.goal.bind("<Shift-Return>", lambda _e: None)  # a new line, as usual
        self.goal.bind("<KeyRelease>", lambda _e: self._composer_changed(), add="+")
        self.goal.bind("<<Modified>>", lambda _e: self._composer_changed(), add="+")
        from navya.ui.slash import SlashMenu

        self.slash = SlashMenu(self.root, self.composer, self._scale)
        self.slash.on_pick = self.run_slash
        self.goal.bind("<Up>", lambda _e: self._slash_key(-1))
        self.goal.bind("<Down>", lambda _e: self._slash_key(1))
        self.goal.bind("<Tab>", lambda _e: self._slash_key(0))
        self.goal.bind("<Escape>", lambda _e: self._slash_key(None), add="+")

        options = ttk.Frame(main)
        options.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        for label, value in zip(MODE_LABELS, MODES, strict=True):
            ttk.Radiobutton(options, text=label, value=value, variable=self.mode,
                            style="Toggle.TButton").pack(side="left", padx=(0, 4))
        self.live_check = ttk.Checkbutton(options, text="Allow real actions",
                                          variable=self.live, command=self.toggle_live,
                                          style="Switch.TCheckbutton")
        self.live_check.pack(side="right")
        self.voice_check = ttk.Checkbutton(options, text="Speak replies", variable=self.speak_replies,
                                           style="Switch.TCheckbutton")
        self.voice_check.pack(side="right", padx=12)
        self.conversation_check = ttk.Checkbutton(
            options, text="Conversation", variable=self.conversation, style="Switch.TCheckbutton")
        self.conversation_check.pack(side="right")
        self.spotlight_check = ttk.Checkbutton(
            options, text="Spotlight", variable=self.spotlight_on, style="Switch.TCheckbutton")
        self.spotlight_check.pack(side="right", padx=12)
        ttk.Label(main, textvariable=self.status, style="Muted.TLabel").grid(
            row=4, column=0, sticky="w", pady=(6, 0))
        self._turn: list[tuple[str, str]] = []
        self._turn_answer, self._turn_live, self._turn_receipt = False, False, False
        self._welcome()
        self._composer_changed()
        self.goal.focus_set()

    # ----- theme --------------------------------------------------------
    # ----- first-run welcome ------------------------------------------------
    def open_welcome(self) -> None:
        from navya.ui.welcome import Welcome, default_brain_check

        if self.welcome is not None:
            self.welcome.window.lift()
            return
        if self.root.state() == "iconic":
            self.root.deiconify()
        self.welcome = Welcome(self.root, current_mode=self.mode.get(), current_theme=self.theme,
                               check=self._brain_check or default_brain_check,
                               preview_theme=self.set_ui_theme, finish=self._welcomed)

    def _welcomed(self, mode: str, theme: str) -> None:
        self.welcome = None
        self.mode.set(mode)
        self.set_ui_theme(theme)
        self.prefs.update(welcomed=True, mode=mode, theme=theme)
        self.status.set("Ready. Say hi, or try one of the suggestions.")

    def _remember_mode(self) -> None:
        if self.prefs.mode != self.mode.get():
            self.prefs.update(mode=self.mode.get())

    def _saved_theme(self) -> str:
        if self._prefs_path.exists():
            return self.prefs.theme
        env = os.environ.get("NAVYA_THEME", "dark")
        return env if env in THEMES else "dark"

    def toggle_theme(self) -> None:
        self.set_ui_theme("light" if self.theme == "dark" else "dark")
        self.prefs.update(theme=self.theme)

    # ----- settings -----------------------------------------------------
    def _apply_prefs(self) -> None:
        """Hand your saved choices to the parts that use them."""

        self.session.instructions = self.prefs.instructions
        self.session.auto_resume = 3.0 if self.prefs.auto_resume else None
        set_pointer_speed(POINTER_SPEEDS[self.prefs.pointer_speed])
        from navya.privacy import set_user_private

        set_user_private(self.prefs.private_apps)
        set_text_size(self.root, self.prefs.text_size)
        if hasattr(self, "chat"):
            self.chat.scroll_region()  # bubbles grew or shrank

    def open_settings(self) -> None:
        if self.settings_panel is not None:
            self.settings_panel.window.lift()
            return
        shortcuts = ("Ctrl+Alt+N calls Navya and listens · "
                     f"{os.environ.get('NAVYA_QUICKBAR_HOTKEY', 'ctrl+alt+b').title()} opens the "
                     "quick bar · Esc twice stops a task · moving the mouse takes over")

        def forget() -> int:
            facts = self._memory.all()
            for fact in facts:
                self._memory.forget(fact)
            self._refresh_memory()
            return len(facts)

        def closed() -> None:
            self.settings_panel = None

        self.settings_panel = SettingsPanel(self.root, self.prefs, self._apply_prefs, forget,
                                            self.confirm, closed, shortcuts,
                                            welcome=self.open_welcome)

    def set_ui_theme(self, name: str) -> None:
        if name == self.theme:
            return
        old, new = THEMES[self.theme], THEMES[name]
        set_theme(name)
        apply_theme(self.root, name)
        recolour(self.root, {old[k].lower(): new[k] for k in old})
        self._style_labels()
        self.root.configure(bg=new["BG"])
        self.theme = name
        self.theme_button.configure(text="☀  Light" if name == "dark" else "☾  Dark")
        self._show_badge()
        try:
            _dark_title_bar(self.root, dark=name == "dark")
        except (OSError, AttributeError, tk.TclError):
            pass

    def _style_labels(self) -> None:
        style = ttk.Style(self.root)
        style.configure("Muted.TLabel", foreground=C["MUTED"])
        style.configure("Section.TLabel", foreground=C["MUTED"], font=(FONT, 9, "bold"))
        style.configure("Title.TLabel", font=(FONT, 20, "bold"))
        style.configure("Treeview", rowheight=int(30 * self._scale))

    def _welcome(self) -> None:
        self.chat.navya(
            f"{greeting()} I'm Navya. Tell me what to do on your PC and I'll show you each "
            "step as I go. Anything that changes something waits for your OK.",
            note="Dry run is on: I only preview changes until you turn on “Allow real actions”.",
        )
        from navya.suggest import suggestions

        try:
            mine = suggestions(self._history_store, routines=self._routines())
        except Exception:  # noqa: BLE001 - suggestions are a nicety; never block the window
            mine = []
        self.suggestion_buttons = self.chat.chips(
            [(f"★  {s.goal if len(s.goal) <= 48 else s.goal[:47] + '…'}", self._filler(s.goal))
             for s in mine]) if mine else []
        self.example_buttons = self.chat.chips(
            [(label, self._filler(goal)) for label, goal in EXAMPLES])

    def new_conversation(self) -> None:
        if self._busy:
            return
        self.session.new_conversation()
        self.chat.clear()
        self._welcome()
        self.goal.focus_set()

    def _composer_changed(self) -> None:
        self.goal.edit_modified(False)
        empty = not self.goal.get("1.0", "end-1c")
        if empty:
            self.placeholder.place(in_=self.goal, x=14, y=10)
        else:
            self.placeholder.place_forget()
        try:
            counted = self.goal.count("1.0", "end", "displaylines")
            lines = int(counted[0]) if counted else 2
        except (tk.TclError, TypeError, IndexError):
            lines = 2
        self.goal.configure(height=max(2, min(6, lines)))
        slash = getattr(self, "slash", None)
        if slash is not None:
            slash.update(self.goal.get("1.0", "end-1c"))

    def _layout(self, force: bool = False) -> None:
        wide = self.root.winfo_width() >= 900 * self._scale or (
            force and self.root.winfo_width() <= 1
        )
        if wide and not self.sidebar.winfo_manager():
            self.sidebar.grid(row=1, column=0, sticky="ns")
        elif not wide and self.sidebar.winfo_manager():
            self.sidebar.grid_remove()

    def _on_resize(self, event: tk.Event[Any]) -> None:
        if event.widget is self.root:
            self._layout()

    def _show_badge(self) -> None:
        live = self.live.get()
        self.badge.configure(text="LIVE ACTIONS" if live else "DRY RUN",
                             bg="#c42b1c" if live else C["BADGE_BG"],
                             fg="white" if live else C["OK"])

    def _write(self, text: str, kind: str) -> None:
        if kind == "step" and text.startswith("-> "):
            text = text[3:]
        if kind in {"step", "warning", "heading"} and hasattr(self, "overlay_text"):
            self.overlay_text.set(text.strip()[:80])
        if text.startswith("New conversation:"):
            return  # the fresh chat already says so
        if kind == "heading":
            self.chat.begin_turn(text.split(" - ", 1)[0])
            return
        if self.quickbar.visible and kind not in {"heading", "answer"}:
            line = friendly(text.strip(), kind)
            if line:
                self.quickbar.activity(line.split("  · ")[0])
        if kind == "answer":
            answer = text.removeprefix("Model's answer (unverified): ")
            if self.quickbar.visible:
                self.quickbar.answer(answer)
            self.chat.navya(answer, note="From the AI model: check it against the steps above.")
            self._turn_answer = True
            return
        if self._busy or self.chat.group is not None:
            self.chat.activity(text.strip(), kind)
            self._turn.append((kind, text.strip()))
        elif kind in {"warning", "error"}:
            self.chat.navya(f"⚠  {text}")
        else:
            self.chat.navya(text)

    def _summary(self, state: str) -> str:
        def last(*kinds: str) -> str:
            text = next((t for k, t in reversed(self._turn) if k in kinds), "")
            return _TOOL_PREFIX.sub("", text)

        problem = last("error", "warning")
        if state == "completed":
            if any(k == "skipped" for k, _ in self._turn) and not self._turn_live:
                return ("I only previewed this, so nothing changed: dry run is on. Turn on "
                        "“Allow real actions” and send it again to do it for real.")
            done = last("result")
            return f"Done. {done[:1].upper()}{done[1:]}" if done else "Done."
        if state == "cancelled":
            return "Stopped. Nothing more was done."
        if state == "needs_user_input":
            return f"I've stopped here. {problem}" if problem else (
                "I've stopped here: I need your OK or a few more details to go on.")
        return f"I couldn't finish that. {problem}" if problem else "I couldn't finish that."

    def _finish_turn(self, state: str) -> None:
        self.chat.end_turn(state)
        buttons: list[tuple[str, Callable[[], None]]] = []
        if self._turn_receipt and self.receipt_path is not None:
            path = self.receipt_path
            buttons.append(("View receipt", lambda: self.show_receipt(path)))
        entry = self.session.last_undo
        if entry is not None and self.session.undo_journal is not None:
            journal = self.session.undo_journal
            buttons.append(("↶ Undo", lambda: self.undo_task(journal, entry.id)))
        if state == "completed" and (goal := getattr(self, "_turn_goal", "")):
            from navya.suggest import routine_hint

            hint = routine_hint(self._history_store, goal, routines=self._routines())
            if hint:
                buttons.append(("⟳ Make it a routine",
                                lambda: self._make_routine(goal, hint)))
        self.turn_buttons = {label.removeprefix("↶ ").removeprefix("⟳ "): action
                             for label, action in buttons}
        if not self._turn_answer:
            summary = self._summary(state)
            self.chat.navya(summary, buttons=buttons)
            if self.quickbar.visible:
                self.quickbar.answer(summary)
        if self.in_background() and not self.quickbar.visible:
            said = self.session.last_answer or self._summary(state)
            self.notify("Task finished" if state == "completed" else "Task stopped",
                        said.split("\n")[0][:200])
        elif buttons:
            self.chat.navya("Here's the receipt: what I did and what left your PC.",
                            buttons=buttons)

    # ----- notifications ---------------------------------------------------
    def in_background(self) -> bool:
        """True when none of Navya's windows has the keyboard focus."""

        try:
            return self.root.focus_displayof() is None
        except (KeyError, tk.TclError):  # a focused widget was destroyed meanwhile
            return True

    def notify(self, title: str, text: str) -> None:
        """A Windows notification (from the tray icon), unless you turned them off."""

        if not self.prefs.notifications:
            return
        heading = f"Navya: {title[:1].lower()}{title[1:]}"
        if self._notifier is not None:
            self._notifier(heading, text)
        elif (tray := getattr(self, "tray", None)) is not None:
            tray.notify(heading, text)

    def _watched(self, title: str, text: str) -> None:
        mark = "👀" if title == "Happened" else "⏹"
        self.chat.navya(f"{mark}  {title}: {text}")
        self.notify(title, text)
        if self.speak_replies.get():
            self.speaker(f"{title}. {text}")

    def undo_task(self, journal: Any, entry_id: str) -> None:
        """Put back what one task changed, after showing you exactly what that means."""

        entry = journal.get(entry_id)
        if entry is None or entry.undone:
            self.chat.navya("That task was already undone.")
            return
        changes = "\n".join(f"• {line}" for line in entry.describe())
        if not self.confirm("Undo this task?",
                            f"Navya will reverse these changes:\n{changes}\n\nCreated files "
                            "are kept in Navya's undo folder. Files you edited since are left "
                            "alone."):
            return
        report = journal.undo(entry_id)
        self.chat.navya("Undone.\n" + "\n".join(f"• {line}" for line in report))
        self._refresh_history()

    def _filler(self, goal: str) -> Callable[[], None]:
        return lambda: self._fill(goal)

    def _fill(self, goal: str) -> None:
        self.goal.delete("1.0", "end")
        self.goal.insert("1.0", goal)
        self.goal.focus_set()

    def _refresh_history(self) -> None:
        self._refresh_memory()  # a task may have remembered or forgotten something
        self._refresh_schedule()  # ... or scheduled or cancelled something
        self.history.delete(*self.history.get_children())
        for row in self._history_store.recent(30):
            icon = STATE_ICON.get(row.state, "•")
            self.history.insert("", "end", values=(icon, row.goal))
        if not self.history.get_children():
            self.history.insert("", "end", iid="hint",
                                values=("", "Your tasks will show up here"))

    def _refresh_memory(self) -> None:
        self.memory_list.delete(*self.memory_list.get_children())
        for fact in reversed(self._memory.all()):
            self.memory_list.insert("", "end", values=(fact,))

    def _refresh_schedule(self) -> None:
        self.schedule_list.delete(*self.schedule_list.get_children())
        for item in self._schedule.items():
            self.schedule_list.insert("", "end", iid=item["id"], values=(brief(item),))

    def _cancel_selected(self) -> None:
        selected = self.schedule_list.selection()
        if not selected:
            return
        item = next((i for i in self._schedule.items() if i["id"] == selected[0]), None)
        if item is None:
            self._refresh_schedule()
            return
        if self.confirm("Cancel", f"Navya will cancel the {describe(item)}"):
            self._schedule.cancel(selected[0])
            self._refresh_schedule()

    def _forget_selected(self) -> None:
        selected = self.memory_list.selection()
        if not selected:
            return
        fact = str(self.memory_list.item(selected[0], "values")[0])
        if self.confirm("Forget", f"Navya will forget: {fact}"):
            self._memory.forget(fact)
            self._refresh_memory()

    def _history_command(self, action: str) -> Callable[[], None]:
        return lambda: self.history_action(action, self._menu_row)

    def _history_menu_at(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        row = self.history.identify_row(event.y)
        if not row or row == "hint":
            return
        self.history.selection_set(row)
        self._menu_row = row
        self.history_menu.tk_popup(event.x_root, event.y_root)

    def history_action(self, action: str, row: str) -> None:
        """Right-click a past task: run it again, edit it first, or make it a routine."""

        if not row or row == "hint" or not self.history.exists(row):
            return
        goal = str(self.history.item(row, "values")[1])
        if action == "edit":
            self._fill(goal)
        elif action == "again":
            if self._busy:
                self.status.set("Wait for the current task to finish first.")
                return
            self.goal.delete("1.0", "end")
            self.goal.insert("1.0", goal)
            self.start()
        elif action == "routine":
            self._make_routine(goal)

    def _routines(self) -> list[str]:
        return [str(i["text"]) for i in self._schedule.items() if i.get("kind") == "routine"]

    def _make_routine(self, goal: str, suggested: str = "every day at 9 am") -> None:
        from datetime import datetime

        from navya.schedule import ScheduleError

        when = self.ask_text("Make it a routine",
                             f"When should Navya do this?\n\n“{goal}”\n\n"
                             "For example: every day at 9 am, every weekday at 6 pm, every "
                             "Monday at 10.", suggested)
        if not when or not when.strip():
            return
        phrase = when.strip()
        if not phrase.casefold().startswith(("every", "each", "daily")):
            phrase = f"every day at {phrase.removeprefix('at ').strip()}"
        try:
            item = self._schedule.add("routine", goal, phrase, datetime.now())
        except ScheduleError as exc:
            self.chat.navya(f"I couldn't make that a routine: {exc}")
            return
        self._refresh_schedule()
        self.chat.navya(f"Done. New routine: {describe(item)}. It shows under Scheduled; "
                        "routines run in the background and never send messages.")

    def _ask_text_dialog(self, title: str, prompt: str, default: str) -> str | None:
        from tkinter import simpledialog

        return simpledialog.askstring(title, prompt, initialvalue=default, parent=self.root)

    def _reuse_history(self, _event: object) -> None:
        selected = self.history.selection()
        if selected and selected[0] != "hint":
            self._fill(str(self.history.item(selected[0], "values")[1]))

    def _on_enter(self, _event: object) -> str:
        from navya.ui.slash import COMMANDS

        typed = self.goal.get("1.0", "end-1c").strip().casefold()
        chosen = self.slash.selected() if self.slash.visible else ""
        if not chosen and typed in {c.name for c in COMMANDS}:
            chosen = typed
        if chosen:
            self.run_slash(chosen)
        else:
            self.start()
        return "break"

    def _slash_key(self, step: int | None) -> str | None:
        """Arrow keys move in the slash menu, Tab runs, Esc closes; else keys work as usual."""

        if not self.slash.visible:
            return None
        if step is None:
            self.slash.hide()
        elif step == 0:
            self.run_slash(self.slash.selected())
        else:
            self.slash.move(step)
        return "break"

    def run_slash(self, name: str) -> None:
        self.slash.hide()
        self.goal.delete("1.0", "end")
        self._composer_changed()
        requests = {"/recap": "What did you do for me this week?",
                    "/clipboard": "What's on my clipboard?", "/stop-watching": "Stop watching"}
        if name in requests:
            if self._busy:
                self.status.set("Wait for the current task to finish first.")
                return
            self.goal.insert("1.0", requests[name])
            self.start()
            return
        actions: dict[str, Callable[[], None]] = {
            "/undo": self.undo_last, "/new": self.new_conversation,
            "/theme": self.toggle_theme, "/settings": self.open_settings,
            "/welcome": self.open_welcome, "/quickbar": self.toggle_quickbar,
        }
        action = actions.get(name)
        if action is not None:
            action()

    def undo_last(self) -> None:
        from navya.undo import UndoJournal

        if self._workspace_root is None:
            return
        journal = UndoJournal(self._workspace_root, self._data_dir / "undo")
        entry = journal.last()
        if entry is None:
            self.chat.navya("Nothing to undo: the last task didn't change any files.")
            return
        self.undo_task(journal, entry.id)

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
        for widget in (self.speak_button, self.live_check):
            widget.configure(state="disabled" if busy else "normal")
        # While Navya works the box stays open: what you send is a note that steers it.
        self.run_button.configure(text="Add note ➤" if busy else "Send ➤")
        self.placeholder.configure(text=_BUSY_HINT if busy else _IDLE_HINT)
        for widget in (self.pause_button, self.resume_button, self.stop_button):
            widget.configure(state="normal" if busy else "disabled")
        if busy:
            self.busy_bar.grid(row=1, column=0, sticky="ew", pady=(8, 0))
            self.progress.start(12)
            self.overlay_text.set("Working...")
        else:
            self.progress.stop()
            self.busy_bar.grid_remove()
        self._show_overlay(busy)

    def start(self) -> None:
        goal = self.goal.get("1.0", "end").strip()
        if self._busy and goal:
            self._steer(goal)
            return
        if self._busy or not goal:
            return
        self.chat.user(goal)
        self.goal.delete("1.0", "end")
        self._composer_changed()
        self._turn, self._turn_answer, self._turn_receipt = [], False, False
        self._turn_goal = goal
        self._turn_live = self.live.get()
        self._set_busy(True)
        self.status.set("Working...")
        mode, live = self.mode.get(), self.live.get()

        def work() -> None:
            self._events.put(("done", self.session.run(goal, mode, live)))

        threading.Thread(target=work, daemon=True).start()

    def _steer(self, text: str) -> None:
        """Send a follow-up to the task that is running (Skydive-style steering)."""

        outcome = self.session.steer(text)
        if outcome == "noted":
            self.chat.user(text)
            self.goal.delete("1.0", "end")
            self._composer_changed()
            self.chat.activity("Got it. I'll use that at my next step.", "info")
        elif outcome == "fixed plan":
            self.chat.activity("Simple mode follows a fixed plan, so I can't change course "
                               "mid-way. Press Stop, then send this as a new request.", "warning")
        else:
            self.status.set("I'm listening or busy; send that once I'm done.")

    def speak(self) -> None:
        if self._busy:
            return
        if self.conversation.get():
            self.talk()
            return
        self._set_busy(True)
        self.status.set("Listening... speak now.")

        def work() -> None:
            try:
                self._events.put(("heard", self.listen()))
            except RuntimeError as exc:
                self._events.put(("unheard", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def talk(self) -> None:
        """Continuous spoken conversation; say "stop listening" to end."""

        from navya.conversation import Conversation

        self._set_busy(True)
        self.status.set("Conversation: speak whenever you like; say 'stop listening' to end.")
        mode, live = self.mode.get(), self.live.get()

        def respond(heard: str) -> str:
            self._events.put(("fill", heard))
            state = self.session.run(heard, mode, live)
            return self.session.last_answer or f"Finished: {state.replace('_', ' ')}."

        def work() -> None:
            Conversation(
                self.listen, self.speaker, respond,
                notify=lambda message: self._events.put(("log", (message, "info"))),
            ).run()
            self._events.put(("conversation_end", None))

        threading.Thread(target=work, daemon=True).start()

    # ----- approvals ------------------------------------------------------
    def _approve_from_worker(self, request: ApprovalRequest) -> bool:
        answered = threading.Event()
        lock = threading.Lock()
        answer = [False]

        def settle(value: bool) -> None:
            with lock:
                if not answered.is_set():
                    answer[0] = value
                    answered.set()

        self._events.put(("approve", (request, answered, settle)))
        answered.wait(timeout=120)
        return answer[0]

    def _approval_window(
        self, request: ApprovalRequest, answered: threading.Event | None = None
    ) -> bool:

        window = tk.Toplevel(self.root, bg=BG)
        window.title("Approve this action?")
        window.transient(self.root)
        window.attributes("-topmost", True)
        body = ttk.Frame(window, padding=22)
        body.pack(fill="both", expand=True)
        risk = request.consequence.rsplit("(risk: ", 1)[-1].rstrip(")")
        effect = request.consequence.rsplit(" (risk: ", 1)[0]
        ttk.Label(body, text=f"RISK: {risk.replace('_', ' ').upper()}",
                  style="Section.TLabel").pack(anchor="w")
        ttk.Label(body, text=request.operation, font=(FONT, 14, "bold")).pack(
            anchor="w", pady=(2, 10))
        ttk.Label(body, text=effect, wraplength=int(460 * self._scale)).pack(anchor="w")
        try:
            arguments = json.loads(request.target)
        except ValueError:
            arguments = {"target": request.target}
        if isinstance(arguments, list):  # several steps approved together
            from navya.conversation import describe_step

            arguments = {f"step {n}": describe_step(s["tool"], s.get("arguments", {}))
                         for n, s in enumerate(arguments, start=1)}
        details = ttk.Frame(body, padding=(0, 12, 0, 0))
        details.pack(fill="x")
        for row, (key, value) in enumerate(dict(arguments).items()):
            ttk.Label(details, text=key.replace("_", " "), style="Muted.TLabel").grid(
                row=row, column=0, sticky="nw", padx=(0, 16), pady=2)
            shown = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
            ttk.Label(details, text=shown, wraplength=int(360 * self._scale)).grid(
                row=row, column=1, sticky="w", pady=2)
        chosen = [False]

        def choose(value: bool) -> None:
            chosen[0] = value
            window.destroy()

        row_frame = ttk.Frame(body, padding=(0, 18, 0, 0))
        row_frame.pack(fill="x")
        external = "external_side_effect" in request.consequence
        if external:
            tk.Label(body, text="This sends a message outside your computer.", bg=BG, fg=BAD,
                     font=(FONT, 10, "bold")).pack(anchor="w", pady=(12, 0), before=row_frame)
        ttk.Button(row_frame, text="Send message" if external else "Approve once",
                   style="Accent.TButton", command=lambda: choose(True)).pack(side="right")
        deny = ttk.Button(row_frame, text="Deny", command=lambda: choose(False))
        deny.pack(side="right", padx=8)
        deny.focus_set()
        window.bind("<Escape>", lambda _e: choose(False))
        try:
            _dark_title_bar(window)
        except (OSError, AttributeError, tk.TclError):
            pass
        window.grab_set()
        if answered is not None:
            def watch() -> None:
                if answered.is_set():
                    choose(False)
                elif window.winfo_exists():
                    window.after(50, watch)

            window.after(50, watch)
        self.root.wait_window(window)
        return chosen[0]

    # ----- worker <-> window -------------------------------------------
    def _poll(self) -> None:
        if not self.root.winfo_exists():
            return
        try:
            while not self._events.empty():
                kind, value = self._events.get_nowait()
                if kind == "log":
                    if value[1] == "receipt":
                        self.receipt_path = Path(value[0])
                        self._turn_receipt = True
                        if self.show_receipts:
                            self.show_receipt(self.receipt_path)
                        continue
                    self._write(*value)
                elif kind == "call":
                    value()
                elif kind == "approve":
                    request, answered, settle = value
                    if answered.is_set():
                        continue
                    self.chat.activity("Waiting for your OK…", "warning")
                    if self.root.state() in {"iconic", "withdrawn"}:
                        self.root.deiconify()  # the approval window belongs to it
                    if self.conversation.get():
                        def listen_approval(
                            req: ApprovalRequest = request,
                            done: threading.Event = answered,
                            resolve: Callable[[bool], None] = settle,
                        ) -> None:
                            from navya.conversation import voice_approval_verdict

                            verdict = voice_approval_verdict(
                                req, self.listen, self.speaker, stop_when=done.is_set
                            )
                            if verdict is not None:
                                resolve(verdict)

                        threading.Thread(target=listen_approval, daemon=True).start()
                    try:
                        if self.approval_dialog == self._approval_window:
                            settle(self._approval_window(request, answered))
                        else:
                            settle(self.approval_dialog(request))
                    finally:
                        answered.set()
                elif kind == "done":
                    self._set_busy(False)
                    self._finish_turn(value)
                    self.status.set(f"Finished: {value.replace('_', ' ')}.")
                    self._refresh_history()
                    if self.speak_replies.get():
                        self.speaker(self.session.last_answer or f"Finished: {value.replace('_', ' ')}.")
                elif kind == "notice":
                    self._show_notice(*value)
                elif kind == "watched":
                    self._watched(*value)
                elif kind == "summon":
                    self.summon()
                elif kind == "quickbar":
                    self.toggle_quickbar()
                elif kind == "tray":
                    self.tray_action(value)
                elif kind == "quick_heard":
                    if value.strip():
                        self.quickbar.heard(value.strip())
                    else:
                        self.quickbar.unheard("I didn't catch that. Try again, or type it.")
                elif kind == "quick_unheard":
                    self.quickbar.unheard(value)
                elif kind == "fill":
                    self._fill(value)
                elif kind == "conversation_end":
                    self._set_busy(False)
                    self.chat.end_turn("completed")
                    self.status.set("Conversation ended.")
                    self._refresh_history()
                elif kind == "ai":
                    self.ai_label.configure(text=value)
                elif kind == "heard":
                    self._set_busy(False)
                    self._fill(value)
                    self.status.set("Check the text, then press Run.")
                else:
                    self._set_busy(False)
                    self.status.set(value)
        finally:
            self.root.after(50, self._poll)


def main() -> None:
    """Open the window and block until it is closed."""

    from navya.env_file import load_env_file

    load_env_file()
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined,unused-ignore]
    root = tk.Tk()
    app = NavyaApp(root, hotkey=os.environ.get("NAVYA_HOTKEY", "ctrl+alt+n"))
    try:
        root.mainloop()
    finally:
        app.close()
