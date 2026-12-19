"""First-run welcome: three short steps the first time Navya opens.

1. Pick a brain (Simple, Local AI or Cloud AI), with a live check of whether it is ready.
2. A short safety tour: dry run, approvals, how to stop it, privacy and undo.
3. A theme, previewed live, and a few things to try.

Closing it early keeps what you had. Nothing is sent anywhere: the checks only look at this PC
(is Ollama answering on localhost? is a cloud key set?) and never show the key.
"""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from navya.prefs import BRAINS
from navya.ui.palette import current as C

FONT = "Segoe UI"

BRAIN_TEXT = {
    "Simple commands (no AI)": ("⚡  Simple", (
        "Fast, fixed commands like “open Notepad” or “what time is it”. Works offline with "
        "no setup.")),
    "Local AI agent": ("🖥  Local AI", (
        "Plans tasks with a model on this PC (Ollama). Your screen and files stay here.")),
    "Cloud AI agent": ("☁  Cloud AI", (
        "The strongest planner. Sends the request and what Navya reads to the cloud model, "
        "and asks before sharing private things.")),
}

SAFETY = [
    ("🧪", "Practice first", (
     "Navya starts in dry run: it shows what it would do. Turn on "
     "Live when you want it to really click and type.")),
    ("✋", "You approve", (
     "Anything that leaves your PC or changes things, like sending a message, "
     "waits for your OK on the exact text.")),
    ("⎋", "Stop any time", (
     "Press Esc twice, or just move the mouse: Navya pauses and hands "
     "control back to you.")),
    ("🔒", "Private by default", (
     "Password managers and banking windows are never read, and "
     "file changes can be undone with one click.")),
]

TRY = ["What files are in my workspace?", "Show me where Equals is in Calculator",
       "Remind me to stretch in 20 minutes"]


def default_brain_check(mode: str) -> tuple[bool, str]:
    """Is this brain ready on this PC? Looks only at local settings and localhost."""

    if mode == "Local AI agent":
        from navya.cli import ollama_models

        models = ollama_models()
        if models is None:
            return False, "Ollama isn't running. Install it from ollama.com, then reopen Navya."
        model = os.environ.get("NAVYA_OLLAMA_MODEL", "")
        if not model:
            return False, (f"Ollama is running ({len(models)} models) but none is chosen: set "
                           "NAVYA_OLLAMA_MODEL in .env.")
        ready = any(m == model or m.startswith(model + ":") for m in models)
        return (True, f"Ready: {model} is installed.") if ready else \
            (False, f"{model} isn't downloaded yet: run  ollama pull {model}")
    if mode == "Cloud AI agent":
        key = bool(os.environ.get("NAVYA_NVIDIA_API_KEY"))
        enabled = os.environ.get("NAVYA_CLOUD_ENABLED") == "1"
        if key and enabled:
            return True, "Ready: a cloud key is set (it is never shown)."
        if key:
            return False, "A key is set but the cloud is off: set NAVYA_CLOUD_ENABLED=1 in .env."
        return False, "No cloud key yet: add NAVYA_NVIDIA_API_KEY to .env."
    return True, "Ready. Nothing to set up."


