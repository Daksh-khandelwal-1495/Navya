"""A Navya icon in the Windows notification area (system tray).

Left-click opens the window; right-click shows a small menu. The icon lives on its own
thread with a hidden message window (pywin32), and only reports the chosen action back,
so the Tk window handles everything on its own thread.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

MENU: list[tuple[str | None, str | None]] = [
    ("Open Navya", "open"),
    ("Quick bar", "quickbar"),
    ("Stop the current task", "stop"),
    ("Settings", "settings"),
    (None, None),  # separator
    ("Quit Navya", "quit"),
]
_FIRST_ID = 1000
_CLASS = "NavyaTrayWindow"
_BALLOON_CLICK = 0x0405  # NIN_BALLOONUSERCLICK: someone clicked the notification


def _win32gui() -> Any:
    import win32gui  # type: ignore[import-untyped]

    return win32gui


class TrayIcon:
    def __init__(self, on_action: Callable[[str], None], icon: Path, tip: str = "Navya") -> None:
        self.on_action, self.icon, self.tip = on_action, icon, tip
        self.hwnd = 0
        self._icon_handle: Any = 0
        self._tray_message = 0
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._ok = False

    def start(self) -> bool:
        """Show the icon; False where there is no tray (not Windows, no pywin32)."""

        if sys.platform != "win32":
            return False
        try:
            import win32gui  # type: ignore[import-untyped]  # noqa: F401
        except ImportError:
            return False
        self._thread = threading.Thread(target=self._run, name="navya-tray", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        return self._ok

    def notify(self, title: str, text: str) -> bool:
        """A Windows notification from the tray icon; clicking it opens Navya."""

        if not self.hwnd:
            return False
        gui = _win32gui()
        flags = gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP | gui.NIF_INFO
        try:
            gui.Shell_NotifyIcon(gui.NIM_MODIFY, (
                self.hwnd, 0, flags, self._tray_message, self._icon_handle, self.tip,
                text[:250], 10_000, title[:60], 0x01,  # NIIF_INFO
            ))
        except Exception:  # noqa: BLE001 - notifications are a nicety
            return False
        return True

    def stop(self) -> None:
        if self.hwnd:
            import win32con  # type: ignore[import-untyped]
            import win32gui

            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:  # noqa: BLE001, S110 - already gone
                pass
        if self._thread is not None:
            self._thread.join(2)

    # ----- tray thread ----------------------------------------------------
    def _run(self) -> None:
        import win32api  # type: ignore[import-untyped]
        import win32con
        import win32gui

        tray_message = win32con.WM_USER + 20
        try:
            window_class = win32gui.WNDCLASS()
            window_class.hInstance = instance = win32api.GetModuleHandle(None)
            window_class.lpszClassName = _CLASS
            window_class.lpfnWndProc = {
                tray_message: self._on_tray,
                win32con.WM_COMMAND: self._on_command,
                win32con.WM_CLOSE: self._on_close,
                win32con.WM_DESTROY: self._on_destroy,
            }
            try:
                win32gui.RegisterClass(window_class)
            except win32gui.error:
                pass  # registered by an earlier icon in this process
            self.hwnd = win32gui.CreateWindow(_CLASS, "Navya tray", 0, 0, 0, 0, 0, 0, 0,
                                              instance, None)
            try:
                handle = win32gui.LoadImage(instance, str(self.icon), win32con.IMAGE_ICON, 0, 0,
                                            win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
            except win32gui.error:
                handle = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
            self._icon_handle, self._tray_message = handle, tray_message
            flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD,
                                      (self.hwnd, 0, flags, tray_message, handle, self.tip))
            self._ok = True
        except Exception:  # noqa: BLE001 - no tray is not fatal
            self._ok = False
            self._ready.set()
            return
        self._ready.set()
        win32gui.PumpMessages()

    def _on_tray(self, hwnd: int, _msg: int, _wparam: int, lparam: int) -> bool:
        import win32con

        if lparam in (win32con.WM_LBUTTONUP, _BALLOON_CLICK):
            self.on_action("open")
        elif lparam == win32con.WM_RBUTTONUP:
            self._show_menu(hwnd)
        return True

    def _show_menu(self, hwnd: int) -> None:
        import win32con
        import win32gui

        menu = win32gui.CreatePopupMenu()
        for index, (label, _action) in enumerate(MENU):
            if label is None:
                win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            else:
                win32gui.AppendMenu(menu, win32con.MF_STRING, _FIRST_ID + index, label)
        x, y = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(hwnd)  # so the menu closes when you click elsewhere
        win32gui.TrackPopupMenu(menu, win32con.TPM_LEFTALIGN | win32con.TPM_BOTTOMALIGN,
                                x, y, 0, hwnd, None)
        win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)

    def _on_command(self, _hwnd: int, _msg: int, wparam: int, _lparam: int) -> bool:
        index = (wparam & 0xFFFF) - _FIRST_ID
        if 0 <= index < len(MENU) and MENU[index][1]:
            self.on_action(str(MENU[index][1]))
        return True

    def _on_close(self, hwnd: int, *_args: Any) -> bool:
        import win32gui

        win32gui.DestroyWindow(hwnd)
        return True

    def _on_destroy(self, hwnd: int, *_args: Any) -> bool:
        import win32gui

        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 0))
        except Exception:  # noqa: BLE001, S110 - already removed
            pass
        self.hwnd = 0
        win32gui.PostQuitMessage(0)
        return True
