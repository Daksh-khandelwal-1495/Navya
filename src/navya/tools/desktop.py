"""Allowlisted Windows desktop adapter: app launch, UIA inspection, limited input."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import gc
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol, cast, get_args

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

DEFAULT_APP_ALLOWLIST: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
}
# Processes allowed to own each app's window; a title alone proves nothing.
APP_PROCESSES: dict[str, frozenset[str]] = {
    "notepad": frozenset({"notepad.exe"}),
    "calculator": frozenset({"calculatorapp.exe", "applicationframehost.exe", "calc.exe"}),
    "paint": frozenset({"mspaint.exe"}),
}
# Programs that can run commands, change the system or reach everything: Navya never
# controls them, whether through a skill or a per-task grant.
FORBIDDEN_PROCESSES = frozenset({
    "cmd.exe", "powershell.exe", "pwsh.exe", "wscript.exe", "cscript.exe", "mshta.exe",
    "regedit.exe", "rundll32.exe", "msiexec.exe", "explorer.exe", "taskmgr.exe", "mmc.exe",
    "conhost.exe", "windowsterminal.exe", "openconsole.exe", "wt.exe", "bash.exe", "wsl.exe",
    "python.exe", "pythonw.exe", "node.exe", "control.exe", "systemsettings.exe",
    "whatsapp.root.exe", "whatsapp.exe", "regsvr32.exe", "schtasks.exe", "sc.exe",
    "navya.exe", "ollama.exe", "claude.exe",
})
# Chat and mail apps send what is typed when Enter is pressed. Sending goes through the
# messaging tools (exact-text approval, "send it"); desktop input never drives these apps.
MESSAGING_PROCESSES = frozenset({
    "ms-teams.exe", "teams.exe", "slack.exe", "discord.exe", "telegram.exe", "signal.exe",
    "messenger.exe", "skype.exe", "zoom.exe", "olk.exe", "outlook.exe", "hxoutlook.exe",
    "thunderbird.exe", "element.exe", "wechat.exe", "line.exe", "viber.exe",
})
# Keys and shortcuts Navya may press: editing and navigation only. Never the Windows key,
# Alt+Tab/Alt+F4 (other windows), Ctrl+Alt combinations, or the clipboard (Ctrl+C/V/X).
KEY_SEQUENCES: dict[str, str] = {
    "Enter": "{ENTER}", "Tab": "{TAB}", "Shift+Tab": "+{TAB}", "Escape": "{ESC}",
    "Space": "{SPACE}", "Backspace": "{BACKSPACE}", "Delete": "{DELETE}",
    "Up": "{UP}", "Down": "{DOWN}", "Left": "{LEFT}", "Right": "{RIGHT}",
    "Home": "{HOME}", "End": "{END}", "PageUp": "{PGUP}", "PageDown": "{PGDN}",
    "F2": "{F2}", "F5": "{F5}",
    "Ctrl+A": "^a", "Ctrl+Z": "^z", "Ctrl+Y": "^y", "Ctrl+S": "^s", "Ctrl+Shift+S": "^+s",
    "Ctrl+F": "^f", "Ctrl+N": "^n", "Ctrl+T": "^t", "Ctrl+W": "^w", "Ctrl+B": "^b",
    "Ctrl+I": "^i", "Ctrl+U": "^u", "Ctrl+Home": "^{HOME}", "Ctrl+End": "^{END}",
    "Ctrl+Enter": "^{ENTER}", "Ctrl+Plus": "^{ADD}", "Ctrl+Minus": "^{SUBTRACT}",
}
AllowedKey = Literal[
    "Enter", "Tab", "Shift+Tab", "Escape", "Space", "Backspace", "Delete", "Up", "Down", "Left",
    "Right", "Home", "End", "PageUp", "PageDown", "F2", "F5", "Ctrl+A", "Ctrl+Z", "Ctrl+Y",
    "Ctrl+S", "Ctrl+Shift+S", "Ctrl+F", "Ctrl+N", "Ctrl+T", "Ctrl+W", "Ctrl+B", "Ctrl+I", "Ctrl+U",
    "Ctrl+Home", "Ctrl+End", "Ctrl+Enter", "Ctrl+Plus", "Ctrl+Minus",
]
# Your everyday browser holds logged-in sessions; Navya reads the web with its own browser.
BROWSER_PROCESSES = frozenset({
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe",
    "iexplore.exe", "arc.exe",
})
_SHARED_HOST = "applicationframehost.exe"  # hosts every UWP app, so title must be exact
# Keypad characters and the button names Windows apps use for them.
KEYPAD: dict[str, str] = {
    **dict(zip("0123456789", ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven",
                             "Eight", "Nine"), strict=True)),
    "+": "Plus", "-": "Minus", "*": "Multiply by", "x": "Multiply by", "×": "Multiply by",
    "/": "Divide by", "÷": "Divide by", "=": "Equals", ".": "Decimal separator",
}
_CREDENTIAL_WORDS = re.compile(r"pass(word|phrase)?|pin\b|secret|token|credential|cvv|ssn", re.IGNORECASE)


_GLIDE = {"seconds": 0.25}  # how long Navya's pointer takes to reach a target


def set_pointer_speed(seconds: float) -> None:
    _GLIDE["seconds"] = max(0.0, min(seconds, 2.0))


def glide_path(start: tuple[int, int], end: tuple[int, int], seconds: float,
               fps: int = 60) -> list[tuple[int, int]]:
    """Points for a smooth (ease-out) move from start to end; just the end when instant."""

    frames = int(seconds * fps)
    if frames <= 1:
        return [end]
    path = []
    for n in range(1, frames + 1):
        t = 1 - (1 - n / frames) ** 3
        path.append((round(start[0] + (end[0] - start[0]) * t),
                     round(start[1] + (end[1] - start[1]) * t)))
    return path


def _glide_to(x: int, y: int) -> None:
    """Move the real pointer visibly to (x, y) so you can follow and steer."""

    seconds = _GLIDE["seconds"]
    if seconds <= 0 or sys.platform != "win32":
        return
    point = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(point))  # type: ignore[attr-defined,unused-ignore]
    for px, py in glide_path((point.x, point.y), (x, y), seconds):
        ctypes.windll.user32.SetCursorPos(px, py)  # type: ignore[attr-defined,unused-ignore]
        time.sleep(1 / 60)


def _wait_for_click(rect: tuple[int, int, int, int], timeout: float) -> bool:
    from navya.takeover import wait_for_click

    return wait_for_click(rect, timeout)


class DesktopAccessError(ValueError):
    """Raised when a desktop operation falls outside the allowlisted contract."""


@dataclass(frozen=True, slots=True)
class _Grant:
    name: str
    launch: str
    processes: frozenset[str]
    allow_input: bool


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """A top-level window and the executable that owns it."""

    handle: int
    title: str
    process: str


class DesktopBackend(Protocol):
    """OS-specific operations, replaceable by a fake in tests."""

    def launch(self, executable: str) -> None: ...
    def windows(self) -> list[WindowInfo]: ...
    def foreground(self) -> WindowInfo | None: ...
    def focus(self, handle: int) -> None: ...
    def list_controls(self, handle: int) -> list[dict[str, str]]: ...
    def click(self, handle: int, control_name: str) -> None: ...
    def type_text(self, handle: int, control_name: str, text: str) -> None: ...
    def pointer_element(self) -> dict[str, Any] | None: ...
    def find_text(self, handle: int, text: str) -> tuple[str, tuple[int, int, int, int]] | None: ...
    def highlight(self, rect: tuple[int, int, int, int]) -> None: ...
    def click_point(self, x: int, y: int) -> None: ...
    def capture_window(self, handle: int) -> tuple[Any, tuple[int, int, int, int]]: ...
    def close_window(self, handle: int) -> None: ...
    def press_keys(self, handle: int, keys: list[str]) -> None: ...
    def scroll(self, handle: int, direction: str, amount: int) -> None: ...


def escape_keys(text: str) -> str:
    """Make text literal for pywinauto so it cannot send hotkeys like Win+R."""

    return "".join(f"{{{char}}}" if char in "+^%~(){}" else char for char in text)


# Process id -> a click's accessibility call still stuck behind a modal dialog that app opened.
# Until it finishes, that app answers no accessibility requests, so Navya lists windows with
# Win32 and reads/clicks that app by local screen text (OCR) instead.
_BUSY_APPS: dict[int, Future[Any]] = {}


class _StillBusy:
    def __init__(self, future: Future[Any]) -> None:
        self.future = future


def _window_pid(handle: int) -> int:
    import ctypes
    from ctypes import wintypes

    pid = wintypes.DWORD()
    ctypes.WinDLL("user32").GetWindowThreadProcessId(  # type: ignore[attr-defined,unused-ignore]
        wintypes.HWND(handle), ctypes.byref(pid)
    )
    return int(pid.value)


def _win32_windows() -> list[WindowInfo]:
    """Visible top-level windows, without any accessibility call."""

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined,unused-ignore]
    dwmapi = ctypes.WinDLL("dwmapi")  # type: ignore[attr-defined,unused-ignore]
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined,unused-ignore]
    def collect(hwnd: Any, _lparam: Any) -> bool:
        cloaked = wintypes.DWORD()
        dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        # Same set the accessibility tree lists (tool and untitled windows included), so
        # before/after comparisons stay consistent when Navya switches between the two.
        if user32.IsWindowVisible(hwnd) and not cloaked.value:
            found.append(int(hwnd))
        return True

    user32.EnumWindows(collect, 0)
    return [_window_info(h) for h in found]


def _win32_owned_dialogs() -> list[WindowInfo]:
    """Visible, titled windows that belong to another window (message boxes, Save As).

    The accessibility tree lists these under their owner, not as top-level windows.
    """

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined,unused-ignore]
    user32.GetWindow.restype = wintypes.HWND
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined,unused-ignore]
    def collect(hwnd: Any, _lparam: Any) -> bool:
        if (user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd)
                and user32.GetWindow(hwnd, 4)):  # GW_OWNER
            found.append(int(hwnd))
        return True

    user32.EnumWindows(collect, 0)
    return [_window_info(h) for h in found]


def _win32_rect(handle: int) -> tuple[int, int, int, int]:
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    ctypes.WinDLL("user32").GetWindowRect(  # type: ignore[attr-defined,unused-ignore]
        wintypes.HWND(handle), ctypes.byref(rect)
    )
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


def _screen_text_controls(rect: tuple[int, int, int, int]) -> list[dict[str, str]]:
    """A window's visible text as pseudo-controls (local OCR, private windows blacked out)."""

    from navya.privacy import capture_rect_private_safe
    from navya.tools.ocr import windows_ocr_lines

    lines = windows_ocr_lines(capture_rect_private_safe(rect))
    return [{"name": line.text, "control_type": "Text (screen)"} for line in lines if line.text.strip()]


