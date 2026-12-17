from __future__ import annotations

import json

from navya.approvals import ApprovalRequest
from navya.controller import TaskController
from navya.policy import PolicyEngine
from navya.schemas import RiskLevel, TaskPlan, TaskState, ToolCall

from .conftest import definition


def steps(*names: str) -> TaskPlan:
    return TaskPlan(goal="g", summary="s", steps=[
        ToolCall(name=n, arguments={"message": f"m{i}"}, expected_outcome="o") for i, n in enumerate(names)
    ])


def runtime(runtime_factory, approve, batch: bool = True, external: bool = False):
    settings, registry, _, audit = runtime_factory(dry_run=False)
    from dataclasses import replace

    settings = replace(settings, batch_approvals=batch)
    ran: list[str] = []
    for name, risk in (("t.click", RiskLevel.INTERACTIVE), ("t.write", RiskLevel.LOCAL_WRITE),
                       ("t.send", RiskLevel.EXTERNAL_SIDE_EFFECT), ("t.read", RiskLevel.READ_ONLY)):
        registry.register(definition(name=name, risk=risk,
                                     handler=lambda a, n=name: ran.append(n) or {"ok": n}))
    policy = PolicyEngine(allowed_external=frozenset({"t.send"}) if external else frozenset())
    return TaskController(settings, registry, policy, audit, approver=approve), ran


def test_several_steps_need_one_approval(runtime_factory) -> None:
    asked: list[ApprovalRequest] = []
    controller, ran = runtime(runtime_factory, lambda r: asked.append(r) or True)
    result = controller.run(steps("t.click", "t.read", "t.write", "t.click"))
    assert result.state is TaskState.COMPLETED
    assert len(asked) == 1
    assert asked[0].step_tools == ("t.click", "t.write", "t.click")
    listed = json.loads(asked[0].target)
    assert [s["tool"] for s in listed] == ["t.click", "t.write", "t.click"]
    assert ran == ["t.click", "t.read", "t.write", "t.click"]


def test_external_steps_always_ask_on_their_own(runtime_factory) -> None:
    asked: list[ApprovalRequest] = []
    controller, ran = runtime(runtime_factory, lambda r: asked.append(r) or True, external=True)
    controller.run(steps("t.click", "t.click", "t.send"))
    assert [r.step_tools or (r.tool_name,) for r in asked] == [("t.click", "t.click"), ("t.send",)]
    assert ran == ["t.click", "t.click", "t.send"]


def test_denying_the_batch_runs_nothing(runtime_factory) -> None:
    controller, ran = runtime(runtime_factory, lambda _r: False)
    result = controller.run(steps("t.click", "t.write"))
    assert result.state is TaskState.NEEDS_USER_INPUT and ran == []


def test_one_step_is_asked_as_before(runtime_factory) -> None:
    asked: list[ApprovalRequest] = []
    controller, _ = runtime(runtime_factory, lambda r: asked.append(r) or True)
    controller.run(steps("t.click", "t.read"))
    assert asked[0].tool_name == "t.click" and asked[0].step_tools == ()


def test_batching_can_be_turned_off(runtime_factory) -> None:
    asked: list[ApprovalRequest] = []
    controller, _ = runtime(runtime_factory, lambda r: asked.append(r) or True, batch=False)
    controller.run(steps("t.click", "t.write"))
    assert len(asked) == 2


def test_blocked_or_invalid_steps_are_not_offered_in_the_batch(runtime_factory) -> None:
    asked: list[ApprovalRequest] = []
    controller, ran = runtime(runtime_factory, lambda r: asked.append(r) or True)
    plan = steps("t.click", "t.send", "t.click")  # t.send is not enabled: policy blocks it
    result = controller.run(plan)
    assert asked == [] or "t.send" not in asked[0].step_tools
    assert result.state is TaskState.FAILED and ran == ["t.click"]
