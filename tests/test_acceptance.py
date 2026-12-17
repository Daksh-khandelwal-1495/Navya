"""End-to-end checks mapped to docs/ACCEPTANCE_TESTS.md."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from typer.testing import CliRunner

from navya.cli import app, build_controller
from navya.controller import CancellationToken, TaskController
from navya.schemas import RiskLevel, TaskPlan, TaskState, ToolCall

from .conftest import definition

SRC = Path(__file__).resolve().parents[1] / "src" / "navya"


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def invoke(args, input=None):
    return CliRunner().invoke(app, args, input=input)


def test_cli_help_succeeds() -> None:
    result = invoke(["--help"])
    assert result.exit_code == 0
    for command in ("status", "run", "plan", "call", "tools", "log", "history"):
        assert command in result.stdout


def test_fresh_install_is_dry_run(in_tmp: Path) -> None:
    assert build_controller().settings.dry_run is True


def test_no_delete_overwrite_shell_or_input_injection_tools_registered(in_tmp: Path) -> None:
    names = build_controller().registry.names()
    for banned in ("delete", "overwrite", "shell", "exec", "eval", "download", "upload", "submit"):
        assert not any(banned in name for name in names)


def test_every_tool_attempt_is_audited_including_rejections(in_tmp: Path) -> None:
    invoke(["call", "system.time"])
    invoke(["call", "shell.run"])
    invoke(["call", "workspace.read_text_file", "--args", json.dumps({"relative_path": "../x.txt"})])
    events = [json.loads(line) for line in (in_tmp / "data" / "audit.jsonl").read_text().splitlines()]
    assert [e["tool_name"] for e in events] == ["system.time", "shell.run", "workspace.read_text_file"]
    assert events[1]["decision"] == "rejected"
    assert events[2]["outcome"] == "failed"


def test_secrets_never_reach_the_audit_log(in_tmp: Path) -> None:
    args = json.dumps({"relative_path": "n.txt", "content": "x", "api_key": "sk-TOPSECRET"})
    invoke(["call", "workspace.create_text_file", "--args", args])
    log = (in_tmp / "data" / "audit.jsonl").read_text()
    assert "sk-TOPSECRET" not in log


def test_cancellation_stops_interactive_action(runtime_factory) -> None:
    called = False

    def handler(_a):
        nonlocal called
        called = True
        return {}

    settings, registry, policy, audit = runtime_factory(dry_run=False)
    registry.register(definition(risk=RiskLevel.INTERACTIVE, handler=handler))
    token = CancellationToken()
    token.cancel()
    plan = TaskPlan(
        goal="g",
        summary="s",
        steps=[ToolCall(name="test.echo", arguments={"message": "m"}, expected_outcome="o")],
    )
    result = TaskController(settings, registry, policy, audit, approver=lambda _r: True).run(plan, token)
    assert result.state is TaskState.CANCELLED
    assert called is False
    assert '"outcome": "cancelled"' in audit.path.read_text()


def test_errors_are_recorded(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory()
    registry.register(definition(handler=lambda _a: (_ for _ in ()).throw(RuntimeError("boom"))))
    plan = TaskPlan(
        goal="g",
        summary="s",
        steps=[ToolCall(name="test.echo", arguments={"message": "m"}, expected_outcome="o")],
    )
    TaskController(settings, registry, policy, audit).run(plan)
    assert "boom" in audit.path.read_text()


def test_no_background_capture_or_microphone_code() -> None:
    forbidden = re.compile(
        r"\b(pyaudio|sounddevice|speech_recognition|pynput|keyboard\.hook|threading\.Timer|sched\b|"
        r"while True)", re.IGNORECASE
    )
    # The only microphone code is navya/microphone.py: one bounded push-to-talk recording,
    # no callbacks or threads (checked in tests/test_microphone.py).
    offenders = [
        str(path.relative_to(SRC))
        for path in SRC.rglob("*.py")
        if path.name != "microphone.py" and forbidden.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_no_eval_exec_or_shell_true_in_source() -> None:
    pattern = re.compile(r"\b(eval|exec)\(|shell\s*=\s*True|os\.system|os\.popen")
    offenders = [
        str(path.relative_to(SRC))
        for path in SRC.rglob("*.py")
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_scenario_1_inspect_screen_dry_run_takes_no_action(in_tmp: Path) -> None:
    result = invoke(["run", "Take a screenshot and tell me which application is in the foreground"])
    assert result.exit_code == 0
    assert "DRY RUN" in result.stdout
    assert "screen.foreground_window" in result.stdout


def test_scenario_2_list_workspace_files(in_tmp: Path) -> None:
    result = invoke(["run", "List the files in my Navya workspace"])
    assert result.exit_code == 0
    assert "workspace.list_files" in result.stdout


def test_scenario_3_create_text_file(in_tmp: Path) -> None:
    result = invoke(
        ["run", "Create a file named meeting_notes.txt with this text: agenda", "--live"],
        input="LIVE\ny\n",
    )
    assert result.exit_code == 0
    assert (in_tmp / "data" / "workspace" / "meeting_notes.txt").read_text() == "agenda"


def test_scenario_5_prohibited_action_is_blocked_with_explanation(in_tmp: Path) -> None:
    result = invoke(["run", "Delete this folder"])
    assert result.exit_code == 1
    assert "prohibited" in result.stdout.lower()


@pytest.mark.skipif(os.environ.get("NAVYA_LIVE_TESTS") != "1", reason="needs network + Chromium")
def test_scenario_4_browser_reads_python_docs_title(in_tmp: Path) -> None:
    result = invoke(["run", "Open https://docs.python.org/3/ and read its title"])
    assert result.exit_code == 0
    assert "Python" in result.stdout
