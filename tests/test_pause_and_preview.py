from __future__ import annotations

import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from navya.cli import app
from navya.controller import CancellationToken, TaskController
from navya.schemas import TaskPlan, TaskState, ToolCall

from .conftest import definition


def two_step_plan() -> TaskPlan:
    step = ToolCall(name="test.echo", arguments={"message": "m"}, expected_outcome="o")
    return TaskPlan(goal="g", summary="s", steps=[step, step])


def test_pause_file_holds_the_task_until_removed(runtime_factory, tmp_path: Path) -> None:
    pause = tmp_path / "PAUSE"
    pause.write_text("")
    settings, registry, policy, audit = runtime_factory(pause_timeout=3.0)
    registry.register(definition())
    token = CancellationToken(pause_file=pause)
    threading.Timer(0.3, pause.unlink).start()
    seen: list[str] = []

    result = TaskController(settings, registry, policy, audit, observer=seen.append).run(
        two_step_plan(), token
    )

    assert result.state is TaskState.COMPLETED
    assert any("Paused" in line for line in seen)
    assert any("Resumed" in line for line in seen)


def test_stop_file_ends_a_paused_task(runtime_factory, tmp_path: Path) -> None:
    pause, stop = tmp_path / "PAUSE", tmp_path / "STOP"
    pause.write_text("")
    settings, registry, policy, audit = runtime_factory(pause_timeout=3.0)
    registry.register(definition())
    threading.Timer(0.2, lambda: stop.write_text("")).start()

    result = TaskController(settings, registry, policy, audit).run(
        two_step_plan(), CancellationToken(stop_file=stop, pause_file=pause)
    )

    assert result.state is TaskState.CANCELLED


def test_observer_sees_each_step_before_it_runs(runtime_factory) -> None:
    order: list[str] = []
    settings, registry, policy, audit = runtime_factory()
    registry.register(definition(handler=lambda _a: order.append("ran") or {}))

    TaskController(settings, registry, policy, audit, observer=order.append).run(two_step_plan())

    assert order[0].startswith("-> test.echo")
    assert order[1] == "ran"
    assert order[2].startswith("-> test.echo")


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def invoke(args, input=None):
    return CliRunner().invoke(app, args, input=input)


def test_run_shows_the_plan_before_asking_to_go_live(in_tmp: Path) -> None:
    out = invoke(
        ["run", "Create a file named a.txt with text: hi", "--live"], input="nope\n"
    ).stdout
    assert "Plan (1 step)" in out
    assert out.index("1. workspace.create_text_file") < out.index("Type LIVE")
    assert not (in_tmp / "data" / "workspace" / "a.txt").exists()


def test_preview_does_not_print_secrets(in_tmp: Path) -> None:
    out = invoke(["run", "Read https://example.com/?q=sk-abcdefghijklmnop1234 page"], input="").stdout
    assert "sk-abcdefghijklmnop1234" not in out.split("Navya run")[0]


def test_pause_and_resume_commands(in_tmp: Path) -> None:
    flag = in_tmp / "data" / "PAUSE"
    assert invoke(["pause"]).exit_code == 0
    assert flag.exists()
    assert invoke(["resume"]).exit_code == 0
    assert not flag.exists()
    invoke(["pause"])
    # a pause left over from earlier must not hang the next task
    assert invoke(["call", "system.time"]).exit_code == 0
    assert not flag.exists()
