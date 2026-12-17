"""Phase 1: take back control, live overlay, privacy zones."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from PIL import Image

from navya.controller import CancellationToken, TaskController
from navya.privacy import PrivateWindow, is_private, private_rects, redact
from navya.schemas import TaskPlan, ToolCall
from navya.takeover import TakeoverMonitor
from navya.tools.desktop import WindowInfo

from .conftest import definition


class Inputs:
    def __init__(self) -> None:
        self.cursor = (100, 100)
        self.esc = False
        self.now = 0.0


def monitor(token: CancellationToken, inputs: Inputs, notes: list[str]) -> TakeoverMonitor:
    return TakeoverMonitor(token, notify=notes.append, cursor=lambda: inputs.cursor,
                           esc_down=lambda: inputs.esc, clock=lambda: inputs.now)


def test_moving_the_mouse_pauses_the_task() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes)
    m.poll_once()
    inputs.cursor = (400, 300)
    m.poll_once()
    assert token.paused and not token.cancelled
    assert "mouse" in notes[0].lower()
    m.poll_once()
    assert len(notes) == 1  # one notice, not one per poll


def test_small_jitter_is_ignored() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes)
    m.poll_once()
    inputs.cursor = (103, 102)
    m.poll_once()
    assert not token.paused


def test_navyas_own_actions_and_approvals_do_not_count() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes)
    m.poll_once()
    with token.takeover_suspended():
        inputs.cursor = (900, 700)
        m.poll_once()
    m.poll_once()
    assert not token.paused


def press_esc(m: TakeoverMonitor, inputs: Inputs, at: float) -> None:
    inputs.now, inputs.esc = at, True
    m.poll_once()
    inputs.esc = False
    m.poll_once()


def test_escape_twice_within_a_second_stops() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes)
    press_esc(m, inputs, 1.0)
    assert not token.cancelled
    press_esc(m, inputs, 1.6)
    assert token.cancelled and "esc" in notes[-1].lower()


def test_escape_twice_slowly_does_not_stop() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes)
    press_esc(m, inputs, 1.0)
    press_esc(m, inputs, 2.5)
    assert not token.cancelled


def test_holding_escape_counts_once() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes)
    inputs.now, inputs.esc = 1.0, True
    for _ in range(5):
        m.poll_once()
    assert not token.cancelled


def test_monitor_thread_starts_and_stops() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes)
    m.start(interval=0.01)
    while m._expected is None:
        time.sleep(0.01)
    inputs.cursor = (500, 500)
    deadline = time.monotonic() + 2
    while not token.paused and time.monotonic() < deadline:
        time.sleep(0.01)
    m.stop()
    assert token.paused and not m.running


def test_controller_suspends_takeover_while_a_tool_runs(runtime_factory) -> None:
    seen: list[bool] = []
    token = CancellationToken()
    settings, registry, policy, audit = runtime_factory()
    registry.register(definition(handler=lambda _a: seen.append(token.takeover_paused_for_navya) or {}))
    plan = TaskPlan(goal="g", summary="s",
                    steps=[ToolCall(name="test.echo", arguments={"message": "m"}, expected_outcome="o")])
    TaskController(settings, registry, policy, audit).run(plan, token)
    assert seen == [True] and token.takeover_paused_for_navya is False


@pytest.mark.parametrize(
    "title, process, private",
    [
        ("Vault - 1Password", "1Password.exe", True),
        ("Bitwarden", "Bitwarden.exe", True),
        ("HDFC Bank - NetBanking - Google Chrome", "chrome.exe", True),
        ("New InPrivate tab - Microsoft Edge", "msedge.exe", True),
        ("Change your password - Settings", "SystemSettings.exe", True),
        ("Untitled - Notepad", "Notepad.exe", False),
        ("Invoices - Contoso Books", "books.exe", False),
    ],
)
def test_private_windows_are_recognised(title: str, process: str, private: bool) -> None:
    assert is_private(WindowInfo(1, title, process)) is private


def test_extra_private_apps_from_settings(monkeypatch) -> None:
    monkeypatch.setenv("NAVYA_PRIVATE_APPS", "tally.exe, salary")
    assert is_private(WindowInfo(1, "Tally Prime", "tally.exe"))
    assert is_private(WindowInfo(2, "Salary sheet - Excel", "EXCEL.EXE"))


def test_redact_blacks_out_private_windows_relative_to_the_screen() -> None:
    image = Image.new("RGB", (200, 100), "white")
    windows = [
        PrivateWindow(WindowInfo(1, "Vault - 1Password", "1Password.exe"), (1020, 510, 1060, 540)),
        PrivateWindow(WindowInfo(2, "Untitled - Notepad", "Notepad.exe"), (1000, 500, 1100, 550)),
    ]
    rects = private_rects(windows, origin=(1000, 500))
    assert rects == [(20, 10, 60, 40)]
    redacted = redact(image, rects)
    assert redacted.getpixel((30, 20)) == (0, 0, 0)
    assert redacted.getpixel((5, 5)) == (255, 255, 255)
    assert redacted.info["navya_hidden"] == 1


def test_screen_reading_reports_hidden_windows() -> None:
    from navya.registry import ToolRegistry
    from navya.tools.ocr import OcrLine, register_ocr_tool

    image = Image.new("RGB", (10, 10))
    image.info["navya_hidden"] = 2
    registry = ToolRegistry()
    register_ocr_tool(registry, capture=lambda: image, recognize=lambda _i: [OcrLine("hi", 0, 0, 10)])
    data = registry.get("screen.read_text").handler(registry.validate_arguments("screen.read_text", {}))
    assert data["private_windows_hidden"] == 2


def test_cloud_vision_never_sees_private_windows() -> None:
    from navya.registry import ToolRegistry
    from navya.tools.vision import DESCRIBE_TOOL, register_vision_tool

    sent: list[bytes] = []

    class Vision:
        def describe_image(self, png: bytes, prompt: str) -> str:
            sent.append(png)
            return "# x"

    image = redact(Image.new("RGB", (100, 100), "white"), [(0, 0, 50, 50)])
    registry = ToolRegistry()
    register_vision_tool(registry, Vision(), capture=lambda: image)
    registry.get(DESCRIBE_TOOL).handler(registry.validate_arguments(DESCRIBE_TOOL, {}))
    import io

    assert Image.open(io.BytesIO(sent[0])).getpixel((10, 10)) == (0, 0, 0)


def test_takeover_watch_runs_only_for_live_tasks_and_can_be_turned_off(monkeypatch, tmp_path: Path) -> None:
    from navya import cli
    from navya.config import Settings

    started: list[bool] = []

    class Fake:
        def __init__(self, token, notify, **_kw) -> None:
            self.token = token

        def start(self, interval: float = 0.05) -> None:
            started.append(True)

        def stop(self) -> None:
            started.append(False)

    monkeypatch.setattr("navya.takeover.TakeoverMonitor", Fake)
    settings = Settings(data_dir=tmp_path / "d")
    monkeypatch.setenv("NAVYA_TAKEOVER", "1")
    with cli.stop_controls(settings, watch_user=False):
        pass
    assert started == []
    with cli.stop_controls(settings, watch_user=True):
        pass
    assert started == [True, False]
    monkeypatch.setenv("NAVYA_TAKEOVER", "0")
    with cli.stop_controls(settings, watch_user=True):
        pass
    assert started == [True, False]


def test_window_overlay_follows_the_task(tmp_path: Path) -> None:
    import tkinter

    from navya.ui.app import NavyaApp

    from .test_ui import pump

    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        pytest.skip(f"no display: {exc}")
    root.withdraw()
    try:
        ui = NavyaApp(root, base_dir=tmp_path, ai_status=lambda: "x")
        assert ui.overlay.state() == "withdrawn"
        assert ui.overlay.attributes("-topmost") == 1
        ui._set_busy(True)
        assert ui.overlay.state() == "normal"
        ui._events.put(("log", ("-> workspace.list_files", "step")))
        pump(root, lambda: "workspace.list_files" in ui.overlay_text.get())
        ui._events.put(("log", ("Paused: you moved the mouse.", "warning")))
        pump(root, lambda: "Paused" in ui.overlay_text.get())
        ui.overlay_stop.invoke()
        ui._set_busy(False)
        assert ui.overlay.state() == "withdrawn"
    finally:
        root.destroy()


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows input APIs")
def test_real_input_readers_work() -> None:
    from navya.takeover import cursor_position, escape_down

    x, y = cursor_position()
    assert isinstance(x, int) and isinstance(y, int)
    assert escape_down() in (True, False)
