"""The conversation: your messages, Navya's replies, and each task's steps folded in between."""

from __future__ import annotations

import re
import sys
import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any

from navya.ui.palette import current as C

FONT = "Segoe UI"

# Text size (Settings): named fonts, so changing the size updates every widget at once.
TEXT_SIZES = {"small": 0.9, "normal": 1.0, "large": 1.15, "x-large": 1.3}
_BASE = {"bubble": (11, "normal"), "name": (10, "bold"), "note": (8, "normal"),
         "header": (9, "bold"), "step": (9, "normal"), "composer": (12, "normal"),
         "hint": (11, "normal")}


def _fonts(widget: tk.Misc) -> dict[str, Any]:
    top = widget.nametowidget(".")  # fonts belong to one Tcl interpreter: keep them on its root
    return top.__dict__.setdefault("_navya_fonts", {"factor": 1.0})  # type: ignore[no-any-return]


def chat_font(widget: tk.Misc, kind: str) -> tkfont.Font:
    fonts = _fonts(widget)
    if kind not in fonts:
        size, weight = _BASE[kind]
        fonts[kind] = tkfont.Font(root=widget, family=FONT,
                                  weight="bold" if weight == "bold" else "normal",
                                  size=round(size * fonts["factor"]))
    return fonts[kind]  # type: ignore[no-any-return]


def set_text_size(widget: tk.Misc, name: str) -> None:
    fonts = _fonts(widget)
    fonts["factor"] = TEXT_SIZES.get(name, 1.0)
    for kind, font in fonts.items():
        if kind != "factor":
            font.configure(size=round(_BASE[kind][0] * fonts["factor"]))
MARKS = {"step": "○ ", "result": "✓ ", "skipped": "– ", "error": "✕ ", "warning": "! "}
COLOURS = {"step": "ACCENT", "result": "OK", "skipped": "WARN", "warning": "WARN",
           "error": "BAD", "info": "MUTED"}
STATE_WORDS = {"completed": "done", "failed": "failed", "cancelled": "stopped",
               "needs_user_input": "waiting for you"}


_TOOL = re.compile(r"^([a-z_]+\.[a-z_]+)(?::\s*(.*))?$", re.DOTALL)
_PLAN_LINE = re.compile(r"^(Plan \(\d+ steps?\)|\d+\. [a-z_]+\.[a-z_]+\b.*)$", re.DOTALL)


STEP_WORDS = {
    "browser.follow_link": "Following a link", "browser.read_page": "Reading the web page",
    "desktop.allow_app_for_task": "Getting an app ready", "desktop.click": "Clicking",
    "desktop.click_sequence": "Clicking through", "desktop.click_text": "Clicking",
    "desktop.click_icon": "Clicking", "desktop.enter_on_keypad": "Pressing the keys",
    "desktop.inspect_window": "Looking at a window", "desktop.list_windows": "Checking open windows",
    "desktop.open_app": "Opening the app", "desktop.press_keys": "Pressing keys",
    "desktop.read_window": "Reading the window", "desktop.scroll": "Scrolling",
    "desktop.type_text": "Typing", "memory.forget": "Forgetting", "memory.recall": "Remembering",
    "memory.remember": "Saving to memory", "schedule.add_reminder": "Setting a reminder",
    "schedule.add_routine": "Scheduling a routine", "schedule.cancel": "Cancelling",
    "schedule.list": "Checking your schedule", "screen.capture": "Taking a screenshot",
    "screen.foreground_window": "Checking the front window",
    "screen.pointer_context": "Looking under the pointer", "screen.read_text": "Reading the screen",
    "system.echo": "Thinking", "system.time": "Checking the time",
    "workspace.copy_file": "Copying a file", "workspace.create_folder": "Making a folder",
    "workspace.create_text_file": "Writing a file", "workspace.list_files": "Looking through your files",
    "workspace.move_file": "Moving a file", "workspace.open_in_explorer": "Opening the folder",
    "workspace.read_text_file": "Reading a file", "workspace.search_text": "Searching your files",
    "messaging.whatsapp_to_self": "Messaging you on WhatsApp",
    "messaging.whatsapp_send": "Sending a WhatsApp message",
    "messaging.whatsapp_send_file": "Sending a file on WhatsApp",
    "messaging.whatsapp_read_chat": "Reading a WhatsApp chat",
    "messaging.whatsapp_unread": "Checking unread chats",
    "apps.ask_claude": "Asking Claude in the Claude app",
    "desktop.point_at": "Pointing it out on screen",
    "desktop.annotate": "Labelling what's on screen",
}


def step_label(tool: str) -> str:
    """'workspace.list_files' -> 'Looking through your files', in plain words."""

    return STEP_WORDS.get(tool) or tool.split(".")[-1].replace("_", " ").capitalize()


