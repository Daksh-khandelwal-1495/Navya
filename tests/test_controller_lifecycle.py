from __future__ import annotations

import threading
import time

from navya.approvals import ApprovalManager, ApprovalRequest
from navya.controller import CancellationToken, TaskController
from navya.schemas import RiskLevel, TaskPlan, TaskState, ToolCall

from .conftest import definition


def plan_for(name: str = "test.echo", message: str = "hello") -> TaskPlan:
    return TaskPlan(
        goal="goal",
        summary="plan",
        steps=[ToolCall(name=name, arguments={"message": message}, expected_outcome="ok")],
    )


def test_approved_write_runs_in_live_mode_and_request_is_exact(runtime_factory) -> None:
    calls: list[dict] = []
    seen: list[ApprovalRequest] = []
    settings, registry, policy, audit = runtime_factory(dry_run=False)
    registry.register(
        definition(
            risk=RiskLevel.LOCAL_WRITE,
            handler=lambda a: calls.append({"m": a.message}) or {"ok": True},
        )
    )

    def approver(request: ApprovalRequest) -> bool:
        seen.append(request)
        return True

    result = TaskController(
        settings, registry, policy, audit, approver=approver
    ).run(plan_for(message="x"))

    assert result.state is TaskState.COMPLETED
    assert calls == [{"m": "x"}]
    assert seen[0].tool_name == "test.echo"
    assert seen[0].target == '{"message":"x"}'


def test_denied_approval_does_not_run_handler(runtime_factory) -> None:
    called = False

    def handler(_a):
        nonlocal called
        called = True
        return {}

    settings, registry, policy, audit = runtime_factory(dry_run=False)
    registry.register(definition(risk=RiskLevel.LOCAL_WRITE, handler=handler))

    result = TaskController(
        settings, registry, policy, audit, approver=lambda _r: False
    ).run(plan_for())

    assert result.state is TaskState.NEEDS_USER_INPUT
    assert called is False
    assert '"decision": "denied"' in audit.path.read_text(encoding="utf-8")


def test_missing_approver_blocks_write_without_running(runtime_factory) -> None:
    called = False

    def handler(_a):
        nonlocal called
        called = True
        return {}

    settings, registry, policy, audit = runtime_factory(dry_run=False)
    registry.register(definition(risk=RiskLevel.INTERACTIVE, handler=handler))

    result = TaskController(settings, registry, policy, audit).run(plan_for())

    assert result.state is TaskState.NEEDS_USER_INPUT
    assert called is False


def test_approval_manager_is_consumed_once(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory(dry_run=False)
    registry.register(definition(risk=RiskLevel.LOCAL_WRITE))
    manager = ApprovalManager()
    controller = TaskController(
        settings, registry, policy, audit, approver=lambda _r: True, approvals=manager
    )

    assert controller.run(plan_for()).state is TaskState.COMPLETED
    assert manager._granted == {}


def test_pause_then_resume_completes(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory(pause_timeout=2.0)
    registry.register(definition())
    token = CancellationToken()
    token.pause()
    threading.Timer(0.1, token.resume).start()

    result = TaskController(settings, registry, policy, audit).run(plan_for(), token)

    assert result.state is TaskState.COMPLETED


def test_cancel_while_paused_cancels(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory(pause_timeout=2.0)
    registry.register(definition())
    token = CancellationToken()
    token.pause()
    threading.Timer(0.1, token.cancel).start()

    result = TaskController(settings, registry, policy, audit).run(plan_for(), token)

    assert result.state is TaskState.CANCELLED


def test_pause_timeout_needs_user_input(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory(pause_timeout=0.05)
    registry.register(definition())
    token = CancellationToken()
    token.pause()

    result = TaskController(settings, registry, policy, audit).run(plan_for(), token)

    assert result.state is TaskState.CANCELLED
    assert "pause" in result.results[0].message.lower()


def test_read_only_tool_retries_up_to_limit(runtime_factory) -> None:
    attempts = 0

    def flaky(_a):
        nonlocal attempts
        attempts += 1
        if attempts < 2:
            raise RuntimeError("transient")
        return {"ok": True}

    settings, registry, policy, audit = runtime_factory(max_retries=1)
    registry.register(definition(handler=flaky))

    result = TaskController(settings, registry, policy, audit).run(plan_for())

    assert result.state is TaskState.COMPLETED
    assert attempts == 2


def test_retry_limit_is_enforced(runtime_factory) -> None:
    attempts = 0

    def broken(_a):
        nonlocal attempts
        attempts += 1
        raise RuntimeError("always")

    settings, registry, policy, audit = runtime_factory(max_retries=2)
    registry.register(definition(handler=broken))

    result = TaskController(settings, registry, policy, audit).run(plan_for())

    assert result.state is TaskState.FAILED
    assert attempts == 3


def test_side_effecting_tool_is_never_retried(runtime_factory) -> None:
    attempts = 0

    def broken(_a):
        nonlocal attempts
        attempts += 1
        raise RuntimeError("boom")

    settings, registry, policy, audit = runtime_factory(dry_run=False, max_retries=3)
    registry.register(definition(risk=RiskLevel.LOCAL_WRITE, handler=broken))

    result = TaskController(
        settings, registry, policy, audit, approver=lambda _r: True
    ).run(plan_for())

    assert result.state is TaskState.FAILED
    assert attempts == 1


def test_failed_verification_fails_task_and_is_not_claimed_verified(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory()
    registry.register(definition(verifier=lambda _args, _data: False))

    result = TaskController(settings, registry, policy, audit).run(plan_for())

    assert result.state is TaskState.FAILED
    assert result.results[0].verified is False
    assert "not verified" in (result.error or "").lower()


def test_passing_verifier_marks_verified(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory()
    registry.register(definition(verifier=lambda _args, data: data["message"] == "hello"))

    result = TaskController(settings, registry, policy, audit).run(plan_for())

    assert result.state is TaskState.COMPLETED
    assert result.results[0].verified is True


def test_timeout_does_not_block_for_slow_handler(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory(timeout=0.05)
    registry.register(definition(handler=lambda _a: time.sleep(0.3) or {}))
    start = time.monotonic()
    result = TaskController(settings, registry, policy, audit).run(plan_for())

    assert result.state is TaskState.FAILED
    assert time.monotonic() - start < 0.25


def test_deterministic_value_errors_are_not_retried(runtime_factory) -> None:
    attempts = 0

    def denied(_a):
        nonlocal attempts
        attempts += 1
        raise ValueError("path escapes workspace")

    settings, registry, policy, audit = runtime_factory(max_retries=3)
    registry.register(definition(handler=denied))

    result = TaskController(settings, registry, policy, audit).run(plan_for())

    assert result.state is TaskState.FAILED
    assert attempts == 1


def test_validation_errors_never_echo_secret_values_into_audit(runtime_factory) -> None:
    settings, registry, policy, audit = runtime_factory()
    registry.register(definition())
    plan = TaskPlan(
        goal="g",
        summary="s",
        steps=[
            ToolCall(
                name="test.echo",
                arguments={"message": "ok", "password": "hunter2-VALUE"},
                expected_outcome="o",
            )
        ],
    )
    TaskController(settings, registry, policy, audit).run(plan)
    assert "hunter2-VALUE" not in audit.path.read_text(encoding="utf-8")
