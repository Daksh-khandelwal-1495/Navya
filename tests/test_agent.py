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

    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        self.schema = schema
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
    model = Script(*[turn(steps=[step(str(n))]) for n in range(5)])
    outcome = make(runtime_factory, model, max_turns=3).run("loop")
    assert outcome.state is TaskState.FAILED
    assert len(outcome.results) == 2  # the last turn may only answer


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


def test_agent_constrains_output_to_real_tool_names_and_arguments(runtime_factory) -> None:
    model = Script(turn(done=True, answer="a"))
    make(runtime_factory, model).run("g")
    options = model.schema["properties"]["steps"]["items"]["anyOf"]
    assert [o["properties"]["name"]["enum"] for o in options] == [["test.echo"]]
    assert options[0]["properties"]["arguments"]["required"] == ["message"]


def test_agent_lets_model_correct_an_invalid_reply(runtime_factory) -> None:
    model = Script(turn(steps=[step("x", name="Read notes.md")]), turn(done=True, answer="fixed"))
    outcome = make(runtime_factory, model).run("g")
    assert outcome.state is TaskState.COMPLETED
    assert outcome.answer == "fixed"
    assert "unknown tool" in model.prompts[1][1]
    assert outcome.results == []


def test_agent_gives_up_after_two_corrections(runtime_factory) -> None:
    model = Script("nonsense")
    outcome = make(runtime_factory, model).run("g")
    assert outcome.state is TaskState.FAILED
    assert len(model.prompts) == 3


def test_ollama_sends_schema_and_deterministic_options() -> None:
    from navya.planners.model import OllamaPlanner

    sent: list[dict] = []

    def post(_url, payload, _headers):
        sent.append(payload)
        return {"message": {"content": "{}"}}

    OllamaPlanner("m", [], post=post).complete("s", "u", schema={"type": "object"})
    assert sent[0]["format"] == {"type": "object"}
    assert sent[0]["options"] == {"temperature": 0, "num_ctx": 8192}


@pytest.mark.parametrize("goal", ["Delete notes.md", "Send an email to Sam"])
def test_agent_refuses_prohibited_goals_without_asking_the_model(runtime_factory, goal: str) -> None:
    from navya.tools.system import register_policy_tools

    model = Script(turn(done=True, answer="Done, deleted."))
    agent = make(runtime_factory, model)
    register_policy_tools(agent.controller.registry)
    outcome = agent.run(goal)
    assert outcome.state is TaskState.FAILED
    assert "prohibited" in (outcome.error or "")
    assert outcome.answer == ""
    assert model.prompts == []


def test_agent_never_reruns_an_identical_step_and_forces_an_answer(runtime_factory) -> None:
    model = Script(turn(steps=[step("x")]), turn(steps=[step("x")]), turn(done=True, answer="a"))
    outcome = make(runtime_factory, model).run("g")
    assert outcome.state is TaskState.COMPLETED
    assert len(outcome.results) == 1
    assert model.schema["properties"]["steps"] == {"type": "array", "maxItems": 0}
    assert model.schema["properties"]["done"] == {"type": "boolean", "enum": [True]}


def test_agent_can_recover_from_a_failed_step(runtime_factory) -> None:
    model = Script(turn(steps=[step("boom")]), turn(done=True, answer="that file is missing"))
    settings, registry, policy, audit = runtime_factory()

    def fail(_a):
        raise ValueError("does not exist")

    registry.register(definition(handler=fail))
    outcome = Agent(model, TaskController(settings, registry, policy, audit), TOOLS).run("g")
    assert outcome.state is TaskState.COMPLETED
    assert "does not exist" in model.prompts[1][1]
    assert outcome.results[0].success is False


def test_cli_agent_states_what_really_changed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "make_model", lambda _k, _t: Script(turn(done=True, answer="I saved it")))
    result = CliRunner().invoke(cli.app, ["agent", "save a note"])
    assert "Dry run: nothing on this computer was changed." in result.stdout


def test_cli_hides_model_claims_when_a_step_was_skipped(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    write = {
        "name": "workspace.create_text_file",
        "arguments": {"relative_path": "a.txt", "content": "x"},
        "expected_outcome": "o",
    }
    model = Script(turn(steps=[write]), turn(done=True, answer="The file has been created"))
    monkeypatch.setattr(cli, "make_model", lambda _k, _t: model)
    result = CliRunner().invoke(cli.app, ["agent", "save a note"])
    assert "has been created" not in result.stdout
    assert "Not done (dry run): workspace.create_text_file" in result.stdout
    assert "--live" in result.stdout


def test_agent_takes_small_turns_within_the_remaining_budget(runtime_factory) -> None:
    model = Script(turn(steps=[step("a"), step("b")]), turn(done=True, answer="a"))
    make(runtime_factory, model, max_steps=8).run("g")
    assert model.schema["properties"]["steps"]["maxItems"] == 3
    model = Script(turn(steps=[step("a"), step("b")]), turn(done=True, answer="a"))
    make(runtime_factory, model, max_steps=3).run("g")
    assert model.schema["properties"]["steps"]["maxItems"] == 1


def test_only_single_clicks_and_typing_may_repeat(runtime_factory) -> None:
    model = Script(turn(steps=[step("1")]), turn(steps=[step("1")]), turn(done=True, answer="a"))
    outcome = make(
        runtime_factory, model, risk=RiskLevel.INTERACTIVE, dry_run=False, approver=lambda _r: True
    ).run("g")
    assert len(outcome.results) == 1


@pytest.mark.parametrize(
    "goal, offered",
    [
        ("what time is it", {"system.time"}),
        ("read https://example.com/x", {"system.time", "browser.read_page"}),
        ("open Calculator and add", {"system.time", "desktop.click", "desktop.open_app"}),
    ],
)
def test_agent_only_offers_tools_that_could_work(goal: str, offered: set[str]) -> None:
    from navya.agent import relevant_tools

    names = ("system.time", "browser.read_page", "desktop.click", "desktop.open_app")
    tools = [ToolInfo(n, "d", {}) for n in names]
    assert {t.name for t in relevant_tools(goal, tools)} == offered
