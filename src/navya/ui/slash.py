"""Slash commands: type / in the message box for a short menu of quick actions.

Arrow keys pick, Enter (or Tab) runs, Esc closes. Text that starts with / but matches no
command is sent as an ordinary request.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass

from navya.ui.palette import current as C

FONT = "Segoe UI"


@dataclass(frozen=True)
class Command:
    name: str
    description: str


COMMANDS = (
    Command("/undo", "Put back the files the last task changed"),
    Command("/recap", "What Navya did for you this week"),
    Command("/clipboard", "Show what you copied"),
    Command("/stop-watching", "Stop every “tell me when” watch"),
    Command("/new", "Start a new conversation"),
    Command("/theme", "Switch between dark and light"),
    Command("/settings", "Open Settings"),
    Command("/welcome", "Show the welcome again"),
    Command("/quickbar", "Open the quick bar"),
)


def matching(text: str) -> list[Command]:
    """Commands that start with what you typed (only a single word starting with /)."""

    typed = text.strip()
    if not typed.startswith("/") or any(ch.isspace() for ch in typed):
        return []
    return [c for c in COMMANDS if c.name.startswith(typed.casefold())]


class SlashMenu:
    def __init__(self, master: tk.Misc, anchor: tk.Widget, scale: float = 1.0) -> None:
        self.anchor, self.scale = anchor, scale
        self.frame = tk.Frame(master, bg=C["CARD"], highlightthickness=1,
                              highlightbackground=C["ACCENT"])
        self.list = tk.Listbox(self.frame, activestyle="none", bd=0, highlightthickness=0,
                               bg=C["CARD"], fg=C["TEXT"], selectbackground=C["ACCENT"],
                               selectforeground="#ffffff", font=(FONT, 11), height=1)
        self.list.pack(fill="both", expand=True, padx=4, pady=4)
        self.shown: list[Command] = []
        self.visible = False
        self.on_pick: Callable[[str], None] = lambda _name: None
        self.list.bind("<ButtonRelease-1>", lambda _e: self._pick_clicked())

    def update(self, text: str) -> None:
        found = matching(text)
        if not found:
            self.hide()
            return
        previous = self.selected()
        self.shown = found
        self.list.configure(bg=C["CARD"], fg=C["TEXT"], selectbackground=C["ACCENT"],
                            height=len(found))
        self.frame.configure(bg=C["CARD"], highlightbackground=C["ACCENT"])
        self.list.delete(0, "end")
        for command in found:
            self.list.insert("end", self._row(command))
        names = [c.name for c in found]
        self._select(names.index(previous) if previous in names else 0)
        if not self.visible:
            self.frame.place(in_=self.anchor, x=0, y=-int(6 * self.scale), anchor="sw",
                             relwidth=1.0)
            self.frame.lift()
            self.visible = True

    def _row(self, command: Command) -> str:
        """Name and description in two columns, padded by measured width (the font is
        proportional, so counting characters would leave the descriptions ragged)."""

        from tkinter import font as tkfont

        measure = tkfont.Font(font=self.list.cget("font")).measure
        column = max(measure(c.name) for c in COMMANDS) + measure("        ")
        name = f"  {command.name}"
        while measure(name) < column:
            name += " "
        return name + command.description

    def hide(self) -> None:
        if self.visible:
            self.frame.place_forget()
            self.visible = False

    def selected(self) -> str:
        if not self.visible or not self.shown:
            return ""
        chosen = self.list.curselection()
        return self.shown[chosen[0] if chosen else 0].name

    def move(self, step: int) -> None:
        if not self.visible or not self.shown:
            return
        chosen = self.list.curselection()
        index = (chosen[0] if chosen else 0) + step
        self._select(max(0, min(len(self.shown) - 1, index)))

    def _select(self, index: int) -> None:
        self.list.selection_clear(0, "end")
        self.list.selection_set(index)
        self.list.see(index)

    def _pick_clicked(self) -> None:
        name = self.selected()
        if name:
            self.on_pick(name)
