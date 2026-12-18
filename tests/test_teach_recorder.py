"""Phase 8.1: what the recorder keeps from raw input (and what it never keeps)."""

from __future__ import annotations

from typing import Any

import pytest

from navya.teach import Clicked, Pressed, Target, Typed
from navya.teach_recorder import Recorder, classify_key
from navya.tools.desktop import WindowInfo

VK = {"A": 0x41, "S": 0x53, "C": 0x43, "V": 0x56, "1": 0x31, "ENTER": 0x0D, "TAB": 0x09,
      "ESC": 0x1B, "SPACE": 0x20, "BACK": 0x08, "LEFT": 0x25, "F5": 0x74, "SHIFT": 0x10,
      "CTRL": 0x11, "F4": 0x73, "PGDN": 0x22, "PACKET": 0xE7}


@pytest.mark.parametrize("vk, mods, expected", [
    ("A", "", ("typing", None)),
    ("PACKET", "", ("typing", None)),   # input methods, emoji panel, handwriting
    ("1", "shift", ("typing", None)),
    ("SPACE", "", ("typing", None)),
    ("BACK", "", ("typing", None)),
    ("LEFT", "", ("typing", None)),
    ("ENTER", "", ("key", "Enter")),
    ("TAB", "", ("key", "Tab")),
    ("TAB", "shift", ("key", "Shift+Tab")),
    ("ESC", "", ("key", "Escape")),
    ("F5", "", ("key", "F5")),
    ("PGDN", "", ("key", "PageDown")),
    ("S", "ctrl", ("key", "Ctrl+S")),
    ("S", "ctrl+shift", ("key", "Ctrl+Shift+S")),
    ("A", "ctrl", ("key", "Ctrl+A")),
    ("C", "ctrl", None),        # clipboard: never recorded
    ("V", "ctrl", None),
    ("F4", "alt", None),        # Alt and Windows-key shortcuts: never recorded
    ("A", "win", None),
    ("SHIFT", "shift", None),   # a modifier on its own
    ("CTRL", "ctrl", None),
])
def test_keys_are_sorted_into_steps_typing_or_nothing(vk: str, mods: str, expected) -> None:
    flags = set(mods.split("+")) if mods else set()
    assert classify_key(VK[vk], ctrl="ctrl" in flags, shift="shift" in flags,
                        alt="alt" in flags, win="win" in flags) == expected


SHEET = WindowInfo(42, "Week 51 - Timesheet", "timesheet.exe")


class Probe:
    def __init__(self) -> None:
        self.at: dict[tuple[int, int], dict[str, Any]] = {}
        self.focus: dict[str, Any] | None = None
        self.values: dict[str, str] = {}
        self.reads: list[str] = []
        self.ocr: dict[tuple[int, int, int], str] = {}
        self.ocr_calls: list[tuple[int, int, int]] = []

    def element_at(self, x: int, y: int) -> dict[str, Any] | None:
        return self.at.get((x, y))

    def focused_element(self) -> dict[str, Any] | None:
        return self.focus

    def read_text(self, handle: int, name: str) -> str | None:
        self.reads.append(name)
        return self.values.get(name)

    def ocr_at(self, handle: int, x: int, y: int) -> str | None:
        self.ocr_calls.append((handle, x, y))
        return self.ocr.get((handle, x, y))


def element(name: str, kind: str = "Button", window: WindowInfo = SHEET, password: bool = False):
    return {"name": name, "control_type": kind, "window": window, "password": password}


