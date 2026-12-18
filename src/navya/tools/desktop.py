"""Allowlisted Windows desktop adapter: app launch, UIA inspection, limited input."""

from __future__ import annotations

import gc
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Annotated, Any, Protocol, cast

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


def escape_keys(text: str) -> str:
    """Make text literal for pywinauto so it cannot send hotkeys like Win+R."""

    return "".join(f"{{{char}}}" if char in "+^%~(){}" else char for char in text)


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


def _uia_executor() -> ThreadPoolExecutor:
    """Single persistent thread for pywinauto UIA COM calls (STA-safe across tools)."""

    global _UIA_EXECUTOR
    if _UIA_EXECUTOR is None:
        _UIA_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="navya-uia")
    return _UIA_EXECUTOR


class PywinautoBackend:
    """Real backend using subprocess (no shell) and Windows UI Automation."""

    @staticmethod
    def _uia_call(fn: Callable[[], Any]) -> Any:
        def run() -> Any:
            try:
                return fn()
            finally:
                # Release UIA COM wrappers on the same STA thread that created them.
                gc.collect()

        global _UIA_EXECUTOR
        future = _uia_executor().submit(run)
        try:
            return future.result(timeout=_UIA_TIMEOUT)
        except FutureTimeout as exc:
            # Abandon the stuck thread; later calls get a fresh one instead of queueing forever.
            stuck, _UIA_EXECUTOR = _UIA_EXECUTOR, None
            if stuck is not None:
                stuck.shutdown(wait=False, cancel_futures=True)
            raise DesktopAccessError(
                "The app stopped responding to accessibility requests; try again or restart it."
            ) from exc

    def launch(self, executable: str) -> None:
        if executable.startswith("shell:AppsFolder\\"):
            # Store apps start through their app id; still an argument list, no shell.
            subprocess.Popen(["explorer.exe", executable], shell=False)
        else:
            subprocess.Popen([executable], shell=False)

    def windows(self) -> list[WindowInfo]:
        def run() -> list[WindowInfo]:
            from pywinauto import Desktop  # type: ignore[import-untyped]

            return [_window_info(int(w.handle)) for w in Desktop(backend="uia").windows() if w.handle]

        return cast(list[WindowInfo], self._uia_call(run))

    def foreground(self) -> WindowInfo | None:
        if sys.platform != "win32":
            return None
        import ctypes

        handle = ctypes.windll.user32.GetForegroundWindow()  # type: ignore[attr-defined,unused-ignore]
        return _window_info(int(handle)) if handle else None

    def focus(self, handle: int) -> None:
        self._uia_call(lambda: self._window(handle).wrapper_object().set_focus())
        time.sleep(0.3)  # let Windows finish switching before the foreground check

    def _window(self, handle: int) -> Any:
        from pywinauto import Desktop

        return Desktop(backend="uia").window(handle=handle)

    def _control(self, handle: int, name: str) -> Any:
        win = self._window(handle)
        matches = [d for d in win.wrapper_object().descendants() if d.element_info.name == name]
        if matches:
            return next((d for d in matches if d.element_info.visible), matches[0])
        return win.child_window(title=name, found_index=0).wrapper_object()

    def list_controls(self, handle: int) -> list[dict[str, str]]:
        def run() -> list[dict[str, str]]:
            controls: list[dict[str, str]] = []
            for item in self._window(handle).wrapper_object().descendants()[:200]:
                info = item.element_info
                if info.name:
                    controls.append({"name": str(info.name), "control_type": str(info.control_type)})
            return controls

        return cast(list[dict[str, str]], self._uia_call(run))

    def click(self, handle: int, control_name: str) -> None:
        def run() -> None:
            target = self._control(handle, control_name)
            try:
                # UI Automation "invoke" presses the control directly, so it cannot land
                # on the wrong spot while a window is still moving or restoring.
                target.invoke()
            except Exception:  # noqa: BLE001 - controls without the invoke pattern get a real click.
                target.click_input()

        self._uia_call(run)

    def pointer_element(self) -> dict[str, Any] | None:
        try:
            return cast(dict[str, Any] | None, self._uia_call(_pywinauto_pointer_element))
        except Exception:  # noqa: BLE001 - nothing readable under the pointer
            return None

    def find_text(self, handle: int, text: str) -> tuple[str, tuple[int, int, int, int]] | None:
        return cast(
            tuple[str, tuple[int, int, int, int]] | None,
            self._uia_call(
                lambda: _find_text_on_screen(self._window(handle).wrapper_object().rectangle(), text)
            ),
        )

    def highlight(self, rect: tuple[int, int, int, int]) -> None:
        _highlight_rect(rect)

    def click_point(self, x: int, y: int) -> None:
        from pywinauto import mouse

        mouse.click(coords=(x, y))

    def capture_window(self, handle: int) -> tuple[Any, tuple[int, int, int, int]]:
        from navya.privacy import capture_rect_private_safe

        rect = self._uia_call(lambda: self._window(handle).wrapper_object().rectangle())
        bounds = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        return capture_rect_private_safe(bounds), bounds

    def close_window(self, handle: int) -> None:
        self._uia_call(lambda: self._window(handle).wrapper_object().close())

    def read_text(self, handle: int, control_name: str) -> str | None:
        """Current text of a field (UIA Value, then Text pattern); None if unreadable."""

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
        def run() -> None:
            target = self._control(handle, control_name)
            if target.element_info.element.CurrentIsPassword:
                raise DesktopAccessError("Refusing to type into a password field.")
            target.set_focus()
            target.type_keys(escape_keys(text), with_spaces=True, with_tabs=True, with_newlines=True)

        self._uia_call(run)