def _window_info(handle: int) -> WindowInfo:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined,unused-ignore]
    kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined,unused-ignore]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    hwnd = wintypes.HWND(handle)
    title = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, title, 512)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    name = ""
    process = kernel32.OpenProcess(0x1000, False, pid.value)  # query limited information
    if process:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size)):
            name = buffer.value.rsplit("\\", 1)[-1]
        kernel32.CloseHandle(process)
    return WindowInfo(handle, title.value, name)


def windows_is_admin() -> bool:
    """Whether the current process is elevated."""

    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined,unused-ignore]


_UIA_EXECUTOR: ThreadPoolExecutor | None = None
_UIA_TIMEOUT = 20.0  # seconds; an app that stops responding must not freeze Navya
# A click whose app is still busy after this long was delivered: usually the app is showing a
# modal dialog, and UI Automation's "invoke" only returns once that dialog closes.
_UIA_BUSY_AFTER = 2.0
# Fewer named controls than this and Navya also reads the window's screen text.
_SPARSE_CONTROLS = 3
_WINDOW_CHROME = {"system", "system menu bar", "application", "minimize", "maximize", "restore",
                  "close", "title bar", "title"}
# Seconds between keystrokes. pywinauto's default (0.01) garbled 3 of 9 phrases in Windows 11
# Notepad ("abc def ghi" -> "abc eef iii"); 0.02 and up typed 9 of 9 exactly.
_TYPE_PAUSE = 0.03


def _uia_executor() -> ThreadPoolExecutor:
    """Single persistent thread for pywinauto UIA COM calls (STA-safe across tools)."""

    global _UIA_EXECUTOR
    if _UIA_EXECUTOR is None:
        _UIA_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="navya-uia")
    return _UIA_EXECUTOR


