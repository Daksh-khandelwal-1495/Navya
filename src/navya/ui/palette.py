"""Colours and the dark title bar shared by Navya's windows."""

from __future__ import annotations

import sys
import tkinter as tk

BG, SURFACE, CARD, TEXT, MUTED = "#1c1c1c", "#232323", "#2b2b2b", "#f3f3f3", "#9d9d9d"
ACCENT, OK, WARN, BAD = "#57c8ff", "#6ccb5f", "#fce100", "#ff99a4"


def dark_title_bar(window: tk.Misc) -> None:
    """Ask Windows for a dark title bar; harmless elsewhere."""

    if sys.platform != "win32":
        return
    import ctypes

    window.update_idletasks()
    hwnd = ctypes.windll.user32.GetParent(window.winfo_id())  # type: ignore[attr-defined,unused-ignore]
    value = ctypes.c_int(1)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(  # type: ignore[attr-defined,unused-ignore]
        hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
    )
