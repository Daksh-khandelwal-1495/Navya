"""Tell me when...: quiet, read-only watches that notify once and then stop."""

from __future__ import annotations

from pathlib import Path

import pytest

from navya.planners.rules import RulePlanner
from navya.tools.desktop import DesktopAccessError
from navya.watch import Watch, Watcher, WatchError, parse_duration


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def watcher():
    clock, told = Clock(), []
    w = Watcher(notify=lambda title, text: told.append((title, text)), clock=clock)
    return w, clock, told


def test_a_watch_notifies_once_when_its_condition_is_met() -> None:
    w, clock, told = watcher()
    state = {"text": "Display is 7"}
    w.add(Watch("Calculator shows 42", lambda: ("42" in state["text"], state["text"]),
                deadline=clock.now + 60))
    w.tick()
    assert told == [] and len(w.active()) == 1
    state["text"] = "Display is 42"
    w.tick()
    w.tick()
    assert told == [("Happened", "Calculator shows 42")]
    assert w.active() == []


def test_a_watch_gives_up_at_its_deadline() -> None:
    w, clock, told = watcher()
    w.add(Watch("Notepad closes", lambda: (False, ""), deadline=clock.now + 60))
    clock.now += 61
    w.tick()
    assert told == [("Stopped watching", "Notepad closes: it didn't happen in time.")]
    assert w.active() == []


def test_a_failing_check_ends_the_watch_with_the_reason() -> None:
    def broken() -> tuple[bool, str]:
        raise DesktopAccessError("No open window matches 'Calculator'.")

    w, clock, told = watcher()
    w.add(Watch("Calculator shows 42", broken, deadline=clock.now + 60))
    w.tick()
    assert told and "No open window" in told[0][1] and w.active() == []


def test_at_most_five_watches_and_cancel_all() -> None:
    w, clock, _ = watcher()
    for n in range(5):
        w.add(Watch(f"w{n}", lambda: (False, ""), deadline=clock.now + 60))
    with pytest.raises(WatchError, match="5"):
        w.add(Watch("one too many", lambda: (False, ""), deadline=clock.now + 60))
    assert w.cancel_all() == 5 and w.active() == []


@pytest.mark.parametrize("words,minutes", [("", 30), ("for 2 hours", 120), ("for 10 minutes", 10),
                                           ("for 1 hour", 60)])
def test_durations(words: str, minutes: int) -> None:
    assert parse_duration(words) == minutes * 60


def test_durations_are_capped() -> None:
    with pytest.raises(WatchError):
        parse_duration("for 9 hours")


@pytest.mark.parametrize("goal,arguments", [
    ("Tell me when Calculator shows 42",
     {"kind": "window_text", "target": "Calculator", "text": "42", "duration": ""}),
    ("Let me know when the Notepad window says Saved for 2 hours",
     {"kind": "window_text", "target": "Notepad", "text": "Saved", "duration": "for 2 hours"}),
    ("Notify me when Notepad closes",
     {"kind": "window_closed", "target": "Notepad", "text": "", "duration": ""}),
    ("Tell me when report.txt appears in my workspace",
     {"kind": "file_appears", "target": "report.txt", "text": "", "duration": ""}),
    ("tell me when a window called Paint opens",
     {"kind": "window_opens", "target": "Paint", "text": "", "duration": ""}),
])
def test_simple_mode_understands_tell_me_when(goal: str, arguments: dict) -> None:
    plan = RulePlanner().plan(goal)
    assert [(s.name, s.arguments) for s in plan.steps] == [("watch.start", arguments)]


def test_stop_watching() -> None:
    plan = RulePlanner().plan("Stop watching")
    assert [s.name for s in plan.steps] == ["watch.cancel"]


# ----- the tool, with a fake desktop and a real workspace ------------------------------------
class FakeDesktop:
    def __init__(self) -> None:
        self.windows = {"Calculator": "Display is 7"}

    def read_window(self, title: str) -> dict:
        if "1password" in title.casefold():
            raise DesktopAccessError("That window is private; Navya does not read or control it.")
        for name, text in self.windows.items():
            if title.casefold() in name.casefold():
                return {"window_title": name, "controls": [{"name": text}]}
        raise DesktopAccessError(f"No open window matches {title!r}.")

    def list_windows(self) -> list[dict]:
        return [{"title": name} for name in self.windows]


def tools(tmp_path: Path):
    from navya.registry import ToolRegistry
    from navya.tools.workspace import WorkspaceService
    from navya.watch import register_watch_tools

    registry = ToolRegistry()
    w, clock, told = watcher()
    desk, files = FakeDesktop(), WorkspaceService(tmp_path / "ws")
    register_watch_tools(registry, w, desk, files)
    return registry, w, clock, told, desk, files


