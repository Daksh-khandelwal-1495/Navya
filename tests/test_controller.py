from __future__ import annotations

import json
import time

from navya.controller import CancellationToken, TaskController, TaskStateMachine
from navya.schemas import RiskLevel, TaskPlan, TaskState, ToolCall

from .conftest import definition


def plan_for(name: str, arguments: dict | None = None) -> TaskPlan:
    return TaskPlan(
        goal="test goal",
        summary="test plan",
        steps=[
            ToolCall(
                name=name,
                arguments=arguments or {"message": "hello"},
                expected_outcome="done",
            )
        ],
    )


def test_controller_executes_registered_read_only_tool(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory()
    registry.register(definition())

    result = TaskController(settings, registry, policy, audit).run(
        plan_for("test.echo")
    )

    assert result.state is TaskState.COMPLETED
    assert result.results[0].verified is True
    assert result.results[0].data == {"message": "hello"}


def test_controller_rejects_unknown_tool_and_audits_attempt(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory()
    result = TaskController(settings, registry, policy, audit).run(
        plan_for("unknown.tool")
    )

    assert result.state is TaskState.FAILED
    event = json.loads(audit.path.read_text(encoding="utf-8"))
    assert event["decision"] == "rejected"


def test_dry_run_never_invokes_side_effecting_handler(runtime_factory) -> None:
    called = False

    def side_effect(_arguments):
        nonlocal called
        called = True
        return {"changed": True}

    settings, registry, policy, audit = runtime_factory(dry_run=True)
    registry.register(definition(risk=RiskLevel.LOCAL_WRITE, handler=side_effect))
    result = TaskController(settings, registry, policy, audit).run(
        plan_for("test.echo")
    )

    assert result.state is TaskState.COMPLETED
    assert result.results[0].skipped is True
    assert called is False


def test_cancellation_is_checked_before_action(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory()
    registry.register(definition())
    token = CancellationToken()
    token.cancel()

    result = TaskController(settings, registry, policy, audit).run(
        plan_for("test.echo"), token
    )

    assert result.state is TaskState.CANCELLED
    assert result.results[0].success is False


def test_max_step_limit_is_enforced(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory(max_steps=1)
    registry.register(definition())
    plan = TaskPlan(
        goal="many steps",
        summary="too many",
        steps=[
            ToolCall(
                name="test.echo", arguments={"message": "one"}, expected_outcome="one"
            ),
            ToolCall(
                name="test.echo", arguments={"message": "two"}, expected_outcome="two"
            ),
        ],
    )

    result = TaskController(settings, registry, policy, audit).run(plan)

    assert result.state is TaskState.FAILED
    assert "maximum is 1" in (result.error or "")


def test_tool_timeout_is_enforced(runtime_factory) -> None:
    def slow_handler(_arguments):
        time.sleep(0.1)
        return {"late": True}

    settings, registry, policy, audit = runtime_factory(timeout=0.01)
    registry.register(definition(handler=slow_handler))

    result = TaskController(settings, registry, policy, audit).run(
        plan_for("test.echo")
    )

    assert result.state is TaskState.FAILED
    assert "timed out" in (result.error or "")


def test_state_machine_rejects_invalid_transition() -> None:
    machine = TaskStateMachine()

    try:
        machine.transition(TaskState.COMPLETED)
    except ValueError as error:
        assert "Invalid state transition" in str(error)
    else:
        raise AssertionError("State machine accepted an invalid lifecycle transition")