class PywinautoBackend:
    """Real backend using subprocess (no shell) and Windows UI Automation."""

    @staticmethod
    def _uia_call(fn: Callable[[], Any], busy_ok_after: float | None = None) -> Any:
        def run() -> Any:
            try:
                return fn()
            finally:
                # Release UIA COM wrappers on the same STA thread that created them.
                gc.collect()

        global _UIA_EXECUTOR
        future = _uia_executor().submit(run)
        try:
            return future.result(timeout=busy_ok_after if busy_ok_after is not None else _UIA_TIMEOUT)
        except FutureTimeout as exc:
            # Abandon the stuck thread; later calls get a fresh one instead of queueing forever.
            stuck, _UIA_EXECUTOR = _UIA_EXECUTOR, None
            if stuck is not None:
                stuck.shutdown(wait=False, cancel_futures=True)
            if busy_ok_after is not None:
                return _StillBusy(future)  # delivered; the app is busy (e.g. showing a dialog)
            raise DesktopAccessError(
                "The app stopped responding to accessibility requests; try again or restart it."
            ) from exc

    def launch(self, executable: str) -> None:
        if executable.startswith("shell:AppsFolder\\"):
            # Store apps start through their app id; still an argument list, no shell.
            subprocess.Popen(["explorer.exe", executable], shell=False)
        else:
            subprocess.Popen([executable], shell=False)

    @staticmethod
    def _busy(handle: int) -> bool:
        for pid, stuck in list(_BUSY_APPS.items()):
            if stuck.done():
                del _BUSY_APPS[pid]
        return _window_pid(handle) in _BUSY_APPS

    def _refuse_if_busy(self, handle: int) -> None:
        if self._busy(handle):
            raise DesktopAccessError(
                "That app is showing a dialog and answers no accessibility requests until it "
                "closes. Read it with desktop.read_window and press its buttons with "
                "desktop.click_text."
            )

    def windows(self) -> list[WindowInfo]:
        if any(not stuck.done() for stuck in _BUSY_APPS.values()):
            return _win32_windows()

        def run() -> list[WindowInfo]:
            from pywinauto import Desktop  # type: ignore[import-untyped]

            return [_window_info(int(w.handle)) for w in Desktop(backend="uia").windows() if w.handle]

        listed = cast(list[WindowInfo], self._uia_call(run))
        handles = {w.handle for w in listed}
        return listed + [w for w in _win32_owned_dialogs() if w.handle not in handles]

    def foreground(self) -> WindowInfo | None:
        if sys.platform != "win32":
            return None
        import ctypes

        handle = ctypes.windll.user32.GetForegroundWindow()  # type: ignore[attr-defined,unused-ignore]
        return _window_info(int(handle)) if handle else None

    def focus(self, handle: int) -> None:
        if self._busy(handle):
            import ctypes

            ctypes.windll.user32.SetForegroundWindow(handle)  # type: ignore[attr-defined,unused-ignore]
            time.sleep(0.3)
            return
        self._uia_call(lambda: self._window(handle).wrapper_object().set_focus())
        time.sleep(0.3)  # let Windows finish switching before the foreground check

    def _window(self, handle: int) -> Any:
        from pywinauto import Desktop

        return Desktop(backend="uia").window(handle=handle)

    def _control(self, handle: int, name: str, visible_only: bool = False) -> Any:
        win = self._window(handle)
        matches = [d for d in win.wrapper_object().descendants() if d.element_info.name == name]
        if not matches:
            return win.child_window(title=name, found_index=0).wrapper_object()
        shown = next((d for d in matches if d.element_info.visible), None)
        if shown is None and visible_only:
            # Never act on something the user cannot see (hover-only buttons, closed menus).
            raise DesktopAccessError(
                f"{name!r} exists but is not visible right now (it may appear only on hover or "
                "inside a closed menu). Open its menu first, or use desktop.click_text."
            )
        return matches[0] if shown is None else shown

    def list_controls(self, handle: int) -> list[dict[str, str]]:
        if self._busy(handle):
            return _screen_text_controls(_win32_rect(handle))

        def run() -> list[dict[str, str]]:
            controls: list[dict[str, str]] = []
            for item in self._window(handle).wrapper_object().descendants()[:200]:
                info = item.element_info
                if info.name:
                    controls.append({"name": str(info.name), "control_type": str(info.control_type)})
            return controls

        return cast(list[dict[str, str]], self._uia_call(run))

    def click(self, handle: int, control_name: str) -> None:
        self._refuse_if_busy(handle)

        def run() -> None:
            target = self._control(handle, control_name, visible_only=True)
            try:
                box = target.rectangle()
                _glide_to((box.left + box.right) // 2, (box.top + box.bottom) // 2)
            except Exception:  # noqa: BLE001, S110 - the glide is only for show
                pass
            try:
                # UI Automation "invoke" presses the control directly, so it cannot land
                # on the wrong spot while a window is still moving or restoring.
                target.invoke()
            except Exception:  # noqa: BLE001 - controls without the invoke pattern get a real click.
                target.click_input()

        outcome = self._uia_call(run, busy_ok_after=_UIA_BUSY_AFTER)
        if isinstance(outcome, _StillBusy):
            _BUSY_APPS[_window_pid(handle)] = outcome.future

    def pointer_element(self) -> dict[str, Any] | None:
        from navya import capture_guard

        try:
            with capture_guard.hidden():  # the overlay must not be what is "under the pointer"
                return cast(dict[str, Any] | None, self._uia_call(_pywinauto_pointer_element))
        except Exception:  # noqa: BLE001 - nothing readable under the pointer
            return None

    def element_at(self, x: int, y: int) -> dict[str, Any] | None:
        """The control at a screen point, its window, and whether it is a password field."""

        from navya import capture_guard

        try:
            with capture_guard.hidden():
                return cast(dict[str, Any] | None, self._uia_call(lambda: _pywinauto_element_at(x, y)))
        except Exception:  # noqa: BLE001 - nothing readable there
            return None

    def focused_element(self) -> dict[str, Any] | None:
        """The control with keyboard focus, its window, and whether it is a password field."""

        try:
            return cast(dict[str, Any] | None, self._uia_call(_pywinauto_focused_element))
        except Exception:  # noqa: BLE001 - nothing focused or readable
            return None

    def ocr_at(self, handle: int, x: int, y: int) -> str | None:
        """Visible OCR label at screen point ``(x, y)`` inside a non-private window."""

        from navya.privacy import capture_rect_private_safe, is_private
        from navya.tools.ocr import windows_ocr_words

        try:
            if is_private(_window_info(handle)):
                return None
            bounds = _win32_rect(handle)
            if not (bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]):
                return None
            shot = capture_rect_private_safe(bounds)
            return _ocr_word_at(windows_ocr_words(shot), x - bounds[0], y - bounds[1])
        except Exception:  # noqa: BLE001 - OCR unavailable or window closed
            return None

    def find_text(self, handle: int, text: str) -> tuple[str, tuple[int, int, int, int]] | None:
        if self._busy(handle):
            from types import SimpleNamespace

            left, top, right, bottom = _win32_rect(handle)
            box = SimpleNamespace(left=left, top=top, right=right, bottom=bottom)
            return _find_text_on_screen(box, text)
        return cast(
            tuple[str, tuple[int, int, int, int]] | None,
            self._uia_call(
                lambda: _find_text_on_screen(self._window(handle).wrapper_object().rectangle(), text)
            ),
        )

    def highlight(self, rect: tuple[int, int, int, int]) -> None:
        _highlight_rect(rect)

    def control_rect(self, handle: int, control_name: str | None) -> tuple[int, int, int, int] | None:
        """Screen rectangle of a control (or of the window when no name is given)."""

        def run() -> tuple[int, int, int, int] | None:
            target = self._window(handle) if not control_name else self._control(
                handle, control_name, visible_only=True)
            rect = target.rectangle()
            return (rect.left, rect.top, rect.right, rect.bottom)

        try:
            outcome = self._uia_call(run)
        except Exception:  # noqa: BLE001 - display only
            return None
        return outcome if isinstance(outcome, tuple) else None

    def click_point(self, x: int, y: int) -> None:
        from pywinauto import mouse

        _glide_to(x, y)
        mouse.click(coords=(x, y))

    def press_keys(self, handle: int, keys: list[str]) -> None:
        from pywinauto import keyboard

        # Keys go to the front window, which the service has just checked is the approved one.
        for key in keys:
            keyboard.send_keys(KEY_SEQUENCES[key], pause=_TYPE_PAUSE, vk_packet=False)

    def scroll(self, handle: int, direction: str, amount: int) -> None:
        from pywinauto import mouse

        left, top, right, bottom = _win32_rect(handle)
        middle = ((left + right) // 2, (top + bottom) // 2)
        if direction in {"up", "down"}:
            mouse.scroll(coords=middle, wheel_dist=amount if direction == "up" else -amount)
        else:
            from pywinauto import keyboard

            mouse.move(coords=middle)
            key = "LEFT" if direction == "left" else "RIGHT"
            keyboard.send_keys(f"{{{key} {amount}}}")

    def capture_window(self, handle: int) -> tuple[Any, tuple[int, int, int, int]]:
        from navya.privacy import capture_rect_private_safe

        if self._busy(handle):
            bounds = _win32_rect(handle)
            return capture_rect_private_safe(bounds), bounds
        rect = self._uia_call(lambda: self._window(handle).wrapper_object().rectangle())
        bounds = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        return capture_rect_private_safe(bounds), bounds

    def close_window(self, handle: int) -> None:
        self._refuse_if_busy(handle)
        self._uia_call(lambda: self._window(handle).wrapper_object().close())

    def screen_text(self, handle: int) -> list[str]:
        """The window's visible text lines (local OCR, private windows blacked out)."""

        return [c["name"] for c in _screen_text_controls(_win32_rect(handle))]

    def read_text(self, handle: int, control_name: str) -> str | None:
        """Current text of a field (UIA Value, then Text pattern); None if unreadable."""

        if self._busy(handle):
            return None
        def run() -> str | None:
            target = self._control(handle, control_name)
            readers = (lambda: target.iface_value.CurrentValue,
                       lambda: target.iface_text.DocumentRange.GetText(-1))
            for read in readers:
                try:
                    return str(read())
                except Exception:  # noqa: BLE001, S112 - try the next pattern
                    continue
            return None

        return cast(str | None, self._uia_call(run))

    def type_text(self, handle: int, control_name: str, text: str) -> None:
        self._refuse_if_busy(handle)

        def run() -> None:
            target = self._control(handle, control_name, visible_only=True)
            if target.element_info.element.CurrentIsPassword:
                raise DesktopAccessError("Refusing to type into a password field.")
            target.set_focus()
            target.type_keys(
                escape_keys(text), with_spaces=True, with_tabs=True, with_newlines=True,
                pause=_TYPE_PAUSE,
            )

        self._uia_call(run)


def _pywinauto_pointer_element() -> dict[str, Any] | None:
    from navya.takeover import cursor_position

    return _pywinauto_element_at(*cursor_position())


def _describe_element(element: Any) -> dict[str, Any]:
    top = element.top_level_parent()
    try:
        password = bool(element.element_info.element.CurrentIsPassword)
    except Exception:  # noqa: BLE001 - not reported: treat as not a password field
        password = False
    return {"name": str(element.element_info.name or ""),
            "control_type": str(element.element_info.control_type),
            "window": _window_info(int(top.handle)), "password": password}


def _pywinauto_element_at(x: int, y: int) -> dict[str, Any] | None:
    from pywinauto import Desktop

    element = None
    try:
        element = Desktop(backend="uia").from_point(x, y)
        return _describe_element(element)
    finally:
        # Release COM wrappers on the thread that created them; a later GC on
        # another thread would call IUnknown::Release across apartments.
        element = None
        gc.collect()


def _pywinauto_focused_element() -> dict[str, Any] | None:
    from pywinauto.controls.uiawrapper import UIAWrapper  # type: ignore[import-untyped]
    from pywinauto.uia_defines import IUIA  # type: ignore[import-untyped]
    from pywinauto.uia_element_info import UIAElementInfo  # type: ignore[import-untyped]

    element = None
    try:
        element = UIAWrapper(UIAElementInfo(IUIA().iuia.GetFocusedElement()))
        return _describe_element(element)
    finally:
        element = None
        gc.collect()


def _find_text_on_screen(rect: Any, text: str) -> tuple[str, tuple[int, int, int, int]] | None:
    from navya.privacy import capture_rect_private_safe
    from navya.tools.ocr import windows_ocr_words

    shot = capture_rect_private_safe((int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)))
    match = _match_screen_words(windows_ocr_words(shot), text)
    if match is None:
        return None
    label, (left, top, right, bottom) = match
    return label, (int(rect.left + left), int(rect.top + top),
                   int(rect.left + right), int(rect.top + bottom))