def friendly(text: str, kind: str) -> str | None:
    """How a task line reads in the chat; None for lines the chat leaves out."""

    text = text.strip()
    if kind == "info" and _PLAN_LINE.match(text):
        return None  # the steps themselves show the plan
    match = _TOOL.match(text)
    if not match or kind not in {"step", "result", "skipped", "error"}:
        return text
    tool, detail = match.group(1), (match.group(2) or "").strip()
    label = step_label(tool)
    if kind == "skipped":
        return f"{label}: skipped, dry run  · {tool}"
    if detail and kind in {"result", "error"}:
        return f"{detail[0].upper()}{detail[1:]}  · {tool}"
    return f"{label}  · {tool}"


class Bubble:
    """One message. Right-click copies its text."""

    def __init__(self, chat: ChatView, role: str, text: str, note: str = "",
                 buttons: Sequence[tuple[str, Callable[[], None]]] = ()) -> None:
        self.chat, self.text = chat, text
        mine = role == "user"
        row = tk.Frame(chat.inner, bg=C["SURFACE"])
        row.pack(fill="x", padx=chat.px(18), pady=(chat.px(6), chat.px(6)))
        if not mine:
            avatar = tk.Label(row, text="N", bg=C["ACCENT"], fg=C["AVATAR_FG"], width=2,
                              font=chat_font(row, "name"))
            avatar.pack(side="left", anchor="n", padx=(0, chat.px(10)), pady=(chat.px(2), 0))
        body = tk.Frame(row, bg=C["USER_BG"] if mine else C["CARD"])
        body.pack(side="right" if mine else "left", anchor="e" if mine else "w")
        self.label = tk.Label(body, text=text, bg=body["bg"], fg="white" if mine else C["TEXT"],
                              font=chat_font(body, "bubble"), justify="left", anchor="w",
                              padx=chat.px(14), pady=chat.px(9))
        self.label.pack(anchor="w")
        chat.wrapped.append(self.label)
        if note:
            tk.Label(body, text=note, bg=body["bg"], fg=C["MUTED"], font=chat_font(body, "note"), justify="left",
                     padx=chat.px(14)).pack(anchor="w", pady=(0, chat.px(8)))
        if buttons:
            bar = tk.Frame(body, bg=body["bg"])
            bar.pack(anchor="w", padx=chat.px(10), pady=(0, chat.px(10)))
            for label, command in buttons:
                ttk.Button(bar, text=label, command=command).pack(side="left", padx=(0, 6))
        for widget in (row, body, self.label):
            widget.bind("<Button-3>", lambda _e: self.copy())
        self.frame = row

    def copy(self) -> None:
        self.chat.clipboard_clear()
        self.chat.clipboard_append(self.text)


class StepGroup:
    """A task's steps under a header; folds to one line when the task ends."""

    def __init__(self, chat: ChatView, banner: str) -> None:
        self.chat, self.banner, self.lines, self.open, self.state = chat, banner, 0, True, ""
        self.steps = 0
        self._dots, self._job = 0, ""
        row = tk.Frame(chat.inner, bg=C["SURFACE"])
        row.pack(fill="x", padx=(chat.px(56), chat.px(18)), pady=chat.px(2))
        self.box = tk.Frame(row, bg=C["GROUP_BG"], highlightthickness=0)
        self.box.pack(anchor="w", fill="x")
        tk.Frame(self.box, bg=C["ACCENT"], width=chat.px(3)).pack(side="left", fill="y")
        inner = tk.Frame(self.box, bg=C["GROUP_BG"])
        inner.pack(side="left", fill="x", expand=True, padx=chat.px(10), pady=chat.px(6))
        self.header = tk.Label(inner, bg=C["GROUP_BG"], fg=C["MUTED"],
                               font=chat_font(inner, "header"), cursor="hand2", anchor="w")
        self.header.pack(anchor="w", fill="x")
        self.header.bind("<Button-1>", lambda _e: self.toggle())
        self.body = tk.Frame(inner, bg=C["GROUP_BG"])
        self.body.pack(anchor="w", fill="x", pady=(chat.px(4), 0))
        self.frame = row
        self._animate()

    def header_text(self) -> str:
        if not self.state:
            return f"{self.banner} · working" + "." * (self._dots % 4)
        shown = self.steps or self.lines
        count = f"{shown} step{'' if shown == 1 else 's'}"
        return f"{'▾' if self.open else '▸'} {count} · {STATE_WORDS.get(self.state, self.state)}"

    def _animate(self) -> None:
        self.header.configure(text=self.header_text())
        if not self.state:
            self._dots += 1
            self._job = self.chat.after(400, self._animate)

    def add(self, text: str, kind: str) -> None:
        self.lines += 1
        self.steps += kind == "step"
        label = tk.Label(self.body, text=MARKS.get(kind, "  ") + text, bg=C["GROUP_BG"],
                         fg=C[COLOURS.get(kind, "TEXT")], font=chat_font(self.body, "step"),
                         justify="left", anchor="w")
        label.pack(anchor="w", fill="x")
        self.chat.wrapped.append(label)

    def finish(self, state: str) -> None:
        self.state = state or "completed"
        if self._job:
            self.chat.after_cancel(self._job)
            self._job = ""
        self.open = True
        self.toggle()

    def toggle(self) -> None:
        self.open = not self.open
        if self.open:
            self.body.pack(anchor="w", fill="x", pady=(self.chat.px(4), 0))
        else:
            self.body.pack_forget()
        self.header.configure(text=self.header_text())
        self.chat.after_idle(self.chat.scroll_region)
        self.chat.after(30, self.chat.scroll_region)


