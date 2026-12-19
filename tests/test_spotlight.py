"""Spotlight: shows on screen what Navya is about to do (dims the screen, rings the target)."""

from __future__ import annotations

import pytest

from navya.spotlight import Spotlight, caption_for, frame_for

SCREEN = (0, 0, 1920, 1080)


def test_the_ring_pads_the_target_and_the_caption_sits_below_it() -> None:
    frame = frame_for((100, 200, 300, 240), SCREEN, caption_size=(400, 50))
    assert frame.ring == (92, 192, 308, 248)
    assert frame.cutout == frame.ring
    left, top = frame.caption_at
    assert top == 248 + 30 and left == 16  # centred under the ring, kept on screen


def test_the_caption_goes_above_a_target_near_the_bottom() -> None:
    frame = frame_for((800, 1000, 1000, 1040), SCREEN, caption_size=(300, 50))
    assert frame.caption_at[1] + 50 <= frame.ring[1]
    assert frame.caption_at[0] == 900 - 150


def test_targets_are_clamped_to_the_screen() -> None:
    frame = frame_for((-50, -20, 40, 30), SCREEN, caption_size=(200, 40))
    assert frame.ring[0] >= 0 and frame.ring[1] >= 0


def test_without_a_target_only_the_caption_shows_near_the_top() -> None:
    frame = frame_for(None, SCREEN, caption_size=(500, 50))
    assert frame.ring is None and frame.cutout is None
    assert frame.caption_at == (710, 72)


@pytest.mark.parametrize("tool, arguments, caption", [
    ("desktop.click", {"window_title": "Untitled - Notepad", "control_name": "Save"},
     "Clicking “Save” in Notepad"),
    ("desktop.type_text", {"window_title": "Timesheet", "control_name": "Hours", "text": "3"},
     "Typing “3” into Hours"),
    ("desktop.press_keys", {"window_title": "Writer", "keys": ["Ctrl+A", "Delete"]},
     "Pressing Ctrl+A, Delete"),
    ("desktop.open_app", {"app": "calculator"}, "Opening Calculator"),
    ("messaging.whatsapp_send", {"contact": "Mom", "text": "reaching at 7"},
     "Sending “reaching at 7” to Mom on WhatsApp"),
    ("messaging.whatsapp_read_chat", {"contact": "Mom", "count": 10},
     "Reading your WhatsApp chat with Mom"),
    ("workspace.create_text_file", {"relative_path": "plan.md", "content": "x" * 500},
     "Writing plan.md"),
    ("browser.read_page", {"url": "https://docs.example.org/start?q=1"},
     "Reading docs.example.org"),
    ("screen.read_text", {}, "Reading the screen, on this PC"),
    ("schedule.add_reminder", {"message": "call the bank", "when": "at 5"},
     "Setting a reminder: call the bank, at 5"),
    ("some.new_tool", {"thing": "x"}, "New tool x"),
])
def test_captions_say_what_happens_in_plain_words(tool: str, arguments: dict, caption: str) -> None:
    assert caption_for(tool, arguments) == caption


def test_long_values_are_shortened() -> None:
    text = caption_for("desktop.type_text", {"window_title": "W", "control_name": "Body",
                                              "text": "word " * 40})
    assert len(text) <= 80 and "…" in text


class View:
    def __init__(self) -> None:
        self.shown: list[tuple] = []
        self.hidden = 0

    def show(self, frame, caption: str, tone: str) -> None:
        self.shown.append((frame, caption, tone))

    def hide(self) -> None:
        self.hidden += 1


def spotlight(**kwargs) -> tuple[Spotlight, View, list[float]]:
    view, slept = View(), []
    return Spotlight(view, screen=lambda: SCREEN, sleep=slept.append, **kwargs), view, slept


def test_a_step_shows_its_caption_and_a_target_adds_the_ring_with_a_beat() -> None:
    light, view, slept = spotlight(beat=0.5)
    light.step("desktop.click", {"window_title": "Notepad", "control_name": "Save"})
    assert view.shown[-1][0].ring is None and view.shown[-1][1] == "Clicking “Save” in Notepad"
    light.target((100, 200, 300, 240))
    frame, caption, tone = view.shown[-1]
    assert frame.ring == (92, 192, 308, 248) and caption == "Clicking “Save” in Notepad"
    assert tone == "act" and slept == [0.5]


def test_sends_and_private_reads_are_shown_in_their_own_tone() -> None:
    light, view, _ = spotlight()
    light.step("messaging.whatsapp_send", {"contact": "Mom", "text": "hi"})
    assert view.shown[-1][2] == "send"
    light.step("messaging.whatsapp_read_chat", {"contact": "Mom"})
    assert view.shown[-1][2] == "private"