def _pywinauto_pointer_element() -> dict[str, Any] | None:
    from pywinauto import Desktop

    from navya.takeover import cursor_position

    x, y = cursor_position()
    element = top = None
    try:
        element = Desktop(backend="uia").from_point(x, y)
        top = element.top_level_parent()
        return {"name": str(element.element_info.name or ""),
                "control_type": str(element.element_info.control_type),
                "window": _window_info(int(top.handle))}
    finally:
        # Release COM wrappers on the thread that created them; a later GC on
        # another thread would call IUnknown::Release across apartments.
        element = top = None
        gc.collect()


def _find_text_on_screen(rect: Any, text: str) -> tuple[str, tuple[int, int, int, int]] | None:
    from PIL import ImageGrab

    from navya.tools.ocr import windows_ocr_words

    shot = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True)
    wanted = [w for w in re.findall(r"\w+", text.casefold()) if w]
    if not wanted:
        return None
    for line in windows_ocr_words(shot):
        words = [re.sub(r"\W+", "", w.text.casefold()) for w in line]
        for start in range(len(words) - len(wanted) + 1):
            if words[start:start + len(wanted)] == wanted:
                part = line[start:start + len(wanted)]
                left, top = min(w.x for w in part), min(w.y for w in part)
                right = max(w.x + w.width for w in part)
                bottom = max(w.y + w.height for w in part)
                label = " ".join(w.text for w in part)
                return label, (int(rect.left + left), int(rect.top + top),
                               int(rect.left + right), int(rect.top + bottom))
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
        self.allowed_apps = dict(allowed_apps or DEFAULT_APP_ALLOWLIST)
        self.app_processes = {
            app: APP_PROCESSES.get(app, frozenset({exe.casefold()}))
            for app, exe in self.allowed_apps.items()
        }
        self.input_apps = set(self.allowed_apps)  # built-in apps accept clicks and typing
        self._grants: set[str] = set()  # apps allowed for the current task only
        self._last_controls: dict[int, list[dict[str, str]]] = {}
        self._pending_change: set[int] = set()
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
        self._backend.highlight(rect)
        self._backend.click_point((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)
        self._pending_change.add(handle)
        return {"clicked_text": label}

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
        self._backend.highlight(rect)
        self._backend.click_point((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2)
        self._pending_change.add(handle)
        return {"clicked_icon": target, "box": list(rect)}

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
                return controls
        raise DesktopAccessError("No window of an allowlisted application matches that title.")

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

    def click(self, window_title: str, control_name: str) -> dict[str, str]:
        """Click a named control in the foreground allowlisted window."""

        handle = self._check_target(window_title)
        self._backend.click(handle, control_name)
        self._pending_change.add(handle)
        return {"clicked": control_name}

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


class _NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReadWindowArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_title: str = Field(default="", max_length=256)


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
