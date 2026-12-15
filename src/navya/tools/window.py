"""Read-only foreground window title lookup (Windows)."""

from __future__ import annotations

import sys
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel


class ForegroundWindowArguments(BaseModel):
    """The window tool takes no arguments."""

    model_config = ConfigDict(extra="forbid")


def windows_foreground_title() -> str | None:
    """Return the foreground window title, or None where unavailable."""

    if sys.platform != "win32":
        return None
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined,unused-ignore]
    handle = user32.GetForegroundWindow()
    if not handle:
        return None
    length = user32.GetWindowTextLengthW(handle)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(handle, buffer, length + 1)
    return str(buffer.value)


def register_window_tool(
    registry: ToolRegistry,
    title_provider: Callable[[], str | None] = windows_foreground_title,
) -> None:
    """Register ``screen.foreground_window``."""

    registry.register(
        ToolDefinition(
            name="screen.foreground_window",
            description="Report the title of the foreground window.",
            input_model=ForegroundWindowArguments,
            risk=RiskLevel.READ_ONLY,
            handler=lambda _arguments: {"title": title_provider() or ""},
        )
    )