def test_recorder_turns_input_into_events_and_reads_each_field_once() -> None:
    probe, now = Probe(), [0.0]
    recorder = Recorder(probe, clock=lambda: now[0])
    probe.at[(10, 10)] = element("New entry")
    recorder.on_click(10, 10)
    probe.focus = element("Hours", "Edit")
    probe.values["Hours"] = "3"
    for _ in range(3):
        recorder.on_typing()          # keystrokes: only "something was typed" reaches us
    recorder.on_key("Tab")            # leaving the field: read it once
    probe.focus = element("Notes", "Edit")
    probe.values["Notes"] = "Fixed the login bug"
    recorder.on_typing()
    probe.at[(20, 20)] = element("Save")
    recorder.on_click(20, 20)
    assert probe.reads == ["Hours", "Notes"]
    tab_target = Target(SHEET.title, "timesheet.exe", "", "")
    assert recorder.events == [
        Clicked(Target(SHEET.title, "timesheet.exe", "New entry", "Button")),
        Typed(Target(SHEET.title, "timesheet.exe", "Hours", "Edit"), "3"),
        Pressed(tab_target, ("Tab",)),
        Typed(Target(SHEET.title, "timesheet.exe", "Notes", "Edit"), "Fixed the login bug"),
        Clicked(Target(SHEET.title, "timesheet.exe", "Save", "Button")),
    ]


def test_password_fields_are_never_read() -> None:
    probe = Probe()
    recorder = Recorder(probe)
    probe.focus = element("Password", "Edit", password=True)
    probe.values["Password"] = "hunter2"
    recorder.on_typing()
    recorder.stop()
    assert probe.reads == []
    assert recorder.events == [Typed(Target(SHEET.title, "timesheet.exe", "Password", "Edit", True), "")]


def test_escape_twice_stops_and_is_not_recorded() -> None:
    probe, now = Probe(), [0.0]
    probe.focus = element("Hours", "Edit")
    recorder = Recorder(probe, clock=lambda: now[0])
    recorder.on_key("Escape")
    now[0] = 3.0
    recorder.on_key("Enter")
    recorder.on_key("Escape")
    now[0] = 3.5
    recorder.on_key("Escape")
    assert recorder.stopped
    assert [e.keys for e in recorder.events if isinstance(e, Pressed)] == [("Escape",), ("Enter",)]
    recorder.on_key("Enter")   # nothing more after stopping
    assert len(recorder.events) == 2


def test_recording_stops_by_itself_after_five_minutes() -> None:
    probe, now = Probe(), [0.0]
    recorder = Recorder(probe, clock=lambda: now[0])
    now[0] = 301.0
    probe.at[(1, 1)] = element("Late")
    recorder.on_click(1, 1)
    assert recorder.stopped and recorder.events == []


def test_unreadable_points_and_windows_are_skipped_quietly() -> None:
    probe = Probe()
    recorder = Recorder(probe)
    recorder.on_click(5, 5)           # nothing under the pointer
    recorder.on_typing()              # no focused element
    recorder.on_key("Enter")
    recorder.stop()
    assert recorder.events == []


def test_a_field_that_closes_on_enter_keeps_the_text_read_at_the_last_pause() -> None:
    probe = Probe()
    recorder = Recorder(probe)
    dialog = WindowInfo(43, "Rename", "timesheet.exe")
    probe.focus = element("New name", "Edit", window=dialog)
    probe.values["New name"] = "Week 52"
    recorder.on_typing()
    recorder.on_idle()
    recorder.on_idle()                      # no new typing: no second read
    del probe.values["New name"]            # Enter closed the dialog before the final read
    recorder.on_key("Enter")
    assert probe.reads == ["New name", "New name"]
    assert recorder.events[0] == Typed(Target("Rename", "timesheet.exe", "New name", "Edit"), "Week 52")


def test_unnamed_click_uses_ocr_on_allowed_window_and_skips_private() -> None:
    probe = Probe()
    recorder = Recorder(probe, private=lambda t: "1password" in t.window_title.casefold())
    probe.at[(50, 50)] = element("", "Pane")
    probe.ocr[(42, 50, 50)] = "Submit"
    probe.at[(60, 60)] = element("", "Pane", window=WindowInfo(99, "Vault - 1Password", "1Password.exe"))
    probe.at[(70, 70)] = element("", "Edit", password=True)
    probe.at[(80, 80)] = element("", "Pane", window=WindowInfo(100, "PowerShell", "powershell.exe"))

    recorder.on_click(50, 50)
    recorder.on_click(60, 60)
    recorder.on_click(70, 70)
    recorder.on_click(80, 80)

    assert probe.ocr_calls == [(42, 50, 50)]
    assert recorder.events[0] == Clicked(Target(SHEET.title, "timesheet.exe", "", "Pane", ocr_text="Submit"))