def test_watching_a_window_end_to_end(tmp_path: Path) -> None:
    registry, w, _clock, told, desk, _ = tools(tmp_path)
    tool = registry.get("watch.start")
    assert tool.risk.value == "read_only"
    data = tool.handler({"kind": "window_text", "target": "Calculator", "text": "42"})
    assert "Calculator shows “42”" in data["watching"]
    w.tick()
    desk.windows["Calculator"] = "Display is 42"
    w.tick()
    assert told == [("Happened", "Calculator shows “42”")]


def test_window_closes_and_opens(tmp_path: Path) -> None:
    registry, w, _clock, told, desk, _ = tools(tmp_path)
    start = registry.get("watch.start").handler
    start({"kind": "window_closed", "target": "Calculator"})
    start({"kind": "window_opens", "target": "Paint"})
    w.tick()
    assert told == []
    desk.windows = {"Untitled - Paint": "canvas"}
    w.tick()
    assert sorted(t for _h, t in told) == ["Calculator closes", "Paint opens"]


def test_file_appears_in_workspace(tmp_path: Path) -> None:
    registry, w, _clock, told, _desk, files = tools(tmp_path)
    registry.get("watch.start").handler({"kind": "file_appears", "target": "report.txt"})
    w.tick()
    (files.root / "report.txt").write_text("done", encoding="utf-8")
    w.tick()
    assert told == [("Happened", "report.txt appears in your workspace")]


def test_private_or_missing_windows_are_refused_up_front(tmp_path: Path) -> None:
    registry, w, *_ = tools(tmp_path)
    start = registry.get("watch.start").handler
    with pytest.raises(DesktopAccessError, match="private"):
        start({"kind": "window_text", "target": "1Password", "text": "x"})
    with pytest.raises(DesktopAccessError, match="No open window"):
        start({"kind": "window_closed", "target": "Spreadsheet"})
    assert w.active() == []


def test_files_outside_the_workspace_are_refused(tmp_path: Path) -> None:
    from navya.tools.workspace import WorkspaceAccessError

    registry, *_ = tools(tmp_path)
    with pytest.raises(WorkspaceAccessError):
        registry.get("watch.start").handler({"kind": "file_appears", "target": "../secret.txt"})


def test_list_and_cancel_tools(tmp_path: Path) -> None:
    registry, *_ = tools(tmp_path)
    registry.get("watch.start").handler({"kind": "file_appears", "target": "a.txt"})
    assert registry.get("watch.list").handler({})["watching"] == ["a.txt appears in your workspace"]
    assert registry.get("watch.cancel").handler({})["stopped"] == 1


def test_ai_mode_routes_tell_me_when_to_the_watch_skill() -> None:
    from navya.skills import KeywordRouter, requirements

    skill = KeywordRouter().route("Let me know when Notepad closes")
    assert "watch.start" in skill.tools
    assert any("watch.start" in r.tools for r in requirements("Let me know when Notepad closes",
                                                               skill))


def test_cli_registers_the_watch_tools() -> None:
    from navya.cli import build_controller

    names = build_controller().registry.names()
    assert {"watch.start", "watch.list", "watch.cancel"} <= set(names)


# ----- your private apps (Settings) ----------------------------------------------------------
def test_your_private_apps_are_never_read(monkeypatch, tmp_path: Path) -> None:
    from navya import privacy
    from navya.tools.desktop import WindowInfo

    monkeypatch.delenv("NAVYA_PRIVATE_APPS", raising=False)
    diary = WindowInfo(1, "My Diary - Journal", "journal.exe")
    tax = WindowInfo(2, "Tax return 2026.xlsx - Excel", "excel.exe")
    try:
        assert not privacy.is_private(diary) and not privacy.is_private(tax)
        privacy.set_user_private(["journal.exe", "Tax return", "  "])
        assert privacy.is_private(diary) and privacy.is_private(tax)
        assert privacy.user_private() == ["journal.exe", "tax return"]
    finally:
        privacy.set_user_private([])
    assert not privacy.is_private(diary)


def test_private_apps_are_saved_with_your_preferences(tmp_path: Path) -> None:
    from navya.prefs import Preferences

    prefs = Preferences(tmp_path / "ui.json")
    assert prefs.private_apps == []
    prefs.update(private_apps=["journal.exe", "", "Tax return", "journal.exe"])
    assert Preferences(tmp_path / "ui.json").private_apps == ["journal.exe", "Tax return"]


def test_cli_loads_your_private_apps(tmp_path: Path, monkeypatch) -> None:
    from navya import privacy
    from navya.cli import build_controller
    from navya.config import Settings
    from navya.prefs import Preferences

    settings = Settings.default(tmp_path)
    Preferences(settings.data_dir / "ui.json").update(private_apps=["journal.exe"])
    try:
        build_controller(base_dir=tmp_path)
        assert privacy.user_private() == ["journal.exe"]
    finally:
        privacy.set_user_private([])