# OCR often confuses these; folding both sides the same way keeps numbers exact ("10" != "70").
_OCR_FOLD = str.maketrans({"0": "o", "1": "l", "|": "l"})


def _fold(word: str) -> str:
    return re.sub(r"\W+", "", word.casefold()).translate(_OCR_FOLD)


def _match_screen_words(
    lines: list[list[Any]], text: str
) -> tuple[str, tuple[float, float, float, float]] | None:
    """Find consecutive OCR words spelling `text`; returns label and box (window-relative)."""

    wanted = [_fold(w) for w in re.findall(r"\w+", text) if w]
    if not wanted:
        return None
    for line in lines:
        words = [_fold(w.text) for w in line]
        for start in range(len(words) - len(wanted) + 1):
            if words[start:start + len(wanted)] == wanted:
                part = line[start:start + len(wanted)]
                left, top = min(w.x for w in part), min(w.y for w in part)
                right = max(w.x + w.width for w in part)
                bottom = max(w.y + w.height for w in part)
                return " ".join(w.text for w in part), (left, top, right, bottom)
    return None


def _ocr_word_at(
    lines: list[list[Any]], rel_x: float, rel_y: float, pad: float = 8.0
) -> str | None:
    """Return the visible OCR word/phrase at window-relative ``(rel_x, rel_y)``."""

    for line in lines:
        for idx, word in enumerate(line):
            if (
                word.x - pad <= rel_x <= word.x + word.width + pad
                and word.y - pad <= rel_y <= word.y + word.height + pad
            ):
                start = end = idx
                while start > 0:
                    prev, cur = line[start - 1], line[start]
                    if cur.x - (prev.x + prev.width) > max(prev.height, cur.height) * 0.9:
                        break
                    start -= 1
                while end + 1 < len(line):
                    cur, nxt = line[end], line[end + 1]
                    if nxt.x - (cur.x + cur.width) > max(cur.height, nxt.height) * 0.9:
                        break
                    end += 1
                phrase = " ".join(str(w.text).strip() for w in line[start : end + 1]).strip()
                return phrase[:60] if phrase else None
    return None


def _highlight_rect(rect: tuple[int, int, int, int]) -> None:
    """Briefly outline where Navya is about to click (drawn twice to erase)."""

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined,unused-ignore]
    hdc = user32.GetDC(None)
    try:
        boxes = [wintypes.RECT(rect[0] - p, rect[1] - p, rect[2] + p, rect[3] + p) for p in (2, 4, 6)]
        for box in boxes:
            user32.DrawFocusRect(hdc, ctypes.byref(box))
        time.sleep(0.6)
        for box in boxes:
            user32.DrawFocusRect(hdc, ctypes.byref(box))
    finally:
        user32.ReleaseDC(None, hdc)


