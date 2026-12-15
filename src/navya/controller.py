"""Bounded task execution with policy gates and auditable outcomes."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Event
from typing import Any, ClassVar

from pydantic import ValidationError

from navya.audit import AuditLogger
from navya.config import Settings
from navya.policy import PolicyEngine
from navya.registry import ToolDefinition, ToolRegistry, UnknownToolError
from navya.schemas import (
    AuditEvent,
    RiskLevel,
    TaskPlan,
    TaskResult,
    TaskState,
    ToolResult,
)


class CancellationToken:
    """Cooperative cancellation signal checked at every action boundary."""

    def __init__(self) -> None:
        self._event = Event()

    def cancel(self) -> None:
        """Request cancellation of the active task."""

        self._event.set()

    @property
    def cancelled(self) -> bool:
        """Whether cancellation has been requested."""

        return self._event.is_set()


class TaskStateMachine:
    """Small, auditable state machine for one task lifecycle."""

    _ALLOWED_TRANSITIONS: ClassVar[dict[TaskState, set[TaskState]]] = {
        TaskState.CREATED: {TaskState.PLANNED, TaskState.CANCELLED, TaskState.FAILED},
        TaskState.PLANNED: {TaskState.RUNNING, TaskState.CANCELLED, TaskState.FAILED},
        TaskState.RUNNING: {
            TaskState.AWAITING_APPROVAL,
            TaskState.VERIFYING,
            TaskState.COMPLETED,
            TaskState.CANCELLED,
            TaskState.FAILED,
            TaskState.NEEDS_USER_INPUT,
        },
        TaskState.AWAITING_APPROVAL: {
            TaskState.RUNNING,
            TaskState.NEEDS_USER_INPUT,
            TaskState.CANCELLED,
        },
        TaskState.VERIFYING: {
            TaskState.RUNNING,
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.CANCELLED,
        },
        TaskState.PAUSED: {TaskState.RUNNING, TaskState.CANCELLED},
        TaskState.NEEDS_USER_INPUT: {TaskState.CANCELLED},
        TaskState.COMPLETED: set(),
        TaskState.CANCELLED: set(),
        TaskState.FAILED: set(),
    }

    def __init__(self) -> None:
        self.state = TaskState.CREATED

    def transition(self, next_state: TaskState) -> None:
        """Move only through a declared lifecycle edge."""

        if next_state not in self._ALLOWED_TRANSITIONS[self.state]:
            raise ValueError(f"Invalid state transition: {self.state} -> {next_state}")
        self.state = next_state


class TaskController:
    """Executes only registered, validated and policy-permitted tool calls."""

    def __init__(
        self,
        settings: Settings,
        registry: ToolRegistry,
        policy: PolicyEngine,
        audit: AuditLogger,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.policy = policy
        self.audit = audit

    def run(
        self, plan: TaskPlan, cancellation: CancellationToken | None = None
    ) -> TaskResult:
        """Run a plan with hard step limits and fail-closed policy checks."""

        token = cancellation or CancellationToken()
        machine = TaskStateMachine()
        if len(plan.steps) > self.settings.max_steps:
            machine.transition(TaskState.FAILED)
            return TaskResult(
                task_id=plan.task_id,
                state=machine.state,
                error=f"Plan has {len(plan.steps)} steps; maximum is {self.settings.max_steps}.",
            )

        machine.transition(TaskState.PLANNED)
        machine.transition(TaskState.RUNNING)
        results: list[ToolResult] = []
        for call in plan.steps:
            if token.cancelled:
                result = ToolResult(
                    tool_name=call.name,
                    success=False,
                    message="Task cancelled before action execution.",
                )
                self._audit(
                    plan,
                    call.name,
                    call.arguments,
                    None,
                    "cancelled",
                    "cancelled",
                    result.message,
                )
                results.append(result)
                machine.transition(TaskState.CANCELLED)
                return TaskResult(
                    task_id=plan.task_id, state=machine.state, results=results
                )

            try:
                definition = self.registry.get(call.name)
            except UnknownToolError as exc:
                result = ToolResult(
                    tool_name=call.name, success=False, message=str(exc)
                )
                self._audit(
                    plan,
                    call.name,
                    call.arguments,
                    None,
                    "rejected",
                    "failed",
                    result.message,
                )
                results.append(result)
                machine.transition(TaskState.FAILED)
                return TaskResult(
                    task_id=plan.task_id,
                    state=machine.state,
                    results=results,
                    error=result.message,
                )

            try:
                arguments = self.registry.validate_arguments(call.name, call.arguments)
            except ValidationError as exc:
                result = ToolResult(
                    tool_name=call.name,
                    success=False,
                    message="Tool arguments are invalid.",
                )
                self._audit(
                    plan,
                    call.name,
                    call.arguments,
                    definition.risk,
                    "rejected",
                    "failed",
                    str(exc),
                )
                results.append(result)
                machine.transition(TaskState.FAILED)
                return TaskResult(
                    task_id=plan.task_id,
                    state=machine.state,
                    results=results,
                    error=result.message,
                )

            decision = self.policy.evaluate(definition.risk)
            if not decision.allowed:
                result = ToolResult(
                    tool_name=call.name, success=False, message=decision.reason
                )
                self._audit(
                    plan,
                    call.name,
                    call.arguments,
                    decision.risk,
                    "rejected",
                    "blocked",
                    result.message,
                )
                results.append(result)
                machine.transition(TaskState.FAILED)
                return TaskResult(
                    task_id=plan.task_id,
                    state=machine.state,
                    results=results,
                    error=result.message,
                )

            if self.settings.dry_run and definition.side_effecting:
                result = ToolResult(
                    tool_name=call.name,
                    success=True,
                    skipped=True,
                    message="Dry-run: side-effecting implementation was not invoked.",
                )
                self._audit(
                    plan,
                    call.name,
                    call.arguments,
                    decision.risk,
                    "dry_run",
                    "skipped",
                    result.message,
                )
                results.append(result)
                continue

            if decision.requires_approval:
                result = ToolResult(
                    tool_name=call.name, success=False, message=decision.reason
                )
                self._audit(
                    plan,
                    call.name,
                    call.arguments,
                    decision.risk,
                    "approval_required",
                    "not_run",
                    result.message,
                )
                results.append(result)
                machine.transition(TaskState.AWAITING_APPROVAL)
                machine.transition(TaskState.NEEDS_USER_INPUT)
                return TaskResult(
                    task_id=plan.task_id, state=machine.state, results=results
                )

            machine.transition(TaskState.VERIFYING)
            result = self._execute(plan, definition, arguments, call.arguments)
            results.append(result)
            if not result.success:
                machine.transition(TaskState.FAILED)
                return TaskResult(
                    task_id=plan.task_id,
                    state=machine.state,
                    results=results,
                    error=result.message,
                )
            machine.transition(TaskState.RUNNING)

        machine.transition(TaskState.COMPLETED)
        return TaskResult(task_id=plan.task_id, state=machine.state, results=results)

    def _execute(
        self,
        plan: TaskPlan,
        definition: ToolDefinition,
        arguments: Any,
        raw_arguments: dict[str, Any],
    ) -> ToolResult:
        timeout = definition.timeout_seconds or self.settings.tool_timeout_seconds
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="navya-tool")
        future = executor.submit(definition.handler, arguments)
        try:
            data = future.result(timeout=timeout)
        except TimeoutError:
            future.cancel()
            message = f"Tool timed out after {timeout:g} seconds."
            self._audit(
                plan,
                definition.name,
                raw_arguments,
                definition.risk,
                "allowed",
                "timeout",
                message,
            )
            return ToolResult(tool_name=definition.name, success=False, message=message)
        except Exception as exc:  # noqa: BLE001 - tool boundaries must normalize handler failures.
            message = f"Tool failed: {exc}"
            self._audit(
                plan,
                definition.name,
                raw_arguments,
                definition.risk,
                "allowed",
                "failed",
                message,
            )
            return ToolResult(tool_name=definition.name, success=False, message=message)
        finally:
            # A later adapter must use cooperative cancellation for any live tool.
            executor.shutdown(wait=False, cancel_futures=True)

        if not isinstance(data, dict):
            message = "Tool returned an invalid result payload."
            self._audit(
                plan,
                definition.name,
                raw_arguments,
                definition.risk,
                "allowed",
                "failed",
                message,
            )
            return ToolResult(tool_name=definition.name, success=False, message=message)

        result = ToolResult(
            tool_name=definition.name,
            success=True,
            message="Tool completed and returned a direct result.",
            data=data,
            verified=True,
        )
        self._audit(
            plan,
            definition.name,
            raw_arguments,
            definition.risk,
            "allowed",
            "completed",
            result.message,
        )
        return result

    def _audit(
        self,
        plan: TaskPlan,
        tool_name: str,
        arguments: dict[str, Any],
        risk: RiskLevel | None,
        decision: str,
        outcome: str,
        message: str,
    ) -> None:
        self.audit.log(
            AuditEvent(
                task_id=plan.task_id,
                tool_name=tool_name,
                arguments=arguments,
                risk=risk,
                decision=decision,
                outcome=outcome,
                message=message,
            )
        )
