"""First-run welcome: pick a brain (with a live check), a short safety tour, a theme."""

from __future__ import annotations

import tkinter
from pathlib import Path

import pytest

from navya.prefs import Preferences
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


def checks(mode: str) -> tuple[bool, str]:
    return {"Local AI agent": (False, "Ollama isn't running."),
            "Cloud AI agent": (True, "Cloud key found.")}.get(mode, (True, "Always works."))


def test_preferences_remember_welcome_and_brain(tmp_path: Path) -> None:
    prefs = Preferences(tmp_path / "ui.json")
    assert prefs.welcomed is False and prefs.mode == ""
    prefs.update(welcomed=True, mode="Local AI agent")
    again = Preferences(tmp_path / "ui.json")
    assert again.welcomed is True and again.mode == "Local AI agent"
    again.update(mode="Something odd")
    assert again.mode == "Local AI agent"


def test_welcome_walks_three_steps_and_saves_choices(root, tmp_path: Path) -> None:
    from navya.ui.welcome import Welcome

    chosen: list = []
    themes: list[str] = []
    w = Welcome(root, current_mode="Simple commands (no AI)", current_theme="dark",
                check=checks, preview_theme=themes.append,
                finish=lambda mode, theme: chosen.append((mode, theme)))
    assert w.step == 0 and "Hi" in w.title_text.get()
    w.choose("Local AI agent")
    pump(root, lambda: "Ollama" in w.check_text.get())
    w.choose("Cloud AI agent")
    pump(root, lambda: "key found" in w.check_text.get())
    w.next_button.invoke()
    assert w.step == 1 and "safe" in w.title_text.get().casefold()
    w.next_button.invoke()
    assert w.step == 2
    w.pick_theme("light")
    assert themes == ["light"]
    w.next_button.invoke()  # "Start using Navya"
    assert chosen == [("Cloud AI agent", "light")]
    assert not w.window.winfo_exists()


def test_closing_the_welcome_keeps_what_you_had(root) -> None:
    from navya.ui.welcome import Welcome

    chosen: list = []
    themes: list[str] = []
    w = Welcome(root, current_mode="Simple commands (no AI)", current_theme="dark",
                check=checks, preview_theme=themes.append,
                finish=lambda mode, theme: chosen.append((mode, theme)))
    w.pick_theme("light")
    w.skip()
    assert chosen == [("Simple commands (no AI)", "dark")] and themes[-1] == "dark"


def test_back_goes_to_the_previous_step(root) -> None:
    from navya.ui.welcome import Welcome

    w = Welcome(root, current_mode="Simple commands (no AI)", current_theme="dark",
                check=checks, preview_theme=lambda _t: None, finish=lambda *_a: None)
    w.next_button.invoke()
    w.back_button.invoke()
    assert w.step == 0
    w.skip()


def test_app_opens_welcome_once_and_uses_the_chosen_brain(root, tmp_path: Path,
                                                         monkeypatch) -> None:
    from navya.ui.app import NavyaApp

    monkeypatch.setenv("NAVYA_WELCOME", "1")
    ui = NavyaApp(root, base_dir=tmp_path, brain_check=checks)
    pump(root, lambda: ui.welcome is not None)
    assert ui.welcome is not None
    ui.welcome.choose("Cloud AI agent")
    for _ in range(3):
        ui.welcome.next_button.invoke()
    assert ui.mode.get() == "Cloud AI agent" and ui.prefs.welcomed
    ui.close()

    again = NavyaApp(root, base_dir=tmp_path, brain_check=checks)
    root.update()
    assert again.welcome is None and again.mode.get() == "Cloud AI agent"
    again.close()


def test_settings_can_show_the_welcome_again(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, brain_check=checks)
    ui.open_settings()
    assert ui.settings_panel is not None
    ui.settings_panel.welcome_button.invoke()
    assert ui.welcome is not None
    ui.welcome.skip()
    assert ui.welcome is None and ui.prefs.welcomed
    ui.close()