class ChatView(ttk.Frame):
    """A scrolling conversation. ``entries`` keeps (role, text) for every line shown."""

    def __init__(self, master: tk.Misc, scale: float = 1.0) -> None:
        super().__init__(master)
        self.scale = scale
        self.entries: list[tuple[str, str]] = []
        self.groups: list[StepGroup] = []
        self.group: StepGroup | None = None
        self.wrapped: list[tk.Label] = []
        self.canvas = tk.Canvas(self, bg=C["SURFACE"], highlightthickness=0, bd=0)
        self.bar = ttk.Scrollbar(self, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=C["SURFACE"])
        self._window = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _e: self.scroll_region())
        self.canvas.bind("<Configure>", self._resized)
        for widget in (self.canvas, self.inner):
            widget.bind("<Enter>", lambda _e: self._wheel(True))
            widget.bind("<Leave>", lambda _e: self._wheel(False))
        self._width = 600

    def px(self, value: float) -> int:
        return int(value * self.scale)

    # ----- what callers use -----------------------------------------------
    def user(self, text: str) -> Bubble:
        self.close_turn()
        return self._bubble("user", text)

    def navya(self, text: str, note: str = "",
              buttons: Sequence[tuple[str, Callable[[], None]]] = ()) -> Bubble:
        return self._bubble("navya", text, note, buttons)

    def begin_turn(self, banner: str) -> StepGroup:
        self.close_turn()
        self.group = StepGroup(self, banner)
        self.groups.append(self.group)
        self._follow()
        return self.group

    def activity(self, text: str, kind: str) -> None:
        shown = friendly(text, kind)
        if shown is None:
            return
        text = shown
        if self.group is None:
            self.begin_turn("Navya")
        assert self.group is not None
        self.group.add(text, kind)
        self.entries.append(("activity", MARKS.get(kind, "") + text))
        self._follow()

    def end_turn(self, state: str) -> None:
        if self.group is not None:
            self.group.finish(state)
            self.group = None

    def close_turn(self) -> None:
        if self.group is not None:
            self.end_turn("completed")

    def chips(self, items: Sequence[tuple[str, Callable[[], None]]]) -> list[ttk.Button]:
        row = tk.Frame(self.inner, bg=C["SURFACE"])
        row.pack(fill="x", padx=(self.px(56), self.px(18)), pady=(self.px(2), self.px(10)))
        buttons = []
        for label, command in items:
            button = ttk.Button(row, text=label, command=command)
            button.pack(side="left", padx=(0, self.px(6)), pady=self.px(2))
            buttons.append(button)
        return buttons

    def clear(self) -> None:
        self.close_turn()
        for child in self.inner.winfo_children():
            child.destroy()
        self.entries.clear()
        self.groups.clear()
        self.wrapped.clear()
        self.scroll_region()

    def get(self, *_index: Any) -> str:
        """All text shown, like a Text widget's get(): kept for callers that read the log."""

        return "\n".join(text for _, text in self.entries) + "\n"

    # ----- inside ----------------------------------------------------------
    def _bubble(self, role: str, text: str, note: str = "",
                buttons: Sequence[tuple[str, Callable[[], None]]] = ()) -> Bubble:
        bubble = Bubble(self, role, text, note, buttons)
        self.entries.append((role, text))
        self._rewrap(bubble.label)
        self._follow(force=True)
        return bubble

    def _wrap_width(self) -> int:
        return max(self.px(240), min(int(self._width * 0.68), self.px(760)))

    def _rewrap(self, label: tk.Label) -> None:
        try:
            label.configure(wraplength=self._wrap_width())
        except tk.TclError:
            pass

    def _resized(self, event: tk.Event[Any]) -> None:
        self._width = event.width
        self.canvas.itemconfigure(self._window, width=event.width)
        self.wrapped = [w for w in self.wrapped if w.winfo_exists()]
        for label in self.wrapped:
            self._rewrap(label)

    def scroll_region(self) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all") or (0, 0, 0, 0))

    def _follow(self, force: bool = False) -> None:
        """Keep the newest line in view, unless you scrolled up to read."""

        at_end = self.canvas.yview()[1] >= 0.98
        self.update_idletasks()
        self.scroll_region()
        if force or at_end:
            self.canvas.yview_moveto(1.0)
            # Wrapped labels settle a moment later; follow them to the end.
            self.after(60, self._to_end)

    def _to_end(self) -> None:
        self.scroll_region()
        self.canvas.yview_moveto(1.0)

    def _wheel(self, on: bool) -> None:
        if on:
            self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        else:
            self.canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, event: tk.Event[Any]) -> None:
        step = -1 if event.delta > 0 else 1
        if sys.platform == "darwin":
            step = -event.delta
        self.canvas.yview_scroll(step * 3, "units")
