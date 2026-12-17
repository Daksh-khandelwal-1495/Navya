"""Allowlisted Windows desktop adapter: app launch, UIA inspection, limited input."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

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


class PywinautoBackend:
    """Real backend using subprocess (no shell) and Windows UI Automation."""

    def launch(self, executable: str) -> None:
        if executable.startswith("shell:AppsFolder\\"):
            # Store apps start through their app id; still an argument list, no shell.
            subprocess.Popen(["explorer.exe", executable], shell=False)
        else:
            subprocess.Popen([executable], shell=False)

    def windows(self) -> list[WindowInfo]:
        from pywinauto import Desktop  # type: ignore[import-untyped]

        return [_window_info(int(w.handle)) for w in Desktop(backend="uia").windows() if w.handle]

    def foreground(self) -> WindowInfo | None:
        if sys.platform != "win32":
            return None
        import ctypes

        handle = ctypes.windll.user32.GetForegroundWindow()  # type: ignore[attr-defined,unused-ignore]
        return _window_info(int(handle)) if handle else None

    def focus(self, handle: int) -> None:
        self._window(handle).wrapper_object().set_focus()
        time.sleep(0.3)  # let Windows finish switching before the foreground check

    def _window(self, handle: int) -> Any:
        from pywinauto import Desktop

        return Desktop(backend="uia").window(handle=handle)

    def _control(self, handle: int, name: str) -> Any:
        return self._window(handle).child_window(title=name, found_index=0).wrapper_object()

    def list_controls(self, handle: int) -> list[dict[str, str]]:
        controls: list[dict[str, str]] = []
        for item in self._window(handle).wrapper_object().descendants()[:200]:
            info = item.element_info
            if info.name:
                controls.append({"name": str(info.name), "control_type": str(info.control_type)})
        return controls

    def click(self, handle: int, control_name: str) -> None:
        target = self._control(handle, control_name)
        try:
            # UI Automation "invoke" presses the control directly, so it cannot land
            # on the wrong spot while a window is still moving or restoring.
            target.invoke()
        except Exception:  # noqa: BLE001 - controls without the invoke pattern get a real click.
            target.click_input()

    def type_text(self, handle: int, control_name: str, text: str) -> None:
        target = self._control(handle, control_name)
        if target.element_info.element.CurrentIsPassword:
            raise DesktopAccessError("Refusing to type into a password field.")
        target.set_focus()
        target.type_keys(escape_keys(text), with_spaces=True, with_tabs=True, with_newlines=True)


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
    ) -> None:
        self.wait_seconds, self._clock, self._sleep = wait_seconds, clock, sleep
        self._backend = backend
        self.allowed_apps = dict(allowed_apps or DEFAULT_APP_ALLOWLIST)
        self.app_processes = {
            app: APP_PROCESSES.get(app, frozenset({exe.casefold()}))
            for app, exe in self.allowed_apps.items()
        }
        self.input_apps = set(self.allowed_apps)  # built-in apps accept clicks and typing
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

        if wanted.casefold() not in window.title.casefold():
            return None
        process = window.process.casefold()
        for app in self.allowed_apps:
            if process not in self.app_processes.get(app, frozenset()):
                continue
            if process != _SHARED_HOST or window.title.casefold() == app:
                return app
        return None

    def _allowed(self, window: WindowInfo, wanted: str) -> bool:
        """Title matches the request AND an allowlisted executable owns the window."""

        return self._owner(window, wanted) is not None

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
                return self._backend.list_controls(window.handle)
        raise DesktopAccessError("No window of an allowlisted application matches that title.")

    def _check_target(self, window_title: str) -> int:
        """Bring the one approved window forward and prove it is there before input."""

        self._guard()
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
        self._backend.type_text(handle, control_name, text)
        return {"typed_into": control_name, "characters": len(text)}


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
