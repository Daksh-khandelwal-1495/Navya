"""Colours and the dark title bar shared by Navya's windows."""

from __future__ import annotations

import sys
import tkinter as tk

BG, SURFACE, CARD, TEXT, MUTED = "#1c1c1c", "#232323", "#2b2b2b", "#f3f3f3", "#9d9d9d"
ACCENT, OK, WARN, BAD = "#57c8ff", "#6ccb5f", "#fce100", "#ff99a4"

# Every role has one colour per theme, so a window can swap them in place.
THEMES: dict[str, dict[str, str]] = {
    "dark": {"BG": BG, "SURFACE": SURFACE, "CARD": CARD, "TEXT": TEXT, "MUTED": MUTED,
             "ACCENT": ACCENT, "OK": OK, "WARN": WARN, "BAD": BAD, "USER_BG": "#0f6cbd",
             "GROUP_BG": "#262626", "AVATAR_FG": "#06263a", "BADGE_BG": "#2c2c2c"},
    "light": {"BG": "#f3f3f3", "SURFACE": "#fafafa", "CARD": "#ffffff", "TEXT": "#1b1b1b",
              "MUTED": "#5f5f5f", "ACCENT": "#005fb8", "OK": "#0f7b0f", "WARN": "#9d5d00",
              "BAD": "#c42b1c", "USER_BG": "#0f6cbe", "GROUP_BG": "#eef1f5",
              "AVATAR_FG": "#fffffe", "BADGE_BG": "#e6e6e6"},
}
current: dict[str, str] = dict(THEMES["dark"])  # the live colours; set_theme() swaps them


def set_theme(name: str) -> None:
    current.clear()
    current.update(THEMES[name])


def recolour(widget: tk.Misc, mapping: dict[str, str]) -> None:
    """Swap colours on every classic Tk widget below ``widget`` (ttk follows its theme)."""

    for option in ("bg", "fg", "insertbackground", "highlightbackground", "highlightcolor",
                   "activebackground", "selectbackground"):
        try:
            value = str(widget.cget(option)).lower()
        except (tk.TclError, AttributeError):
            continue
        if value in mapping:
            try:
                widget.configure(**{option: mapping[value]})
            except tk.TclError:
                pass
    for child in widget.winfo_children():
        recolour(child, mapping)


def dark_title_bar(window: tk.Misc, dark: bool = True) -> None:
    """Ask Windows for a dark (or light) title bar; harmless elsewhere."""

    if sys.platform != "win32":
        return
    import ctypes

    window.update_idletasks()
    hwnd = ctypes.windll.user32.GetParent(window.winfo_id())  # type: ignore[attr-defined,unused-ignore]
    value = ctypes.c_int(1 if dark else 0)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(  # type: ignore[attr-defined,unused-ignore]
        hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
    )
