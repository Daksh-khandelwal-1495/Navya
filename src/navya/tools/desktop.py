"""Allowlisted Windows desktop adapter: app launch, UIA inspection, limited input."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

DEFAULT_APP_ALLOWLIST: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
}
_CREDENTIAL_WORDS = re.compile(r"pass(word|phrase)?|pin\b|secret|token|credential|cvv|ssn", re.IGNORECASE)


class DesktopAccessError(ValueError):
    """Raised when a desktop operation falls outside the allowlisted contract."""


class DesktopBackend(Protocol):
    """OS-specific operations, replaceable by a fake in tests."""

    def launch(self, executable: str) -> None: ...
    def foreground_title(self) -> str | None: ...
    def list_controls(self, window_title: str) -> list[dict[str, str]]: ...
    def click(self, window_title: str, control_name: str) -> None: ...
    def type_text(self, window_title: str, control_name: str, text: str) -> None: ...


def windows_is_admin() -> bool:
    """Whether the current process is elevated."""

    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined,unused-ignore]


class PywinautoBackend:
    """Real backend using subprocess (no shell) and Windows UI Automation."""

    def launch(self, executable: str) -> None:
        subprocess.Popen([executable], shell=False)

    def foreground_title(self) -> str | None:
        from navya.tools.window import windows_foreground_title

        return windows_foreground_title()

    def _window(self, title: str) -> Any:
        from pywinauto import Desktop  # type: ignore[import-untyped]

        pattern = f".*{re.escape(title)}.*"
        return Desktop(backend="uia").window(title_re=pattern, found_index=0)

    def list_controls(self, window_title: str) -> list[dict[str, str]]:
        window = self._window(window_title)
        controls: list[dict[str, str]] = []
        for item in window.descendants()[:200]:
            info = item.element_info
            if info.name:
                controls.append({"name": str(info.name), "control_type": str(info.control_type)})
        return controls

    def click(self, window_title: str, control_name: str) -> None:
        self._window(window_title).child_window(title=control_name, found_index=0).click_input()

    def type_text(self, window_title: str, control_name: str, text: str) -> None:
        target = self._window(window_title).child_window(title=control_name, found_index=0)
        target.set_focus()
        target.type_keys(text, with_spaces=True, with_tabs=True, with_newlines=True)


class DesktopService:
    """Enforces the app allowlist, window-match and no-credential rules."""

    def __init__(
        self,
        backend: DesktopBackend,
        allowed_apps: Mapping[str, str] | None = None,
        is_admin: Callable[[], bool] = windows_is_admin,
    ) -> None:
        self._backend = backend
        self.allowed_apps = dict(allowed_apps or DEFAULT_APP_ALLOWLIST)
        self._is_admin = is_admin

    def _guard(self) -> None:
        if self._is_admin():
            raise DesktopAccessError("Refusing to operate while running as administrator.")

    def _require_allowlisted_window(self, title: str) -> None:
        if not any(name in title.lower() for name in self.allowed_apps):
            raise DesktopAccessError("Window does not belong to an allowlisted application.")

    def open_app(self, app: str) -> dict[str, str]:
        """Launch an allowlisted application by its short name."""

        self._guard()
        executable = self.allowed_apps.get(app.strip().lower())
        if executable is None:
            raise DesktopAccessError(f"Application is not allowlisted: {app!r}")
        self._backend.launch(executable)
        return {"launched": executable}

    def inspect_window(self, title: str) -> list[dict[str, str]]:
        """List accessible controls of an allowlisted app's window."""

        self._require_allowlisted_window(title)
        return self._backend.list_controls(title)

    def _check_target(self, window_title: str) -> None:
        self._guard()
        self._require_allowlisted_window(window_title)
        foreground = self._backend.foreground_title() or ""
        if window_title.lower() not in foreground.lower():
            raise DesktopAccessError(
                f"Target window is not in the foreground (found {foreground!r}); stopping."
            )

    def click(self, window_title: str, control_name: str) -> dict[str, str]:
        """Click a named control in the foreground allowlisted window."""

        self._check_target(window_title)
        self._backend.click(window_title, control_name)
        return {"clicked": control_name}

    def type_text(self, window_title: str, control_name: str, text: str) -> dict[str, int | str]:
        """Type into a named control; credential-like fields are refused."""

        self._check_target(window_title)
        if _CREDENTIAL_WORDS.search(control_name):
            raise DesktopAccessError("Refusing to type into a credential field.")
        self._backend.type_text(window_title, control_name, text)
        return {"typed_into": control_name, "characters": len(text)}


class OpenAppArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app: str = Field(min_length=1, max_length=64)


class InspectWindowArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_title: str = Field(min_length=1, max_length=256)


class ClickArguments(InspectWindowArguments):
    control_name: str = Field(min_length=1, max_length=256)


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
