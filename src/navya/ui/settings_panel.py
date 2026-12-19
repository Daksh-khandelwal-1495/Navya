"""Settings: custom instructions, auto-resume, pointer speed, shortcuts, forget everything."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from navya.prefs import Preferences
from navya.ui.palette import current as C

FONT = "Segoe UI"


class SettingsPanel:
    def __init__(self, root: tk.Misc, prefs: Preferences, apply: Callable[[], None],
                 forget: Callable[[], int], confirm: Callable[[str, str], bool],
                 on_close: Callable[[], None], shortcuts: str,
                 welcome: Callable[[], None] | None = None) -> None:
        self.prefs, self.apply, self.forget = prefs, apply, forget
        self.welcome = welcome
        self.confirm, self.on_close = confirm, on_close
        self.window = tk.Toplevel(root, bg=C["BG"])
        self.window.title("Navya settings")
        self.window.transient(root)  # type: ignore[call-overload]
        self.window.protocol("WM_DELETE_WINDOW", self.cancel)
        body = ttk.Frame(self.window, padding=22)
        body.pack(fill="both", expand=True)

        ttk.Label(body, text="Settings", style="Title.TLabel").pack(anchor="w", pady=(0, 12))
        ttk.Label(body, text="CUSTOM INSTRUCTIONS", style="Section.TLabel").pack(anchor="w")
        ttk.Label(body, text="How Navya should work and answer, e.g. “Keep answers short.” "
                  "They never replace your approvals.", style="Muted.TLabel",
                  wraplength=460).pack(anchor="w", pady=(2, 6))
        self.instructions = tk.Text(body, height=5, width=56, wrap="word", bg=C["CARD"],
                                    fg=C["TEXT"], insertbackground=C["TEXT"], relief="flat",
                                    font=(FONT, 11), padx=10, pady=8, highlightthickness=0)
        self.instructions.insert("1.0", prefs.instructions)
        self.instructions.pack(fill="x")

        ttk.Label(body, text="TAKING OVER", style="Section.TLabel").pack(anchor="w", pady=(16, 4))
        self.auto_resume = tk.BooleanVar(self.window, value=prefs.auto_resume)
        ttk.Checkbutton(body, text="When I move the mouse, carry on by yourself 3 s after I stop",
                        variable=self.auto_resume, style="Switch.TCheckbutton").pack(anchor="w")
        self.notifications = tk.BooleanVar(self.window, value=prefs.notifications)
        ttk.Checkbutton(body, text="Notify me (Windows notification) when a task or watch "
                        "finishes while I'm elsewhere", variable=self.notifications,
                        style="Switch.TCheckbutton").pack(anchor="w", pady=(6, 0))

        ttk.Label(body, text="NAVYA'S POINTER", style="Section.TLabel").pack(anchor="w", pady=(16, 4))
        self.pointer_speed = tk.StringVar(self.window, value=prefs.pointer_speed)
        speeds = ttk.Frame(body)
        speeds.pack(anchor="w")
        for label, value in (("Slow, easy to follow", "slow"), ("Normal", "normal"),
                             ("Instant", "instant")):
            ttk.Radiobutton(speeds, text=label, value=value, variable=self.pointer_speed,
                            style="Toggle.TButton").pack(side="left", padx=(0, 6))

        ttk.Label(body, text="TEXT SIZE", style="Section.TLabel").pack(anchor="w", pady=(16, 4))
        self.text_size = tk.StringVar(self.window, value=prefs.text_size)
        sizes = ttk.Frame(body)
        sizes.pack(anchor="w")
        for label, value in (("Small", "small"), ("Normal", "normal"), ("Large", "large"),
                             ("Extra large", "x-large")):
            ttk.Radiobutton(sizes, text=label, value=value, variable=self.text_size,
                            style="Toggle.TButton").pack(side="left", padx=(0, 6))

        ttk.Label(body, text="SHORTCUTS", style="Section.TLabel").pack(anchor="w", pady=(16, 4))
        ttk.Label(body, text=shortcuts, style="Muted.TLabel", wraplength=460,
                  justify="left").pack(anchor="w")

        ttk.Label(body, text="YOUR PRIVATE APPS", style="Section.TLabel").pack(anchor="w",
                                                                              pady=(16, 2))
        ttk.Label(body, text="One per line: a program (journal.exe) or words in a window's title "
                  "(Tax return). Navya never reads, captures or controls them, on top of password "
                  "managers and banking pages.", style="Muted.TLabel",
                  wraplength=460).pack(anchor="w", pady=(0, 6))
        self.private_apps = tk.Text(body, height=3, width=56, wrap="none", bg=C["CARD"],
                                    fg=C["TEXT"], insertbackground=C["TEXT"], relief="flat",
                                    font=(FONT, 10), padx=10, pady=6, highlightthickness=0)
        self.private_apps.insert("1.0", "\n".join(prefs.private_apps))
        self.private_apps.pack(fill="x")

        ttk.Label(body, text="MEMORY", style="Section.TLabel").pack(anchor="w", pady=(16, 4))
        self.forget_button = ttk.Button(body, text="Forget everything Navya remembers",
                                        command=self.forget_everything)
        self.forget_button.pack(anchor="w")
        if welcome is not None:
            self.welcome_button = ttk.Button(body, text="Show the welcome again",
                                             command=self.show_welcome)
            self.welcome_button.pack(anchor="w", pady=(8, 0))

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(20, 0))
        ttk.Button(buttons, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.cancel).pack(side="right", padx=(0, 8))
        self.window.bind("<Escape>", lambda _e: self.cancel())

    def save(self) -> None:
        self.prefs.update(instructions=self.instructions.get("1.0", "end"),
                          auto_resume=bool(self.auto_resume.get()),
                          notifications=bool(self.notifications.get()),
                          private_apps=self.private_apps.get("1.0", "end").splitlines(),
                          pointer_speed=self.pointer_speed.get(),
                          text_size=self.text_size.get())
        self.apply()
        self.cancel()

    def show_welcome(self) -> None:
        self.cancel()
        if self.welcome is not None:
            self.welcome()

    def forget_everything(self) -> None:
        if self.confirm("Forget everything?",
                        "Navya will forget every fact it remembers about you. This cannot be undone."):
            count = self.forget()
            self.forget_button.configure(text=f"Forgot {count} fact{'' if count == 1 else 's'}",
                                         state="disabled")

    def cancel(self) -> None:
        try:
            self.window.destroy()
        except tk.TclError:
            pass
        self.on_close()
