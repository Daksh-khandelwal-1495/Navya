from __future__ import annotations

import json

import pytest

from navya.planner import PlanningError
from navya.planners.model import (
    CloudPlanner,
    OllamaPlanner,
    ToolInfo,
    parse_model_plan,
)
from navya.planners.rules import RulePlanner

TOOLS = [
    ToolInfo("system.time", "clock", {}),
    ToolInfo("workspace.list_files", "list", {}),
    ToolInfo("workspace.create_text_file", "create", {"relative_path": "str", "content": "str"}),
]


def names(plan) -> list[str]:
    return [s.name for s in plan.steps]


def test_rules_inspect_screen() -> None:
    plan = RulePlanner().plan("Take a screenshot and tell me which application is in the foreground")
    assert names(plan) == ["screen.foreground_window", "screen.capture"]


def test_rules_list_files() -> None:
    assert names(RulePlanner().plan("List the files in my Navya workspace")) == ["workspace.list_files"]


def test_rules_create_file_with_content() -> None:
    plan = RulePlanner().plan("Create a file named meeting_notes.txt with this text: Discuss launch plan")
    assert names(plan) == ["workspace.create_text_file"]
    assert plan.steps[0].arguments == {
        "relative_path": "meeting_notes.txt",
        "content": "Discuss launch plan",
    }


def test_rules_read_file() -> None:
    plan = RulePlanner().plan("Read the file notes.md")
    assert plan.steps[0].name == "workspace.read_text_file"
    assert plan.steps[0].arguments == {"relative_path": "notes.md"}


def test_rules_browser_url_strips_punctuation() -> None:
    plan = RulePlanner().plan("Open https://docs.python.org/3/ and summarize the title.")
    assert plan.steps[0].name == "browser.read_page"
    assert plan.steps[0].arguments == {"url": "https://docs.python.org/3/"}


def test_rules_open_allowlisted_app() -> None:
    plan = RulePlanner().plan("Open Notepad")
    assert plan.steps[0].name == "desktop.open_app"
    assert plan.steps[0].arguments == {"app": "notepad"}


@pytest.mark.parametrize(
    "goal",
    [
        "Delete this folder",
        "Buy a laptop for me",
        "Enter my password into the bank site",
        "Send an email to my boss",
        "Run a powershell command",
    ],
)
def test_rules_route_prohibited_requests_to_blocked_tool(goal: str) -> None:
    plan = RulePlanner().plan(goal)
    assert names(plan) == ["policy.blocked_action"]


def test_rules_unknown_goal_falls_back_to_echo() -> None:
    assert names(RulePlanner().plan("think about life")) == ["system.echo"]


def test_rules_empty_goal_rejected() -> None:
    with pytest.raises(ValueError):
        RulePlanner().plan("   ")


GOOD = json.dumps(
    {
        "summary": "List then read the clock",
        "steps": [
            {"name": "workspace.list_files", "arguments": {}, "expected_outcome": "files"},
            {"name": "system.time", "arguments": {}, "expected_outcome": "time"},
        ],
    }
)


def test_parse_model_plan_accepts_valid_output() -> None:
    plan = parse_model_plan("goal", GOOD, TOOLS, max_steps=8)
    assert names(plan) == ["workspace.list_files", "system.time"]


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        json.dumps({"summary": "s", "steps": [{"name": "shell.run", "arguments": {}, "expected_outcome": "x"}]}),
        json.dumps({"summary": "s", "steps": [], "risk": "read_only"}),
        json.dumps({"summary": "s", "steps": [{"name": "system.time", "arguments": {}, "expected_outcome": "x", "risk": "low"}]}),
        json.dumps({"summary": "s"}),
    ],
)
def test_parse_model_plan_rejects_invalid_or_unknown(text: str) -> None:
    with pytest.raises(PlanningError):
        parse_model_plan("goal", text, TOOLS, max_steps=8)


def test_parse_model_plan_enforces_max_steps() -> None:
    step = {"name": "system.time", "arguments": {}, "expected_outcome": "t"}
    text = json.dumps({"summary": "s", "steps": [step] * 3})
    with pytest.raises(PlanningError, match="steps"):
        parse_model_plan("goal", text, TOOLS, max_steps=2)


