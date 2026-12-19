"""Privacy zones: windows that are blacked out before any screen reading.

Password managers, banking pages, private browsing, anything listed in
NAVYA_PRIVATE_APPS, and the private apps you list in Settings (program names like
app.exe, or words in window titles) are covered in black before local OCR, saved
screenshots or cloud vision see the screen, and are never read or controlled.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from typing import Any

from navya.tools.desktop import WindowInfo

_PRIVATE_PROCESSES = frozenset({
    "1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe", "dashlane.exe",
    "lastpass.exe", "protonpass.exe", "enpass.exe", "nordpass.exe", "roboform.exe",
})
_PRIVATE_TITLES = re.compile(
    r"password|\bbank|netbanking|inprivate|incognito|private browsing|1password|bitwarden|"
    r"keepass|lastpass|dashlane|credential manager",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class PrivateWindow:
    window: WindowInfo
    rect: tuple[int, int, int, int]  # left, top, right, bottom in screen pixels


_USER_PRIVATE: list[str] = []  # from Settings (data/ui.json), set at start-up


def set_user_private(items: list[str]) -> None:
    """The private apps you listed in Settings: app.exe names or window-title words."""

    global _USER_PRIVATE
    cleaned: list[str] = []
    for item in items:
        word = " ".join(str(item).split()).casefold()
        if word and word not in cleaned:
            cleaned.append(word)
    _USER_PRIVATE = cleaned


def user_private() -> list[str]:
    return list(_USER_PRIVATE)


def _extra() -> tuple[set[str], list[str]]:
    items = [i.strip().casefold() for i in os.environ.get("NAVYA_PRIVATE_APPS", "").split(",") if i.strip()]
    items += _USER_PRIVATE
    return {i for i in items if i.endswith(".exe")}, [i for i in items if not i.endswith(".exe")]


def is_private(window: WindowInfo) -> bool:
    processes, words = _extra()
    process, title = window.process.casefold(), window.title.casefold()
    return (
        process in _PRIVATE_PROCESSES
        or process in processes
        or bool(_PRIVATE_TITLES.search(window.title))
        or any(word in title for word in words)
    )


def private_rects(
    windows: list[PrivateWindow], origin: tuple[int, int] = (0, 0)
) -> list[tuple[int, int, int, int]]:
    """Rectangles of private windows, relative to a captured area starting at ``origin``."""

    ox, oy = origin
    return [(r[0] - ox, r[1] - oy, r[2] - ox, r[3] - oy)
            for w in windows if is_private(w.window) for r in [w.rect]]


def redact(image: Any, rects: list[tuple[int, int, int, int]]) -> Any:
    """A copy of ``image`` with each rectangle filled black; records how many."""

    from PIL import ImageDraw

    covered = image.copy()
    draw = ImageDraw.Draw(covered)
    for rect in rects:
        draw.rectangle(rect, fill="black")
    covered.info["navya_hidden"] = len(rects)
    return covered


def visible_windows() -> list[PrivateWindow]:
    """On-screen top-level windows with their rectangles (Windows only)."""

    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    from navya.tools.desktop import _window_info

    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined,unused-ignore]
    dwm = ctypes.WinDLL("dwmapi")  # type: ignore[attr-defined,unused-ignore]
    found: list[PrivateWindow] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined,unused-ignore]
    def collect(hwnd: Any, _param: Any) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        cloaked = ctypes.c_int(0)
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        info = _window_info(int(hwnd or 0))
        if info.title:
            found.append(PrivateWindow(info, (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    user32.EnumWindows(collect, 0)
    return found


def capture_private_safe() -> Any:
    """Capture the primary screen with private windows blacked out."""

    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined,unused-ignore]
    except (AttributeError, OSError):
        pass
    import mss
    from PIL import Image

    factory = getattr(mss, "MSS", None) or mss.mss
    with factory() as session:
        monitor = session.monitors[1]
        from navya import capture_guard

        with capture_guard.hidden():  # never Navya's own overlays
            pixels = session.grab(monitor)
        image = Image.frombytes("RGB", pixels.size, pixels.rgb)
        origin = (int(monitor["left"]), int(monitor["top"]))
    return redact(image, private_rects(visible_windows(), origin))


def capture_rect_private_safe(rect: tuple[int, int, int, int]) -> Any:
    """Capture a screen rectangle with overlapping private windows blacked out."""

    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined,unused-ignore]
    except (AttributeError, OSError):
        pass
    from PIL import ImageGrab

    from navya import capture_guard

    with capture_guard.hidden():
        image = ImageGrab.grab(bbox=rect, all_screens=True)
    return redact(image, private_rects(visible_windows(), (rect[0], rect[1])))
