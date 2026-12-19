"""Slash commands in the message box: type / for a short menu of quick actions."""

from __future__ import annotations

from pathlib import Path

import pytest

from navya.ui.slash import COMMANDS, matching


def test_matching_filters_by_prefix_and_needs_a_slash() -> None:
    assert [c.name for c in matching("/")] == [c.name for c in COMMANDS]
    assert [c.name for c in matching("/un")] == ["/undo"]
    assert [c.name for c in matching("/RE")] == ["/recap"]
    assert matching("undo") == [] and matching("/undo now") == [] and matching("/zzz") == []


def test_every_command_has_a_description() -> None:
    names = [c.name for c in COMMANDS]
    assert len(names) == len(set(names))
    assert {"/undo", "/recap", "/clipboard", "/stop-watching", "/new", "/theme", "/settings",
            "/welcome", "/quickbar"} <= set(names)
    assert all(c.description for c in COMMANDS)


# ----- in the window -----------------------------------------------------------------------
import tkinter

from tests.test_ui import pump


@pytest.fixture(scope="module")
def interpreter():
    try:
        tk = tkinter.Tk()
    except tkinter.TclError:
        pytest.skip("no display")
    tk.withdraw()
    yield tk
    tk.destroy()


@pytest.fixture
def root(interpreter):
    window = tkinter.Toplevel(interpreter)
    window.withdraw()
    yield window
    window.destroy()


def typed(ui, text: str) -> None:
    ui.goal.delete("1.0", "end")
    ui.goal.insert("1.0", text)
    ui._composer_changed()


def test_typing_a_slash_opens_the_menu_and_esc_closes_it(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    typed(ui, "/")
    assert ui.slash.visible and ui.slash.list.size() == len(COMMANDS)
    typed(ui, "/th")
    assert ui.slash.list.size() == 1 and ui.slash.selected() == "/theme"
    ui.slash.hide()
    typed(ui, "hello")
    assert not ui.slash.visible


def test_arrow_keys_pick_and_enter_runs(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    before = ui.theme
    typed(ui, "/t")
    assert ui.slash.selected() == "/theme"
    ui._on_enter(None)
    assert ui.theme != before and ui.goal.get("1.0", "end-1c") == "" and not ui.slash.visible
    typed(ui, "/")
    ui.slash.move(1)
    assert ui.slash.selected() == COMMANDS[1].name
    ui.slash.move(-5)
    assert ui.slash.selected() == COMMANDS[0].name


@pytest.mark.parametrize("command,goal", [("/recap", "What did you do for me this week?"),
                                          ("/clipboard", "What's on my clipboard?"),
                                          ("/stop-watching", "Stop watching")])
def test_commands_that_run_a_request(root, tmp_path: Path, command: str, goal: str) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    typed(ui, command)
    ui._on_enter(None)
    assert ("user", goal) in ui.chat.entries
    pump(root, lambda: not ui._busy)


def test_undo_with_nothing_to_undo_says_so(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    typed(ui, "/undo")
    ui._on_enter(None)
    assert "Nothing to undo" in ui.chat.entries[-1][1]


def test_new_and_settings(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.chat.navya("old message")
    typed(ui, "/new")
    ui._on_enter(None)
    assert all(text != "old message" for _r, text in ui.chat.entries)
    typed(ui, "/settings")
    ui._on_enter(None)
    assert ui.settings_panel is not None
    ui.settings_panel.cancel()


def test_unknown_slash_text_is_sent_as_a_normal_request(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    typed(ui, "/zzz what time is it")
    ui._on_enter(None)
    assert ("user", "/zzz what time is it") in ui.chat.entries
    pump(root, lambda: not ui._busy)
