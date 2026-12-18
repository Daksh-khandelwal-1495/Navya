"""Pressing keys and shortcuts, scrolling, and keeping chat apps out of desktop input."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from navya.evals.fakes import FakeDesktop
from navya.tools.desktop import (
    DesktopAccessError,
    DesktopService,
    PressKeysArguments,
    ScrollArguments,
    WindowInfo,
)


def desk() -> tuple[DesktopService, FakeDesktop]:
    backend = FakeDesktop(extra_apps=True)
    service = DesktopService(backend, is_admin=lambda: False, wait_seconds=0)
    service.grant_app("Untitled - Writer")
    return service, backend


def test_keys_go_to_the_approved_window() -> None:
    service, backend = desk()
    result = service.press_keys("Untitled - Writer", ["Ctrl+A", "Delete"])
    assert backend.keys_pressed == [(500, ["Ctrl+A", "Delete"])]
    assert result["pressed"] == ["Ctrl+A", "Delete"]


def test_a_shortcut_that_opens_a_dialog_reports_it() -> None:
    service, _ = desk()
    assert service.press_keys("Untitled - Writer", ["Ctrl+S"])["new_windows"] == ["Save As"]


@pytest.mark.parametrize("key", ["Win+R", "Alt+F4", "Alt+Tab", "Ctrl+Alt+Delete", "Ctrl+V",
                                 "Ctrl+C", "Ctrl+Shift+Esc", "{ENTER}", "^s", "F12"])
def test_keys_outside_the_allowlist_are_refused(key: str) -> None:
    with pytest.raises(ValidationError):
        PressKeysArguments(window_title="Untitled - Writer", keys=[key])
    service, backend = desk()
    with pytest.raises(DesktopAccessError):
        service.press_keys("Untitled - Writer", [key])
    assert backend.keys_pressed == []


def test_navya_never_presses_escape_twice_in_one_step() -> None:
    # Esc twice is how the user stops Navya.
    service, backend = desk()
    with pytest.raises(DesktopAccessError, match="Escape"):
        service.press_keys("Untitled - Writer", ["Escape", "Escape"])
    assert backend.keys_pressed == []


def test_keys_are_refused_for_windows_that_are_not_approved() -> None:
    service, backend = desk()
    with pytest.raises(DesktopAccessError):
        service.press_keys("Command Prompt", ["Enter"])
    assert backend.keys_pressed == []


def test_scroll_the_approved_window() -> None:
    service, backend = desk()
    result = service.scroll("Untitled - Writer", "down", 5)
    assert backend.scrolls == [(500, "down", 5)]
    assert result == {"scrolled": "down", "amount": 5}


def test_scroll_arguments_are_bounded() -> None:
    with pytest.raises(ValidationError):
        ScrollArguments(window_title="Untitled - Writer", direction="sideways", amount=3)
    with pytest.raises(ValidationError):
        ScrollArguments(window_title="Untitled - Writer", direction="down", amount=500)


@pytest.mark.parametrize("process", ["ms-teams.exe", "slack.exe", "discord.exe", "telegram.exe",
                                     "signal.exe", "olk.exe", "outlook.exe", "thunderbird.exe"])
def test_chat_and_mail_apps_cannot_be_granted_for_input(process: str) -> None:
    backend = FakeDesktop(extra_apps=True)
    backend._windows.append(WindowInfo(990, "Chat", process))
    service = DesktopService(backend, is_admin=lambda: False, wait_seconds=0)
    with pytest.raises(DesktopAccessError, match="send"):
        service.grant_app("Chat")


def test_the_tools_are_registered_as_interactive_and_seen_by_the_harness() -> None:
    from navya.agent import _INPUT_TOOLS, _TITLED_TOOLS
    from navya.registry import ToolRegistry
    from navya.schemas import RiskLevel
    from navya.tools.desktop import register_desktop_tools

    registry = ToolRegistry()
    service, _ = desk()
    register_desktop_tools(registry, service)
    for name in ("desktop.press_keys", "desktop.scroll"):
        assert registry.get(name).risk is RiskLevel.INTERACTIVE
        assert name in _INPUT_TOOLS and name in _TITLED_TOOLS


@pytest.mark.parametrize("goal, needs_keys", [
    ("Press Ctrl+S in the Writer window", True),
    ("hit Enter in the Shop window", True),
    ("Save the Writer window with ctrl + s", True),
    ("Save it with ctrl + s", False),  # no app or window named: no desktop tools offered
    ("Enter 12 times 3 in the calculator", False),
    ("Type hello into the Writer window", False),
])
def test_a_request_to_press_keys_must_press_them_before_answering(goal: str, needs_keys: bool) -> None:
    from navya.skills import KeywordRouter, requirements

    needed = requirements(goal, KeywordRouter().route(goal))
    assert any("desktop.press_keys" in r.tools for r in needed) is needs_keys


def test_the_prompt_explains_keys_when_the_tool_is_offered() -> None:
    from navya.agent import _system_prompt
    from navya.planners.model import ToolInfo

    tool = ToolInfo(name="desktop.press_keys", description="d", arguments={})
    assert "never substitute a click" in _system_prompt([tool], 8)


@pytest.mark.parametrize("goal", ["Press Ctrl+S in the Writer window", "open notepad and press Enter"])
def test_skills_that_drive_apps_offer_keys_and_scrolling(goal: str) -> None:
    from navya.skills import KeywordRouter

    tools = KeywordRouter().route(goal).tools
    assert "desktop.press_keys" in tools and "desktop.scroll" in tools


def test_every_tool_a_requirement_asks_for_is_offered_by_that_skill() -> None:
    from navya.skills import KeywordRouter, requirements

    for goal in ["Press Ctrl+S in the Writer window", "Type hi into notepad",
                 "What is 12 times 3 in the calculator", "Save a file called a.txt"]:
        skill = KeywordRouter().route(goal)
        for need in requirements(goal, skill):
            assert need.tools & set(skill.tools), (goal, need.tools)