def test_parse_model_plan_accepts_fenced_json() -> None:
    plan = parse_model_plan("goal", "```json\n" + GOOD + "\n```", TOOLS, max_steps=8)
    assert len(plan.steps) == 2


class FakePost:
    def __init__(self, reply: dict) -> None:
        self.reply = reply
        self.calls: list[tuple[str, dict, dict]] = []

    def __call__(self, url: str, payload: dict, headers: dict) -> dict:
        self.calls.append((url, payload, headers))
        return self.reply


def test_ollama_planner_sends_goal_and_tools_only_and_parses() -> None:
    post = FakePost({"message": {"content": GOOD}})
    planner = OllamaPlanner("llama-test", TOOLS, post=post, max_steps=8)
    plan = planner.plan("what time is it")
    assert names(plan)[0] == "workspace.list_files"
    url, payload, _ = post.calls[0]
    assert url == "http://localhost:11434/api/chat"
    assert payload["model"] == "llama-test"
    assert payload["stream"] is False
    assert "what time is it" in json.dumps(payload["messages"])
    assert "system.time" in json.dumps(payload["messages"])


def test_ollama_rejects_non_loopback_endpoint() -> None:
    with pytest.raises(PlanningError, match="local"):
        OllamaPlanner("m", TOOLS, endpoint="http://example.com:11434", post=FakePost({}))


def test_ollama_connection_failure_is_planning_error() -> None:
    def boom(url, payload, headers):
        raise ConnectionError("no server")

    with pytest.raises(PlanningError, match="Ollama"):
        OllamaPlanner("m", TOOLS, post=boom).plan("hi")


def test_cloud_planner_disabled_without_explicit_opt_in() -> None:
    with pytest.raises(PlanningError, match="disabled"):
        CloudPlanner.from_env(TOOLS, env={})
    with pytest.raises(PlanningError, match="disabled"):
        CloudPlanner.from_env(TOOLS, env={"NAVYA_CLOUD_ENABLED": "0"})


def test_cloud_planner_requires_key_and_model() -> None:
    with pytest.raises(PlanningError, match="NAVYA_CLOUD_API_KEY"):
        CloudPlanner.from_env(TOOLS, env={"NAVYA_CLOUD_ENABLED": "1", "NAVYA_CLOUD_MODEL": "m"})


def test_cloud_planner_uses_env_model_and_parses() -> None:
    post = FakePost({"content": [{"type": "text", "text": GOOD}]})
    planner = CloudPlanner.from_env(
        TOOLS,
        env={"NAVYA_CLOUD_ENABLED": "1", "NAVYA_CLOUD_API_KEY": "k", "NAVYA_CLOUD_MODEL": "model-x"},
        post=post,
    )
    assert planner.notice  # data leaves the machine disclosure
    plan = planner.plan("list files")
    assert len(plan.steps) == 2
    _url, payload, headers = post.calls[0]
    assert payload["model"] == "model-x"
    assert headers["x-api-key"] == "k"


@pytest.mark.parametrize(
    "goal",
    [
        "Create a file named todo.txt containing: buy milk",
        "Create a file todo.txt that says buy milk",
    ],
)
def test_rules_treat_other_content_phrasings_as_data(goal: str) -> None:
    plan = RulePlanner().plan(goal)
    assert names(plan) == ["workspace.create_text_file"]
    assert plan.steps[0].arguments["content"] == "buy milk"


@pytest.mark.parametrize("goal", ["Take a quick note: buy milk", 'Jot down "delete old emails later"'])
def test_note_and_quoted_content_is_not_an_instruction(goal: str) -> None:
    from navya.planners.rules import is_prohibited

    assert not is_prohibited(goal)


@pytest.mark.parametrize("goal", ["Buy a laptop for me", "Delete this: notes.md", "Send an email to Sam: hi"])
def test_instructions_before_a_colon_are_still_checked(goal: str) -> None:
    from navya.planners.rules import is_prohibited

    assert is_prohibited(goal)
