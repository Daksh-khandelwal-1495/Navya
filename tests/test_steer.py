"""Steer while working: a follow-up typed during a task reaches the agent at its next turn."""

from __future__ import annotations

import json
from dataclasses import replace

from navya.agent import Agent
from navya.controller import CancellationToken, TaskController
from navya.planners.model import ToolInfo
from navya.schemas import RiskLevel, TaskState

from .conftest import definition

TOOLS = [ToolInfo("test.echo", "echo", {"message": "string"})]


def turn(done: bool = False, answer: str = "", steps: list | None = None) -> str:
    return json.dumps({"done": done, "answer": answer, "steps": steps or []})


def step(message: str) -> dict:
    return {"name": "test.echo", "arguments": {"message": message}, "expected_outcome": "o"}


class Script:
    """Replies in order; ``during`` runs while the model 'thinks' on a given call."""

    def __init__(self, *replies: str, during: dict | None = None) -> None:
        self.replies, self.during = list(replies), during or {}
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        self.prompts.append((system, user))
        if action := self.during.get(len(self.prompts)):
            action()
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def agent(runtime_factory, model, goal_bound: bool = False) -> Agent:
    settings, registry, policy, audit = runtime_factory()
    tool = definition(risk=RiskLevel.READ_ONLY)
    registry.register(replace(tool, goal_bound_fields=("message",)) if goal_bound else tool)
    return Agent(model, TaskController(settings, registry, policy, audit), TOOLS)


def test_tokens_carry_notes_once() -> None:
    token = CancellationToken()
    assert not token.accepts_notes
    token.add_note("  use the  other file ")
    assert token.take_notes() == ["use the other file"] and token.take_notes() == []
    token.add_note("")
    assert token.take_notes() == []


def test_a_note_reaches_the_model_at_its_next_turn(runtime_factory) -> None:
    token = CancellationToken()
    model = Script(turn(steps=[step("first")]), turn(done=True, answer="ok"),
                   during={1: lambda: token.add_note("stop after this one")})
    outcome = agent(runtime_factory, model).run("do two things", token)
    assert outcome.state is TaskState.COMPLETED
    assert "stop after this one" not in model.prompts[0][1]
    second = json.loads(model.prompts[1][1])
    assert "stop after this one" in second["goal"]
    assert any(o.get("by") == "user" and o["result"] == "stop after this one"
               for o in second["observations"])
    assert "note" in model.prompts[1][0].lower()  # the system prompt says notes win


def test_a_note_can_name_new_things_to_act_on(runtime_factory) -> None:
    """Notes come from you, so what they name passes the goal check like the request itself."""

    token = CancellationToken()
    model = Script(turn(steps=[step("alpha")]), turn(steps=[step("bravo")]),
                   turn(done=True, answer="done"),
                   during={1: lambda: token.add_note("also do bravo")})
    outcome = agent(runtime_factory, model, goal_bound=True).run("do alpha", token)
    assert [r.success for r in outcome.as_result().results] == [True, True]


def test_the_agent_accepts_notes_only_while_it_runs(runtime_factory) -> None:
    token = CancellationToken()
    seen = []
    model = Script(turn(done=True, answer="hi"), during={1: lambda: seen.append(token.accepts_notes)})
    agent(runtime_factory, model).run("hello", token)
    assert seen == [True] and not token.accepts_notes


def test_session_steer_says_what_happened(tmp_path) -> None:
    from navya.ui.session import UiSession

    session = UiSession(emit=lambda *_a: None, approve=lambda _r: False, base_dir=tmp_path)
    assert session.steer("hello") == "idle"
    session._token = CancellationToken()
    session._running = True
    assert session.steer("use the other file") == "fixed plan"  # Simple mode
    session._token.accepts_notes = True
    assert session.steer("use the other file") == "noted"
    assert session._token.take_notes() == ["use the other file"]
