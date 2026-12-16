"""One global shortcut (default Ctrl+Alt+N) that summons Navya.

Uses Windows RegisterHotKey, which reports only that exact key combination; it
does not see any other keystrokes.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT}
_KEYS = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
    "SPACE": 0x20,
    **{f"F{n}": 0x6F + n for n in range(1, 13)},
}


def parse_hotkey(text: str) -> tuple[int, int]:
    """'ctrl+alt+n' -> (modifier flags, virtual key). Needs at least one modifier."""

    parts = [p.strip() for p in text.split("+")]
    *mods, key = parts
    if not mods or not key:
        raise ValueError("A shortcut needs a modifier and a key, e.g. ctrl+alt+n.")
    flags = MOD_NOREPEAT
    for mod in mods:
        if mod.lower() not in _MODS:
            raise ValueError(f"Unsupported modifier {mod!r}; use ctrl, alt or shift.")
        flags |= _MODS[mod.lower()]
    if key.upper() not in _KEYS:
        raise ValueError(f"Unsupported key {key!r}.")
    return flags, _KEYS[key.upper()]


class HotkeyListener:
    """Calls ``callback`` on a background thread whenever the shortcut is pressed."""

    def __init__(self, text: str, callback: Callable[[], None]) -> None:
        self.flags, self.key = parse_hotkey(text)
        self.callback = callback
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._registered = threading.Event()
        self._ok = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """Register the shortcut; False if another program already uses it."""

        if sys.platform != "win32":
            return False
        self._thread = threading.Thread(target=self._loop, name="navya-hotkey", daemon=True)
        self._thread.start()
        self._registered.wait(5)
        return self._ok

    def _loop(self) -> None:
        user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined,unused-ignore]
        kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined,unused-ignore]
        self._thread_id = kernel32.GetCurrentThreadId()
        self._ok = bool(user32.RegisterHotKey(None, 1, self.flags, self.key))
        self._registered.set()
        if not self._ok:
            return
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == WM_HOTKEY:
                    self.callback()
        finally:
            user32.UnregisterHotKey(None, 1)

    def _post(self, message: int) -> None:
        if self._thread_id:
            ctypes.WinDLL("user32").PostThreadMessageW(self._thread_id, message, 1, 0)  # type: ignore[attr-defined,unused-ignore]

    def simulate_press(self) -> None:
        """Deliver a press as Windows would (used by tests)."""

        self._post(WM_HOTKEY)

    def stop(self) -> None:
        self._post(WM_QUIT)
        if self._thread is not None:
            self._thread.join(3)
