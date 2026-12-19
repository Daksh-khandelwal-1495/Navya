"""Phase 9: auto-resume after takeover, saved preferences, custom instructions, pointer glide."""

from __future__ import annotations

import json
from pathlib import Path

from navya.controller import CancellationToken
from navya.takeover import TakeoverMonitor


class Inputs:
    def __init__(self) -> None:
        self.cursor = (100, 100)
        self.now = 0.0


def monitor(token, inputs, notes, auto_resume=None) -> TakeoverMonitor:
    return TakeoverMonitor(token, notify=notes.append, cursor=lambda: inputs.cursor,
                           esc_down=lambda: False, clock=lambda: inputs.now,
                           auto_resume=auto_resume)


def take_over(m, inputs) -> None:
    m.poll_once()
    inputs.cursor = (400, 300)
    m.poll_once()


def test_auto_resume_carries_on_once_the_mouse_is_still() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes, auto_resume=3.0)
    take_over(m, inputs)
    assert token.paused and "3 s" in notes[0]
    inputs.now = 2.0
    inputs.cursor = (420, 300)  # still moving: the countdown restarts
    m.poll_once()
    inputs.now = 4.5
    m.poll_once()
    assert token.paused
    inputs.now = 5.1
    m.poll_once()
    assert not token.paused and "carry" in notes[-1].lower()


def test_without_auto_resume_you_resume_yourself() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes)
    take_over(m, inputs)
    inputs.now = 60.0
    m.poll_once()
    assert token.paused


def test_a_pause_you_pressed_is_never_auto_resumed() -> None:
    token, inputs, notes = CancellationToken(), Inputs(), []
    m = monitor(token, inputs, notes, auto_resume=3.0)
    m.poll_once()
    token.pause()  # the Pause button, not the mouse
    inputs.now = 30.0
    m.poll_once()
    assert token.paused


def test_preferences_are_saved_and_survive_a_bad_file(tmp_path: Path) -> None:
    from navya.prefs import Preferences

    prefs = Preferences(tmp_path / "ui.json")
    assert prefs.theme == "dark" and prefs.instructions == "" and not prefs.auto_resume
    assert prefs.pointer_speed == "normal"
    prefs.update(theme="light", instructions="Call me Daksh. Keep answers short.",
                 auto_resume=True, pointer_speed="slow")
    again = Preferences(tmp_path / "ui.json")
    assert (again.theme, again.auto_resume, again.pointer_speed) == ("light", True, "slow")
    assert again.instructions.startswith("Call me")
    (tmp_path / "ui.json").write_text("{broken", encoding="utf-8")
    assert Preferences(tmp_path / "ui.json").theme == "dark"
    (tmp_path / "ui.json").write_text(json.dumps({"pointer_speed": "warp"}), encoding="utf-8")
    assert Preferences(tmp_path / "ui.json").pointer_speed == "normal"


def test_custom_instructions_reach_the_agent_as_preferences(runtime_factory) -> None:
    from navya.agent import Agent
    from navya.controller import TaskController
    from navya.planners.model import ToolInfo

    from .conftest import definition

    prompts = []

    class Model:
        def complete(self, system, user, schema=None):
            prompts.append(system)
            return json.dumps({"done": True, "answer": "ok", "steps": []})

    settings, registry, policy, audit = runtime_factory()
    registry.register(definition())
    controller = TaskController(settings, registry, policy, audit)
    Agent(Model(), controller, [ToolInfo("test.echo", "echo", {"message": "string"})],
          instructions="Keep answers short.").run("hi")
    assert "Keep answers short." in prompts[0]
    assert "never permission" in prompts[0].lower()  # preferences, not approvals


def test_pointer_glides_in_small_steps() -> None:
    from navya.tools.desktop import glide_path

    path = glide_path((0, 0), (300, 100), seconds=0.3, fps=50)
    assert len(path) == 15 and path[-1] == (300, 100)
    assert all(0 <= x <= 300 and 0 <= y <= 100 for x, y in path)
    assert glide_path((0, 0), (300, 100), seconds=0.0) == [(300, 100)]
