"""A small always-on-top Navya notice in the bottom-right corner, for reminders and routines."""

from __future__ import annotations

import sys
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from navya.ui.palette import ACCENT, BG, TEXT, dark_title_bar

_MARGIN, _TASKBAR, _GAP, _WIDTH = 16, 56, 10, 360
_OPEN: list[Notice] = []


class Notice:
    """Done closes it; Snooze (reminders only) calls ``on_snooze`` and closes it."""

    def __init__(self, master: tk.Misc, title: str, message: str,
                 on_snooze: Callable[[], None] | None = None,
                 on_close: Callable[[Notice], None] | None = None) -> None:
        self.on_close = on_close
        self.top = 0
        scale = max(1.0, master.winfo_fpixels("1i") / 96)
        width = int(_WIDTH * scale)
        self.window = tk.Toplevel(master)
        self.window.withdraw()
        self.window.title(f"Navya - {title}")
        self.window.configure(bg=BG)
        self.window.attributes("-topmost", True)
        if sys.platform == "win32":
            self.window.attributes("-toolwindow", True)  # slim title bar, close button only
        self.window.resizable(False, False)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        pad = int(14 * scale)
        frame = tk.Frame(self.window, bg=BG, padx=pad, pady=pad)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text=f"Navya  ·  {title}", font=("Segoe UI Semibold", 11), bg=BG,
                 fg=ACCENT, justify="left", wraplength=width - 2 * pad).pack(anchor="w")
        self.message = tk.Label(frame, text=message, font=("Segoe UI", 10), bg=BG, fg=TEXT,
                                justify="left", wraplength=width - 2 * pad)
        self.message.pack(anchor="w", pady=(6, 12))
        buttons = tk.Frame(frame, bg=BG)
        buttons.pack(fill="x")
        self.done_button = ttk.Button(buttons, text="Done", command=self.close)
        self.done_button.pack(side="right")
        self.snooze_button: ttk.Button | None = None
        if on_snooze is not None:
            def snooze() -> None:
                on_snooze()
                self.close()

            self.snooze_button = ttk.Button(buttons, text="Snooze 10 min", command=snooze)
            self.snooze_button.pack(side="right", padx=(0, 8))
        self._place(width)
        dark_title_bar(self.window)
        _OPEN.append(self)
        self.window.deiconify()
        self.window.lift()
        self.window.bell()

    def _place(self, width: int) -> None:
        """Bottom-right, above the taskbar, stacked above any notices already open."""

        self.window.update_idletasks()
        height = self.window.winfo_reqheight()
        screen_w, screen_h = self.window.winfo_screenwidth(), self.window.winfo_screenheight()
        bottom = screen_h - _TASKBAR
        for other in _OPEN:
            if other.window.winfo_exists():
                bottom = min(bottom, other.top - _GAP)
        y = max(bottom - height, _MARGIN)
        self.top = y
        self.window.geometry(f"{width}x{height}+{max(screen_w - width - _MARGIN, 0)}+{y}")
        self.window.update_idletasks()

    def close(self) -> None:
        if self in _OPEN:
            _OPEN.remove(self)
        if self.window.winfo_exists():
            self.window.destroy()
        if self.on_close is not None:
            self.on_close(self)
