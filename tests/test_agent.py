from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from navya import cli
from navya.agent import Agent
from navya.controller import TaskController
from navya.planner import PlanningError
from navya.planners.model import CloudPlanner, ToolInfo
from navya.schemas import RiskLevel, TaskState

from .conftest import definition

TOOLS = [ToolInfo("test.echo", "echo", {"message": "string"})]


def turn(done: bool = False, answer: str = "", steps: list | None = None) -> str:
    return json.dumps({"done": done, "answer": answer, "steps": steps or []})


def step(message: str, name: str = "test.echo") -> dict:
    return {"name": name, "arguments": {"message": message}, "expected_outcome": "o"}


class Script:
    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.prompts.append((system, user))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def make(runtime_factory, model, *, risk=RiskLevel.READ_ONLY, max_turns=5, **kwargs):
    approver = kwargs.pop("approver", None)
    settings, registry, policy, audit = runtime_factory(**kwargs)
    registry.register(definition(risk=risk))
    controller = TaskController(settings, registry, policy, audit, approver=approver)
    return Agent(model, controller, TOOLS, max_turns=max_turns)


def test_agent_feeds_tool_results_back_and_answers(runtime_factory) -> None:
    model = Script(turn(steps=[step("RESULT-42")]), turn(done=True, answer="It said RESULT-42"))
    outcome = make(runtime_factory, model).run("say something")

    assert outcome.state is TaskState.COMPLETED
    assert outcome.answer == "It said RESULT-42"
    assert "RESULT-42" not in model.prompts[0][1]
    assert "RESULT-42" in model.prompts[1][1]
    assert "untrusted" in model.prompts[0][0].lower()
    assert [s.name for s in outcome.plan.steps] == ["test.echo"]


def test_agent_stops_at_turn_limit(runtime_factory) -> None:
    outcome = make(runtime_factory, Script(turn(steps=[step("x")])), max_turns=3).run("loop")
    assert outcome.state is TaskState.FAILED
    assert len(outcome.results) == 3


def test_agent_enforces_total_step_budget(runtime_factory) -> None:
    model = Script(turn(steps=[step("x")] * 3))
    outcome = make(runtime_factory, model, max_steps=4).run("loop")
    assert outcome.state is TaskState.FAILED
    assert len(outcome.results) == 3


@pytest.mark.parametrize(
    "reply", ["nonsense", turn(), turn(steps=[step("x", name="shell.run")])]
)
def test_agent_fails_closed_on_bad_model_output(runtime_factory, reply: str) -> None:
    outcome = make(runtime_factory, Script(reply)).run("g")
    assert outcome.state is TaskState.FAILED
    assert outcome.results == []
    assert outcome.error


def test_agent_actions_still_need_approval(runtime_factory) -> None:
    model = Script(turn(steps=[step("write me")]), turn(done=True, answer="done"))
    outcome = make(
        runtime_factory, model, risk=RiskLevel.LOCAL_WRITE, dry_run=False, approver=lambda _r: False
    ).run("g")
    assert outcome.state is TaskState.NEEDS_USER_INPUT
    assert len(model.prompts) == 1


def test_cloud_agent_needs_separate_opt_in_to_share_results() -> None:
    env = {"NAVYA_CLOUD_ENABLED": "1", "NAVYA_CLOUD_API_KEY": "k", "NAVYA_CLOUD_MODEL": "m"}
    with pytest.raises(PlanningError, match="NAVYA_CLOUD_SHARE_RESULTS"):
        CloudPlanner.from_env([], env=env, share_results=True)
    CloudPlanner.from_env([], env={**env, "NAVYA_CLOUD_SHARE_RESULTS": "1"}, share_results=True)


def test_cli_agent_without_a_model_explains_what_to_set(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NAVYA_OLLAMA_MODEL", raising=False)
    result = CliRunner().invoke(cli.app, ["agent", "hello"])
    assert result.exit_code == 1
    assert "NAVYA_OLLAMA_MODEL" in result.stdout


def test_cli_agent_runs_with_a_model(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    reply = turn(done=True, answer="Hello from the model")
    monkeypatch.setattr(cli, "make_model", lambda _kind, _tools: Script(reply))
    result = CliRunner().invoke(cli.app, ["agent", "hello"])
    assert result.exit_code == 0
    assert "Hello from the model" in result.stdout


def test_doctor_reports_intelligence_without_printing_keys(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "ollama_models", lambda: None)
    monkeypatch.setenv("NAVYA_CLOUD_API_KEY", "sk-should-not-print")
    result = CliRunner().invoke(cli.app, ["doctor"])
    assert result.exit_code == 0
    assert "rules" in result.stdout.lower()
    assert "not reachable" in result.stdout.lower()
    assert "sk-should-not-print" not in result.stdout