class Welcome:
    def __init__(self, root: tk.Misc, current_mode: str, current_theme: str,
                 check: Callable[[str], tuple[bool, str]],
                 preview_theme: Callable[[str], None],
                 finish: Callable[[str, str], None]) -> None:
        self.root, self.check, self.preview_theme, self.finish = root, check, preview_theme, finish
        self.start_mode, self.start_theme = current_mode, current_theme
        self.mode = tk.StringVar(root, value=current_mode if current_mode in BRAINS else BRAINS[0])
        self.theme = current_theme
        self.step = 0
        self.title_text = tk.StringVar(root)
        self.check_text = tk.StringVar(root, value="")
        self._check_ok = True
        self._done = False
        self._results: queue.Queue[tuple[str, bool, str]] = queue.Queue()

        self.window = tk.Toplevel(root, bg=C["BG"])
        self.window.title("Welcome to Navya")
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.skip)
        self.window.bind("<Escape>", lambda _e: self.skip())
        self.outer = ttk.Frame(self.window, padding=(28, 24))
        self.outer.pack(fill="both", expand=True)
        self.scale = max(1.0, float(self.window.winfo_fpixels("1i")) / 96)
        self.wrap = int(500 * self.scale)  # one width for every step, so the window doesn't jump
        ttk.Frame(self.outer, width=int(560 * self.scale), height=1).pack()
        self.dots = ttk.Label(self.outer, style="Muted.TLabel")
        self.dots.pack(anchor="w")
        ttk.Label(self.outer, textvariable=self.title_text, style="Title.TLabel").pack(
            anchor="w", pady=(4, 12))
        self.page = ttk.Frame(self.outer)
        self.page.pack(fill="both", expand=True)
        bar = ttk.Frame(self.outer)
        bar.pack(fill="x", pady=(18, 0))
        self.skip_button = ttk.Button(bar, text="Skip for now", command=self.skip)
        self.skip_button.pack(side="left")
        self.next_button = ttk.Button(bar, text="Next  →", style="Accent.TButton",
                                      command=self.next)
        self.next_button.pack(side="right")
        self.back_button = ttk.Button(bar, text="←  Back", command=self.back)
        self.back_button.pack(side="right", padx=(0, 8))
        self._show()
        self.window.update_idletasks()
        self._centre()
        self.choose(self.mode.get())

    # ----- navigation ----------------------------------------------------
    def next(self) -> None:
        if self.step < 2:
            self.step += 1
            self._show()
        else:
            self._close(self.mode.get(), self.theme)

    def back(self) -> None:
        if self.step > 0:
            self.step -= 1
            self._show()

    def skip(self) -> None:
        """Close early: keep the brain and theme you had."""

        if self.theme != self.start_theme:
            self.preview_theme(self.start_theme)
        self._close(self.start_mode, self.start_theme)

    def _close(self, mode: str, theme: str) -> None:
        if self._done:
            return
        self._done = True
        self.window.destroy()
        self.finish(mode, theme)

    # ----- choices -------------------------------------------------------
    def choose(self, mode: str) -> None:
        self.mode.set(mode)
        self.check_text.set("Checking…")
        self._check_ok = True

        def work() -> None:
            try:
                ok, text = self.check(mode)
            except Exception as exc:  # noqa: BLE001 - a check must never break the welcome
                ok, text = False, f"Couldn't check: {exc}"
            self._results.put((mode, ok, text))  # Tk is only touched on its own thread

        threading.Thread(target=work, daemon=True).start()
        self.window.after(50, self._poll)

    def _poll(self) -> None:
        if self._done:
            return
        try:
            mode, ok, text = self._results.get_nowait()
        except queue.Empty:
            self.window.after(50, self._poll)
            return
        self._checked(mode, ok, text)

    def _checked(self, mode: str, ok: bool, text: str) -> None:
        if self._done or mode != self.mode.get():
            return
        self._check_ok = ok
        self.check_text.set(("✓  " if ok else "!  ") + text)
        label = getattr(self, "check_label", None)
        if label is not None and label.winfo_exists():
            label.configure(fg=C["OK"] if ok else C["WARN"])

    def pick_theme(self, theme: str) -> None:
        if theme == self.theme:
            return
        self.theme = theme
        self.preview_theme(theme)
        self.window.configure(bg=C["BG"])
        self._show()

    # ----- pages ---------------------------------------------------------
    def _show(self) -> None:
        for child in self.page.winfo_children():
            child.destroy()
        self.dots.configure(text="  ".join("●" if n == self.step else "○" for n in range(3))
                            + f"     Step {self.step + 1} of 3")
        self.back_button.configure(state="normal" if self.step else "disabled")
        self.next_button.configure(text="Start using Navya" if self.step == 2 else "Next  →")
        [self._brain_page, self._safety_page, self._theme_page][self.step]()
        self.window.update_idletasks()  # never shrink between steps, so the buttons stay put
        self._tallest = max(getattr(self, "_tallest", 0), self.window.winfo_reqheight())
        self.window.minsize(self.window.winfo_reqwidth(), self._tallest)

    def _card(self, parent: tk.Misc) -> tk.Frame:
        return tk.Frame(parent, bg=C["CARD"], padx=14, pady=10, highlightthickness=1,
                        highlightbackground=C["BADGE_BG"])

    def _brain_page(self) -> None:
        self.title_text.set("Hi, I'm Navya 👋")
        ttk.Label(self.page, text="Which brain should I use? You can change this any time "
                  "under Mode in the sidebar.", style="Muted.TLabel",
                  wraplength=self.wrap).pack(anchor="w", pady=(0, 10))
        for mode in BRAINS:
            name, about = BRAIN_TEXT[mode]
            card = self._card(self.page)
            card.pack(fill="x", pady=4)
            pick = tk.Radiobutton(card, text=name, value=mode, variable=self.mode,
                           command=self._chooser(mode), bg=C["CARD"], fg=C["TEXT"],
                           selectcolor=C["CARD"], activebackground=C["CARD"],
                           activeforeground=C["TEXT"], font=(FONT, 12, "bold"),
                           anchor="w", bd=0, highlightthickness=0, cursor="hand2")
            pick.pack(anchor="w")
            about_label = tk.Label(card, text=about, bg=C["CARD"], fg=C["MUTED"],
                                   font=(FONT, 10), wraplength=self.wrap - 40, justify="left",
                                   cursor="hand2")
            about_label.pack(anchor="w", padx=(24, 0))
            for widget in (card, about_label):  # the whole card picks this brain
                widget.bind("<Button-1>", self._card_click(mode))
        self.check_label = tk.Label(self.page, textvariable=self.check_text, bg=C["BG"],
                                    fg=C["OK"] if self._check_ok else C["WARN"],
                                    font=(FONT, 10), wraplength=self.wrap, justify="left")
        self.check_label.pack(anchor="w", pady=(10, 0))

    def _safety_page(self) -> None:
        self.title_text.set("How Navya keeps you safe")
        for icon, head, body in SAFETY:
            card = self._card(self.page)
            card.pack(fill="x", pady=4)
            tk.Label(card, text=icon, bg=C["CARD"], fg=C["ACCENT"], font=(FONT, 16),
                     width=2).pack(side="left", anchor="n")
            text = tk.Frame(card, bg=C["CARD"])
            text.pack(side="left", fill="x", padx=(8, 0))
            tk.Label(text, text=head, bg=C["CARD"], fg=C["TEXT"],
                     font=(FONT, 11, "bold")).pack(anchor="w")
            tk.Label(text, text=body, bg=C["CARD"], fg=C["MUTED"], font=(FONT, 10),
                     wraplength=self.wrap - 60, justify="left").pack(anchor="w")

    def _card_click(self, mode: str) -> Callable[[object], None]:
        return lambda _event: self.choose(mode)

    def _chooser(self, mode: str) -> Callable[[], None]:
        return lambda: self.choose(mode)

    def _theme_picker(self, theme: str) -> Callable[[], None]:
        return lambda: self.pick_theme(theme)

    def _theme_page(self) -> None:
        self.title_text.set("Make it yours")
        ttk.Label(self.page, text="Pick a look (the ☀ / ☾ button in the header switches later).",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 8))
        row = ttk.Frame(self.page)
        row.pack(anchor="w")
        for theme, label in (("dark", "☾  Dark"), ("light", "☀  Light")):
            ttk.Button(row, text=label, command=self._theme_picker(theme),
                       style="Accent.TButton" if theme == self.theme else "TButton",
                       width=12).pack(side="left", padx=(0, 8))
        ttk.Label(self.page, text="THINGS TO TRY", style="Section.TLabel").pack(
            anchor="w", pady=(18, 4))
        for idea in TRY:
            card = self._card(self.page)
            card.pack(fill="x", pady=3)
            tk.Label(card, text=f"“{idea}”", bg=C["CARD"], fg=C["TEXT"],
                     font=(FONT, 11)).pack(anchor="w")
        ttk.Label(self.page, text="Press Ctrl+Alt+B anywhere for the quick bar.",
                  style="Muted.TLabel").pack(anchor="w", pady=(10, 0))

    def _centre(self) -> None:
        w, h = self.window.winfo_reqwidth(), self.window.winfo_reqheight()
        sw, sh = self.window.winfo_screenwidth(), self.window.winfo_screenheight()
        self.window.geometry(f"+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
