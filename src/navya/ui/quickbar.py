"""Quick bar: a slim bar at the top edge of the screen for asking Navya without its window.

Opened with a shortcut (Ctrl+Alt+B by default). Type and press Enter: a new request
runs as usual (approvals still pop up), or, while Navya works, what you type steers it.
The current step and then Navya's reply show under the bar; Esc hides it.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

from navya.ui.palette import current as C

FONT = "Segoe UI"
_WIDTH = 680  # at 100% scaling
_TOP = 14
_LINGER_MS = 12000  # a reply stays this long unless you are typing


def bar_geometry(screen_width: int, scale: float) -> tuple[int, int, int]:
    """Left edge, top edge and width of the bar: centred near the top of the main screen."""

    width = int(_WIDTH * scale)
    return (screen_width - width) // 2, int(_TOP * scale), width


class QuickBar:
    def __init__(self, root: tk.Misc, submit: Callable[[str], None],
                 open_main: Callable[[], None], scale: float = 1.0,
                 listen: Callable[[], None] | None = None) -> None:
        self.root, self.submit, self.open_main, self.scale = root, submit, open_main, scale
        self.listen = listen
        self.window = tk.Toplevel(root, bg=C["ACCENT"])
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.title("Navya quick bar")
        inner = tk.Frame(self.window, bg=C["SURFACE"])
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        row = tk.Frame(inner, bg=C["SURFACE"])
        row.pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(row, text="●", fg=C["ACCENT"], bg=C["SURFACE"],
                 font=(FONT, 12)).pack(side="left", padx=(0, 8))
        self.entry = tk.Entry(row, bg=C["SURFACE"], fg=C["TEXT"], insertbackground=C["TEXT"],
                              relief="flat", font=(FONT, 13), highlightthickness=0)
        self.entry.pack(side="left", fill="x", expand=True)
        self.hint = tk.Label(row, text="Ask Navya…", fg=C["MUTED"], bg=C["SURFACE"],
                             font=(FONT, 12), cursor="xterm")
        self.hint.bind("<Button-1>", lambda _e: self.entry.focus_set())
        tk.Button(row, text="⤢", command=self._open_main, relief="flat", bg=C["SURFACE"],
                  fg=C["MUTED"], activebackground=C["CARD"], bd=0, font=(FONT, 12),
                  cursor="hand2").pack(side="right", padx=(8, 0))
        self.mic_button = tk.Button(row, text="🎤", command=self.mic, relief="flat",
                                    bg=C["SURFACE"], fg=C["TEXT"], activebackground=C["CARD"],
                                    bd=0, font=(FONT, 12), cursor="hand2")
        self.mic_button.pack(side="right", padx=(8, 0))
        self.message = tk.StringVar(root, value="")
        self.reply = tk.Label(inner, textvariable=self.message, fg=C["TEXT"], bg=C["SURFACE"],
                              font=(FONT, 11), justify="left", anchor="w")
        self.footer = tk.Label(inner, text="Enter to send · 🎤 to speak · Esc to close · ⤢ opens Navya",
                               fg=C["MUTED"], bg=C["SURFACE"], font=(FONT, 9), anchor="w")
        self.footer.pack(fill="x", padx=36, pady=(0, 8))
        self.entry.bind("<Return>", lambda _e: self.send())
        self.entry.bind("<Escape>", lambda _e: self.hide())
        self.entry.bind("<KeyRelease>", lambda _e: self._hint())
        self._job: str | None = None
        self.visible = False
        self._hint()

    # ----- showing ------------------------------------------------------
    def show(self) -> None:
        x, y, width = bar_geometry(self.root.winfo_screenwidth(), self.scale)
        self.reply.configure(wraplength=width - int(60 * self.scale))
        self.window.geometry(f"{width}x{self.window.winfo_reqheight()}+{x}+{y}")
        self.window.deiconify()
        self.window.lift()
        self.visible = True
        self.window.after(30, self._focus)
        self._resize()

    def _focus(self) -> None:
        try:
            self.window.focus_force()
            self.entry.focus_set()
        except tk.TclError:
            pass

    def hide(self) -> None:
        self._cancel_linger()
        self.window.withdraw()
        self.visible = False

    def toggle(self) -> None:
        self.hide() if self.visible else self.show()

    def _open_main(self) -> None:
        self.hide()
        self.open_main()

    # ----- talking ------------------------------------------------------
    def mic(self) -> None:
        """Speak instead of typing; what was heard lands in the bar for you to check."""

        if self.listen is None:
            return
        self._cancel_linger()
        self.mic_button.configure(state="disabled")
        self._say("…  Listening, speak now.", C["ACCENT"])
        self.listen()

    def heard(self, text: str) -> None:
        self.mic_button.configure(state="normal")
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self._hint()
        self._say("Check it, then press Enter.", C["MUTED"])
        self._focus()

    def unheard(self, problem: str) -> None:
        self.mic_button.configure(state="normal")
        self._say(problem, C["WARN"])

    def send(self) -> None:
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._hint()
        self._cancel_linger()
        self.submit(text)

    def activity(self, text: str) -> None:
        """What Navya is doing now (muted), while it works."""

        self._cancel_linger()
        self._say(f"…  {text}", C["MUTED"])

    def answer(self, text: str) -> None:
        """Navya's reply; the bar tidies itself away after a while if you leave it."""

        self._say(text, C["TEXT"])
        self._cancel_linger()
        self._job = self.window.after(_LINGER_MS, self._linger_done)

    def _say(self, text: str, colour: str) -> None:
        self.message.set(text if len(text) <= 600 else text[:599] + "…")
        self.reply.configure(fg=colour)
        if not self.reply.winfo_ismapped():
            self.reply.pack(fill="x", padx=36, pady=(0, 6), before=self.footer)
        self._resize()

    def _linger_done(self) -> None:
        self._job = None
        if not self.entry.get().strip():
            self.hide()

    def _cancel_linger(self) -> None:
        if self._job is not None:
            self.window.after_cancel(self._job)
            self._job = None

    def _hint(self) -> None:
        if self.entry.get():
            self.hint.place_forget()
        else:
            self.hint.place(in_=self.entry, x=2, y=0)

    def _resize(self) -> None:
        if not self.visible:
            return
        self.window.update_idletasks()
        x, y, width = bar_geometry(self.root.winfo_screenwidth(), self.scale)
        self.window.geometry(f"{width}x{self.window.winfo_reqheight()}+{x}+{y}")

    def destroy(self) -> None:
        self._cancel_linger()
        try:
            self.window.destroy()
        except tk.TclError:
            pass