def test_finishing_hides_everything_and_a_disabled_spotlight_does_nothing() -> None:
    light, view, _ = spotlight()
    light.step("screen.read_text", {})
    light.finish()
    assert view.hidden == 1
    off, view, slept = spotlight(enabled=False)
    off.step("screen.read_text", {})
    off.target((0, 0, 10, 10))
    assert view.shown == [] and slept == []


def test_a_broken_view_never_breaks_the_task() -> None:
    class Broken(View):
        def show(self, *_a) -> None:
            raise RuntimeError("display gone")

    light = Spotlight(Broken(), screen=lambda: SCREEN, sleep=lambda _s: None)
    light.step("screen.read_text", {})
    light.target((1, 2, 3, 4))  # no exception


def test_navyas_own_screen_captures_hide_the_overlay_first() -> None:
    from navya import capture_guard

    calls: list[str] = []
    token = capture_guard.register(lambda: calls.append("hide"), lambda: calls.append("show"))
    try:
        with capture_guard.hidden():
            calls.append("capture")
            with capture_guard.hidden():  # nested captures hide once
                calls.append("capture")
    finally:
        capture_guard.unregister(token)
    assert calls == ["hide", "capture", "capture", "show"]
    with capture_guard.hidden():
        pass  # nothing registered: still fine


def test_the_controller_announces_each_step_before_it_runs(runtime_factory) -> None:
    from navya.controller import TaskController
    from navya.schemas import TaskPlan, ToolCall

    from .conftest import definition

    settings, registry, policy, audit = runtime_factory()
    registry.register(definition())
    controller = TaskController(settings, registry, policy, audit)
    seen: list[tuple[str, dict]] = []
    controller.step_hooks.append(lambda tool, args: seen.append((tool, args)))
    controller.run(TaskPlan(goal="say hi", summary="s", steps=[
        ToolCall(name="test.echo", arguments={"message": "hi"}, expected_outcome="o")]))
    assert seen == [("test.echo", {"message": "hi"})]


def test_desktop_actions_report_their_target_rectangle() -> None:
    from navya.evals.fakes import FakeDesktop
    from navya.tools.desktop import DesktopService

    desktop = FakeDesktop(extra_apps=True)
    service = DesktopService(desktop, is_admin=lambda: False, wait_seconds=0)
    targets: list = []
    service.on_target = targets.append
    title = service.open_app("notepad")["window_title"]
    service.type_text(title, "Text editor", "hello")
    assert targets and all(len(t) == 4 for t in targets if t is not None)


def test_every_screen_capture_in_navya_hides_the_overlays() -> None:
    import re
    from pathlib import Path

    import navya

    root = Path(navya.__file__).parent
    for path in root.rglob("*.py"):
        lines = path.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines):
            if re.search(r"ImageGrab\.grab\(|session\.grab\(", line):
                before = "\n".join(lines[max(0, number - 3):number])
                assert "capture_guard.hidden()" in before, f"{path.name}:{number + 1}"


def test_several_targets_in_one_step_get_a_quick_beat() -> None:
    light, _view, slept = spotlight(beat=0.8)
    light.step("desktop.enter_on_keypad", {"window_title": "Calculator", "keys": "12+3="})
    for _ in range(3):
        light.target((0, 0, 50, 50))
    assert slept == [0.8, 0.2, 0.2]


def test_window_tasks_hook_the_spotlight_onto_desktop_and_whatsapp(tmp_path) -> None:
    from navya.ui.session import UiSession

    class Light:
        def step(self, *_a) -> None: ...
        def target(self, _rect) -> None: ...
        def finish(self) -> None: ...

    light = Light()
    controller = UiSession(lambda *_a: None, lambda _r: True, base_dir=tmp_path,
                           spotlight=light)._controller(live=True)
    assert controller.desktop.on_target == light.target
    assert controller.whatsapp.on_target == light.target
    assert light.step in controller.step_hooks


def test_terminal_spotlight_thread_exits_cleanly() -> None:
    import subprocess
    import sys

    code = (
        "import time\n"
        "from navya.ui.spotlight_thread import BackgroundSpotlight\n"
        "b = BackgroundSpotlight(); light = b.start()\n"
        "if light is not None:\n"
        "    light.beat = 0\n"
        "    light.step('desktop.click', {'window_title': 'Calculator', 'control_name': 'Seven'})\n"
        "    light.target((10, 10, 60, 40)); time.sleep(0.2)\n"
        "b.stop(); assert not b._thread.is_alive()\n"
        "print('clean')\n"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         check=False)
    assert run.returncode == 0, run.stderr
    assert "clean" in run.stdout and "Tcl_AsyncDelete" not in run.stderr