class DesktopService:
    """Enforces the app allowlist, window-match and no-credential rules."""

    def __init__(
        self,
        backend: DesktopBackend,
        allowed_apps: Mapping[str, str] | None = None,
        is_admin: Callable[[], bool] = windows_is_admin,
        wait_seconds: float = 8.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        change_wait_seconds: float | None = None,
    ) -> None:
        self.wait_seconds, self._clock, self._sleep = wait_seconds, clock, sleep
        self.change_wait_seconds = (
            (0.5 if wait_seconds > 0 else 0.0) if change_wait_seconds is None else change_wait_seconds
        )
        self._backend = backend
        # Spotlight: called with the target rectangle (or None) just before acting.
        self.on_target: Callable[[tuple[int, int, int, int] | None], None] | None = None
        # Show me how: draws a pointer and caption on a control (rect, caption).
        self.on_point: Callable[[tuple[int, int, int, int], str], None] | None = None
        self.user_click: Callable[[tuple[int, int, int, int], float], bool] = _wait_for_click
        # Explain this screen: draws numbered marks ([(rect, "1"), ...], legend).
        self.on_annotate: Callable[[list[tuple[tuple[int, int, int, int], str]], str], None] | None = None
        self.allowed_apps = dict(allowed_apps or DEFAULT_APP_ALLOWLIST)
        self.app_processes = {
            app: APP_PROCESSES.get(app, frozenset({exe.casefold()}))
            for app, exe in self.allowed_apps.items()
        }
        self.input_apps = set(self.allowed_apps)  # built-in apps accept clicks and typing
        self._grants: set[str] = set()  # apps allowed for the current task only
        self._last_controls: dict[int, list[dict[str, str]]] = {}
        self._pending_change: set[int] = set()
        self._screen_lines: dict[int, set[str]] = {}
        # (window, target) -> (icon rect, window bounds when it was located)
        self._located_icons: dict[tuple[int, str], tuple[tuple[int, int, int, int],
                                                         tuple[int, int, int, int]]] = {}
        self._is_admin = is_admin

    def _guard(self) -> None:
        if self._is_admin():
            raise DesktopAccessError("Refusing to operate while running as administrator.")

    def add_app(self, app: Any) -> None:
        """Allow an app defined by an enabled skill (name, launch, processes, allow_input)."""

        if app.name in self.allowed_apps:
            raise DesktopAccessError(f"App {app.name!r} is already defined.")
        self.allowed_apps[app.name] = app.launch
        self.app_processes[app.name] = frozenset(app.processes)
        if app.allow_input:
            self.input_apps.add(app.name)

    def _owner(self, window: WindowInfo, wanted: str) -> str | None:
        """The allowlisted app owning this window, if its title matches the request."""

        title = window.title.casefold()
        if wanted.casefold() not in title and wanted.casefold().replace("-", " ") not in title:
            return None
        process = window.process.casefold()
        for app in self.allowed_apps:
            if process not in self.app_processes.get(app, frozenset()):
                continue
            # Store apps share one host process, so their exact title identifies them.
            if process != _SHARED_HOST or window.title.casefold() in {app, app.replace("-", " ")}:
                return app
        return None

    def _allowed(self, window: WindowInfo, wanted: str) -> bool:
        """Title matches the request AND an allowlisted executable owns the window."""

        return self._owner(window, wanted) is not None

    # ----- any app: read, point, grant, click by text -----------------------
    @staticmethod
    def _private(window: WindowInfo) -> bool:
        from navya.privacy import is_private

        return is_private(window)

    def list_windows(self) -> list[dict[str, str]]:
        """Open windows with titles; private ones are left out entirely."""

        listed = []
        for window in self._backend.windows():
            if not window.title.strip() or self._private(window):
                continue
            owner = self._owner(window, window.title)
            process = window.process.casefold()
            access = ("allowed" if owner in self.input_apps else "view only" if owner
                      else "not allowed" if process in FORBIDDEN_PROCESSES | BROWSER_PROCESSES
                      else "needs approval")
            listed.append({"title": window.title, "process": window.process, "control": access})
        return listed

    def _find(self, title: str) -> WindowInfo:
        if not title.strip():
            front = self._backend.foreground()
            if front is None:
                raise DesktopAccessError("No window is in front.")
            if self._private(front):
                raise DesktopAccessError("The window in front is private; Navya does not read it.")
            return front
        wanted = title.casefold()
        matches = [w for w in self._backend.windows() if wanted in w.title.casefold()]
        public = [w for w in matches if not self._private(w)]
        if matches and not public:
            raise DesktopAccessError("That window is private; Navya does not read or control it.")
        exact = [w for w in public if w.title.casefold() == wanted]
        if exact:
            return exact[0]
        if len(public) != 1:
            raise DesktopAccessError(
                "No single window matches that title." if public else "No window has that title."
            )
        return public[0]

    def read_window(self, title: str = "") -> dict[str, Any]:
        """Accessibility snapshot of any non-private window (the front one by default)."""

        window = self._find(title)
        controls = self._backend.list_controls(window.handle)[:200]
        self._last_controls[window.handle] = controls
        controls = self._with_screen_text(window, controls)
        return {"window_title": window.title, "process": window.process, "controls": controls}

    def pointer_context(self) -> dict[str, Any]:
        """What "this" or "that" probably means: the control under the pointer."""

        found = self._backend.pointer_element()
        under: dict[str, Any] | None = None
        if found is not None:
            window = found["window"]
            under = {"private": True} if self._private(window) else {
                "name": found["name"], "control_type": found["control_type"],
                "window_title": window.title,
            }
        front = self._backend.foreground()
        front_title = "" if front is None else "[private window]" if self._private(front) else front.title
        return {"under_pointer": under, "front_window": front_title}

    def point_at(self, window_title: str, target: str, note: str = "",
                 wait_for_click: bool = False, timeout: float = 45.0) -> dict[str, Any]:
        """Show where a control is, without clicking it; optionally wait for *your* click."""

        window = self._find(window_title)
        label, rect = self._locate(window.handle, target)
        if rect is None:
            raise DesktopAccessError(
                f"I couldn't find {target!r} in {window.title!r}. It may be inside a menu or "
                "panel that is not open yet; read the window to see what is there.")
        front = self._backend.foreground()
        if front is None or front.handle != window.handle:
            self._backend.focus(window.handle)
        caption = " ".join(note.split()) or f"Click here: {label}"
        if self.on_point is not None:
            try:
                self.on_point(rect, caption)
            except Exception:  # noqa: BLE001 - display only
                self._backend.highlight(rect)
        else:
            self._backend.highlight(rect)
        data: dict[str, Any] = {"pointed_at": label, "window_title": window.title,
                                "untrusted_content": True}
        if wait_for_click:
            data["you_clicked"] = bool(self.user_click(rect, timeout))
            if not data["you_clicked"]:
                data["note"] = "You did not click it in time; ask whether to keep going."
        return data

    def annotate(self, window_title: str, targets: list[str]) -> dict[str, Any]:
        """Numbered callouts on several controls at once (its buttons when none are named)."""

        window = self._find(window_title)
        if not targets:
            seen: list[str] = []
            for control in self._backend.list_controls(window.handle):
                name = control.get("name", "").strip()
                chrome = name.split(" ")[0].casefold() in {"minimize", "maximize", "restore",
                                                              "close"}
                if (control.get("control_type") == "Button" and name and not chrome
                        and name not in seen):
                    seen.append(name)
            targets = seen[:9]
        marks: list[tuple[tuple[int, int, int, int], str]] = []
        marked: list[dict[str, Any]] = []
        missing: list[str] = []
        for target in targets[:9]:
            label, rect = self._locate(window.handle, target)
            if rect is None or any(m["control"] == label for m in marked):
                missing.append(target)
                continue
            marked.append({"number": len(marked) + 1, "control": label})
            marks.append((rect, str(len(marked))))
        if not marked:
            raise DesktopAccessError(f"I couldn't find any of those in {window.title!r}.")
        front = self._backend.foreground()
        if front is None or front.handle != window.handle:
            self._backend.focus(window.handle)
        legend = " · ".join(f"{m['number']} {m['control']}" for m in marked)
        if self.on_annotate is not None:
            try:
                self.on_annotate(marks, legend)
            except Exception:  # noqa: BLE001 - display only
                for rect, _n in marks:
                    self._backend.highlight(rect)
        else:
            for rect, _n in marks:
                self._backend.highlight(rect)
        return {"window_title": window.title, "marked": marked, "not_found": missing,
                "untrusted_content": True}

    def _locate(self, handle: int, target: str) -> tuple[str, tuple[int, int, int, int] | None]:
        """A control by its name (exact, then starting with, then containing), else visible text."""

        wanted = " ".join(target.split()).casefold()
        names = [c["name"] for c in self._backend.list_controls(handle) if c.get("name")]
        for test in (lambda n: n.casefold() == wanted, lambda n: n.casefold().startswith(wanted),
                     lambda n: wanted in n.casefold()):
            hits = [n for n in names if test(n)]
            if hits:
                locate = getattr(self._backend, "control_rect", None)
                try:
                    rect = locate(handle, hits[0]) if locate is not None else None
                except Exception:  # noqa: BLE001 - fall back to visible text
                    rect = None
                if rect is not None:
                    return hits[0], rect
                break
        found = self._backend.find_text(handle, target)
        return (found[0], found[1]) if found else (target, None)

    def grant_app(self, title: str) -> dict[str, str]:
        """Allow clicking and typing in one more app until the task ends."""

        self._guard()
        window = self._find(title)
        process = window.process.casefold()
        if process in FORBIDDEN_PROCESSES:
            raise DesktopAccessError(f"{window.process} can run commands or change the system; "
                                     "Navya never controls it.")
        if process in BROWSER_PROCESSES:
            raise DesktopAccessError("Your everyday browser is not controlled; Navya reads web "
                                     "pages with its own browser instead.")
        if process in MESSAGING_PROCESSES:
            raise DesktopAccessError(f"{window.process} can send messages, so Navya only reads it; "
                                     "sending goes through the messaging tools with exact-text "
                                     "approval.")
        owner = self._owner(window, window.title)
        if owner in self.input_apps:
            return {"granted": owner, "window_title": window.title}
        name = window.title.casefold() if process == _SHARED_HOST else process.removesuffix(".exe")
        self.add_app(_Grant(name, "", frozenset({process}), True))
        self._grants.add(name)
        return {"granted": name, "window_title": window.title}

    def close_window(self, handle: int) -> None:
        """Close a window Navya opened (used by smoke tests)."""

        self._backend.close_window(handle)

    def clear_grants(self) -> None:
        """End every per-task grant."""

        for name in self._grants:
            self.allowed_apps.pop(name, None)
            self.app_processes.pop(name, None)
            self.input_apps.discard(name)
        self._grants.clear()
        self._located_icons.clear()

    def click_text(self, window_title: str, text: str) -> dict[str, str]:
        """Click visible text (for controls without a name), after highlighting it."""

        handle = self._check_target(window_title)
        found = self._backend.find_text(handle, text)
        if found is None:
            raise DesktopAccessError(f"No visible text {text!r} in that window.")
        label, rect = found
        before = {w.handle: w for w in self._backend.windows()}
        self._backend.highlight(rect)
        self._show_target(handle, rect=rect)
        self._verify_foreground_now(handle)
        self._backend.click_point((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)
        self._pending_change.add(handle)
        return self._note_new_windows({"clicked_text": label}, before, handle)

    def find_icon(self, window_title: str, target: str, vision: Any) -> tuple[int, int, int, int]:
        """Locate an icon on a privacy-redacted window screenshot and highlight it."""

        from navya.tools.vision import find_icon_box

        handle = self._check_target(window_title)
        image, bounds = self._backend.capture_window(handle)
        nx1, ny1, nx2, ny2 = find_icon_box(image, target, vision)
        width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        if width <= 0 or height <= 0:
            raise DesktopAccessError("Target window has an empty bounding box.")
        rect = (
            bounds[0] + round(nx1 * width / 1000),
            bounds[1] + round(ny1 * height / 1000),
            bounds[0] + round(nx2 * width / 1000),
            bounds[1] + round(ny2 * height / 1000),
        )
        self._backend.highlight(rect)
        self._located_icons[(handle, target.casefold())] = (rect, bounds)
        return rect

    def click_icon(self, window_title: str, target: str) -> dict[str, Any]:
        """Click an icon previously located and highlighted by ``find_icon``."""

        handle = self._check_target(window_title)
        located = self._located_icons.pop((handle, target.casefold()), None)
        if located is None:
            raise DesktopAccessError(
                f"Locate {target!r} with desktop.find_icon first so Navya can highlight it for approval."
            )
        rect, bounds = located
        if self._backend.capture_window(handle)[1] != bounds:
            # The box is in screen pixels; a moved or resized window would put it elsewhere.
            raise DesktopAccessError("The window moved or resized after the icon was located; "
                                     "locate it again.")
        before = {w.handle: w for w in self._backend.windows()}
        self._backend.highlight(rect)
        self._show_target(handle, rect=rect)
        self._verify_foreground_now(handle)
        self._backend.click_point((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)
        self._pending_change.add(handle)
        return self._note_new_windows({"clicked_icon": target, "box": list(rect)}, before, handle)

    def open_app(self, app: str) -> dict[str, str]:
        """Launch an allowlisted application by its short name."""

        self._guard()
        executable = self.allowed_apps.get(app.strip().lower())
        if executable is None:
            raise DesktopAccessError(f"Application is not allowlisted: {app!r}")
        key = app.strip().lower()
        existing = [w for w in self._backend.windows() if self._allowed(w, key)]
        if existing:
            # A second copy would make every later click ambiguous, so reuse the first.
            self._backend.focus(existing[0].handle)
            return {"launched": "", "window_title": existing[0].title,
                    "note": "already open; brought to front"}
        self._backend.launch(executable)
        return {"launched": executable, "window_title": self._wait_for_window(key)}

    def _wait_for_window(self, app: str) -> str:
        """Wait briefly for the app's window so the next step can use it."""

        def find() -> WindowInfo | None:
            return next((w for w in self._backend.windows() if self._allowed(w, app)), None)

        deadline = self._clock() + self.wait_seconds
        found = find()
        while found is None and self._clock() < deadline:
            self._sleep(0.25)
            found = find()
        return found.title if found else ""

    def inspect_window(self, title: str) -> list[dict[str, str]]:
        """List accessible controls of an allowlisted app's window."""

        for window in self._backend.windows():
            if self._allowed(window, title):
                controls = self._backend.list_controls(window.handle)
                if window.handle in self._pending_change:
                    self._pending_change.discard(window.handle)
                    previous = self._last_controls.get(window.handle)
                    if previous is not None and self.change_wait_seconds > 0:
                        deadline = self._clock() + self.change_wait_seconds
                        while controls == previous and self._clock() < deadline:
                            self._sleep(0.05)
                            controls = self._backend.list_controls(window.handle)
                self._last_controls[window.handle] = controls
                return self._with_screen_text(window, controls)
        raise DesktopAccessError("No window of an allowlisted application matches that title.")

    def _with_screen_text(
        self, window: WindowInfo, controls: list[dict[str, str]]
    ) -> list[dict[str, str]]:
        """Add a window's screen text when its accessibility tree says almost nothing.

        Lines that were not there at the previous look are marked new, so the model notices
        what an action changed. Local OCR only, during a task, never for private windows.
        """

        if any(c.get("control_type", "").startswith("Text (screen") for c in controls):
            return controls  # already read by screen text (app blocked by a dialog)
        named = [c for c in controls if c.get("name", "").strip()
                 and c["name"].strip().casefold() not in _WINDOW_CHROME
                 and c["name"].strip() != window.title]
        reader = getattr(self._backend, "screen_text", None)
        if len(named) >= _SPARSE_CONTROLS or reader is None or self._private(window):
            return controls
        try:
            lines = [line for line in reader(window.handle) if line.strip()][:80]
        except Exception:  # noqa: BLE001 - screen text is a best-effort extra
            return controls
        previous = self._screen_lines.get(window.handle)
        self._screen_lines[window.handle] = set(lines)
        return controls + [
            {"name": line, "control_type": "Text (screen, new)"
             if previous is not None and line not in previous else "Text (screen)"}
            for line in lines
        ]

    def _check_target(self, window_title: str) -> int:
        """Bring the one approved window forward and prove it is there before input."""

        self._guard()
        matches = [w for w in self._backend.windows() if self._allowed(w, window_title)]
        if not matches and self._pending_change and self.change_wait_seconds > 0:
            deadline = self._clock() + self.change_wait_seconds
            while not matches and self._clock() < deadline:
                self._sleep(0.05)
                matches = [w for w in self._backend.windows() if self._allowed(w, window_title)]
        if len(matches) > 1:
            raise DesktopAccessError("That title matches more than one window; be more specific.")
        if matches and self._owner(matches[0], window_title) not in self.input_apps:
            raise DesktopAccessError(
                "That app is view-only: its skill did not allow clicking or typing."
            )
        if matches:
            front = self._backend.foreground()
            if front is None or front.handle != matches[0].handle:
                self._backend.focus(matches[0].handle)
        front = self._backend.foreground()
        if not matches:
            raise DesktopAccessError(
                f"No allowlisted app window matching {window_title!r} is open in the foreground. "
                "Open it with desktop.open_app, then desktop.inspect_window."
            )
        if front is None or front.handle != matches[0].handle:
            found = front.title if front else ""
            raise DesktopAccessError(
                f"Target window is not an allowlisted app in the foreground (found {found!r}); stopping."
            )
        return front.handle

    def _verify_foreground_now(self, handle: int) -> None:
        """Re-verify the target window kept focus after OCR/capture/highlight before input."""

        front = self._backend.foreground()
        if front is None or front.handle != handle:
            found = front.title if front else ""
            raise DesktopAccessError(
                f"Target window is no longer in the foreground (found {found!r}); stopping."
            )

    def _show_target(self, handle: int, control_name: str | None = None,
                     rect: tuple[int, int, int, int] | None = None) -> None:
        """Tell Spotlight where the next action lands (a control, or the whole window)."""

        if self.on_target is None:
            return
        if rect is None:
            locate = getattr(self._backend, "control_rect", None)
            try:
                rect = locate(handle, control_name) if locate is not None else None
            except Exception:  # noqa: BLE001 - only for display
                rect = None
        self.on_target(rect)

    def click(self, window_title: str, control_name: str) -> dict[str, Any]:
        """Click a named control in the foreground allowlisted window."""

        handle = self._check_target(window_title)
        before = {w.handle: w for w in self._backend.windows()}
        self._show_target(handle, control_name)
        self._backend.click(handle, control_name)
        self._pending_change.add(handle)
        return self._note_new_windows({"clicked": control_name}, before, handle)

    def _note_new_windows(
        self, result: dict[str, Any], before: dict[int, WindowInfo], handle: int
    ) -> dict[str, Any]:
        """Add windows (dialogs) that appeared because of an action; private ones stay hidden.

        Only the clicked app's own new windows, or one that came to the front, count: other
        background windows come and go on their own.
        """

        target = before.get(handle)
        process = "" if target is None else target.process.casefold()
        deadline = self._clock() + min(0.3, self.change_wait_seconds)
        for _ in range(4):
            front = self._backend.foreground()
            new = [w.title for w in self._backend.windows()
                   if w.handle not in before and w.title.strip() and not self._private(w)
                   and (w.process.casefold() == process
                        or (front is not None and front.handle == w.handle))]
            if new:
                return {**result, "new_windows": new}
            if self._clock() >= deadline:
                break
            self._sleep(0.1)
        return result

    def press_keys(self, window_title: str, keys: list[str]) -> dict[str, Any]:
        """Press allowlisted keys or shortcuts in the approved front window."""

        unknown = [k for k in keys if k not in KEY_SEQUENCES]
        if unknown:
            raise DesktopAccessError(f"Navya does not press {unknown[0]!r}; allowed keys: "
                                     + ", ".join(KEY_SEQUENCES))
        if keys.count("Escape") > 1:
            raise DesktopAccessError("Navya presses Escape at most once per step (Escape twice "
                                     "is how you stop Navya).")
        handle = self._check_target(window_title)
        before = {w.handle: w for w in self._backend.windows()}
        self._show_target(handle)
        self._verify_foreground_now(handle)
        self._backend.press_keys(handle, list(keys))
        self._pending_change.add(handle)
        return self._note_new_windows({"pressed": list(keys)}, before, handle)

    def scroll(self, window_title: str, direction: str, amount: int) -> dict[str, Any]:
        """Scroll the approved front window (mouse wheel over its middle)."""

        if direction not in {"up", "down", "left", "right"} or not 1 <= amount <= 50:
            raise DesktopAccessError("Scroll up, down, left or right by 1 to 50.")
        handle = self._check_target(window_title)
        self._show_target(handle)
        self._verify_foreground_now(handle)
        self._backend.scroll(handle, direction, amount)
        self._pending_change.add(handle)
        return {"scrolled": direction, "amount": amount}

    def click_sequence(self, window_title: str, control_names: list[str]) -> dict[str, Any]:
        """Click several named controls in order; stops at the first problem."""

        for done, name in enumerate(control_names):
            try:
                self.click(window_title, name)
            except Exception as exc:
                raise DesktopAccessError(
                    f"Stopped after {done} of {len(control_names)} clicks at {name!r}: {exc}"
                ) from exc
        return {"clicked": ", ".join(control_names)}

    def enter_on_keypad(self, window_title: str, keys: str) -> dict[str, Any]:
        """Press keypad buttons for a short expression such as ``12*3=``."""

        compact = "".join(keys.split()).lower()
        unknown = sorted({ch for ch in compact if ch not in KEYPAD})
        if unknown or not compact or len(compact) > 20:
            raise DesktopAccessError(
                f"Keypad accepts up to 20 of 0-9 + - * x / = . (could not map {unknown})."
            )
        return self.click_sequence(window_title, [KEYPAD[ch] for ch in compact])

    def type_text(self, window_title: str, control_name: str, text: str) -> dict[str, int | str]:
        """Type into a named control; credential-like fields are refused."""

        handle = self._check_target(window_title)
        if _CREDENTIAL_WORDS.search(control_name):
            raise DesktopAccessError("Refusing to type into a credential field.")
        before = self._read_field(handle, control_name)
        self._show_target(handle, control_name)
        self._backend.type_text(handle, control_name, text)
        self._pending_change.add(handle)
        # Read the field back: keystrokes can be dropped or repeated by some apps.
        after = before
        for _ in range(5):
            after = self._read_field(handle, control_name)
            if after is not None and after.count(text) > (before or "").count(text):
                return {"typed_into": control_name, "characters": len(text), "verified": True}
            self._sleep(0.1)
        if after is None:
            return {"typed_into": control_name, "characters": len(text), "verified": False}
        raise DesktopAccessError(
            f"Typed into {control_name}, but the text did not come out exactly (the field ends "
            f"with {after[-60:]!r}). Check the window before trying again."
        )

    def _read_field(self, handle: int, control_name: str) -> str | None:
        reader = getattr(self._backend, "read_text", None)
        if reader is None:
            return None
        try:
            value = reader(handle, control_name)
        except Exception:  # noqa: BLE001 - an unreadable field means "not verified"
            return None
        return None if value is None else str(value)


class OpenAppArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app: str = Field(min_length=1, max_length=64)


class InspectWindowArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_title: str = Field(min_length=1, max_length=256)


class ClickArguments(InspectWindowArguments):
    control_name: str = Field(min_length=1, max_length=256)


class ClickSequenceArguments(InspectWindowArguments):
    control_names: list[Annotated[str, Field(min_length=1, max_length=256)]] = Field(
        min_length=1, max_length=20
    )


class KeypadArguments(InspectWindowArguments):
    keys: str = Field(min_length=1, max_length=40)


class TypeTextArguments(ClickArguments):
    text: str = Field(max_length=5_000)


class PressKeysArguments(InspectWindowArguments):
    keys: list[AllowedKey] = Field(min_length=1, max_length=10)


class ScrollArguments(InspectWindowArguments):
    direction: Literal["up", "down", "left", "right"]
    amount: int = Field(default=3, ge=1, le=50)


def register_desktop_tools(registry: ToolRegistry, service: DesktopService) -> None:
    """Register the desktop tools with their independent risk levels."""

    register_any_app_tools(registry, service)
    registry.register(
        ToolDefinition(
            name="desktop.open_app",
            description="Open an allowlisted application.",
            input_model=OpenAppArguments,
            risk=RiskLevel.INTERACTIVE,
            handler=lambda a: service.open_app(OpenAppArguments.model_validate(a).app),
            goal_bound_fields=("app",),
        )
    )
    registry.register(
        ToolDefinition(
            name="desktop.inspect_window",
            description="List accessible controls of an allowlisted application's window.",
            input_model=InspectWindowArguments,
            risk=RiskLevel.READ_ONLY,
            handler=lambda a: {
                "controls": service.inspect_window(
                    InspectWindowArguments.model_validate(a).window_title
                ),
                "untrusted_content": True,
            },
        )
    )
    registry.register(
        ToolDefinition(
            name="desktop.click",
            description="Click a named control in the foreground allowlisted window.",
            input_model=ClickArguments,
            risk=RiskLevel.INTERACTIVE,
            handler=lambda a: service.click(
                ClickArguments.model_validate(a).window_title,
                ClickArguments.model_validate(a).control_name,
            ),
        )
    )
    registry.register(
        ToolDefinition(
            name="desktop.click_sequence",
            description="Click several named controls, in order, in the foreground allowlisted window.",
            input_model=ClickSequenceArguments,
            risk=RiskLevel.INTERACTIVE,
            handler=lambda a: service.click_sequence(
                ClickSequenceArguments.model_validate(a).window_title,
                ClickSequenceArguments.model_validate(a).control_names,
            ),
        )
    )
    registry.register(
        ToolDefinition(
            name="desktop.enter_on_keypad",
            description="Press keypad buttons for a short expression like 12*3= in an app window.",
            input_model=KeypadArguments,
            risk=RiskLevel.INTERACTIVE,
            handler=lambda a: service.enter_on_keypad(
                KeypadArguments.model_validate(a).window_title,
                KeypadArguments.model_validate(a).keys,
            ),
        )
    )
    registry.register(
        ToolDefinition(
            name="desktop.type_text",
            description="Type text into a named control in the foreground allowlisted window.",
            input_model=TypeTextArguments,
            risk=RiskLevel.INTERACTIVE,
            handler=lambda a: service.type_text(
                TypeTextArguments.model_validate(a).window_title,
                TypeTextArguments.model_validate(a).control_name,
                TypeTextArguments.model_validate(a).text,
            ),
        )
    )
    registry.register(
        ToolDefinition(
            name="desktop.press_keys",
            description=(
                "Press keys or shortcuts in the approved front window, e.g. [\"Enter\"], "
                "[\"Ctrl+S\"], [\"Tab\", \"Space\"]. Allowed: " + ", ".join(get_args(AllowedKey))
                + ". No clipboard, Windows key or window-switching shortcuts."
            ),
            input_model=PressKeysArguments,
            risk=RiskLevel.INTERACTIVE,
            handler=lambda a: service.press_keys(
                PressKeysArguments.model_validate(a).window_title,
                list(PressKeysArguments.model_validate(a).keys),
            ),
        )
    )
    registry.register(
        ToolDefinition(
            name="desktop.scroll",
            description="Scroll the approved front window up, down, left or right (1-50 steps).",
            input_model=ScrollArguments,
            risk=RiskLevel.INTERACTIVE,
            handler=lambda a: service.scroll(
                ScrollArguments.model_validate(a).window_title,
                ScrollArguments.model_validate(a).direction,
                ScrollArguments.model_validate(a).amount,
            ),
        )
    )


class _NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReadWindowArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_title: str = Field(default="", max_length=256)


class PointAtArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_title: str = Field(default="", max_length=256)
    target: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=90)
    wait_for_click: bool = False


class AnnotateArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_title: str = Field(default="", max_length=256)
    targets: list[str] = Field(default_factory=list, max_length=9)


class ClickTextArguments(InspectWindowArguments):
    text: str = Field(min_length=1, max_length=100)


def register_any_app_tools(registry: ToolRegistry, service: DesktopService) -> None:
    """Phase 2 tools: see any window, understand "this", and act on apps you allow."""

    registry.register(ToolDefinition(
        name="desktop.list_windows",
        description="List open windows (private ones are left out) and whether Navya may control each.",
        input_model=_NoArguments, risk=RiskLevel.READ_ONLY,
        handler=lambda _a: {"windows": service.list_windows(), "untrusted_content": True},
    ))
    registry.register(ToolDefinition(
        name="desktop.read_window",
        description="Read the controls and text of any non-private window (empty title = the window in front).",
        input_model=ReadWindowArguments, risk=RiskLevel.READ_ONLY,
        handler=lambda a: {**service.read_window(ReadWindowArguments.model_validate(a).window_title),
                           "untrusted_content": True},
    ))
    registry.register(ToolDefinition(
        name="screen.pointer_context",
        description="What is under the mouse pointer and which window is in front ('this', 'that').",
        input_model=_NoArguments, risk=RiskLevel.READ_ONLY,
        handler=lambda _a: {**service.pointer_context(), "untrusted_content": True},
    ))
    def point_at(raw: Any) -> dict[str, Any]:
        a = PointAtArguments.model_validate(raw)
        return service.point_at(a.window_title, a.target, a.note, a.wait_for_click)

    registry.register(ToolDefinition(
        name="desktop.point_at",
        description="Show the user where a control is: a glowing pointer and caption on screen, "
        "never a click. note: the caption (e.g. 'Step 1 of 3: open Brushes'). "
        "wait_for_click=true waits until the user clicks it themselves (for walkthroughs).",
        input_model=PointAtArguments, risk=RiskLevel.READ_ONLY, handler=point_at,
        timeout_seconds=60.0,
    ))
    registry.register(ToolDefinition(
        name="desktop.annotate",
        description="Explain a screen: numbered callouts on up to 9 controls at once (empty "
        "targets = its buttons), never a click. Then explain each number to the user.",
        input_model=AnnotateArguments, risk=RiskLevel.READ_ONLY,
        handler=lambda a: service.annotate(AnnotateArguments.model_validate(a).window_title,
                                           AnnotateArguments.model_validate(a).targets),
    ))
    registry.register(ToolDefinition(
        name="desktop.allow_app_for_task",
        description="Ask the user to let Navya click and type in this window's app until the task ends.",
        input_model=InspectWindowArguments, risk=RiskLevel.INTERACTIVE,
        handler=lambda a: service.grant_app(InspectWindowArguments.model_validate(a).window_title),
    ))
    registry.register(ToolDefinition(
        name="desktop.click_text",
        description="Click visible text in an allowed window (for buttons without a name), after highlighting it.",
        input_model=ClickTextArguments, risk=RiskLevel.INTERACTIVE,
        handler=lambda a: service.click_text(ClickTextArguments.model_validate(a).window_title,
                                             ClickTextArguments.model_validate(a).text),
    ))
