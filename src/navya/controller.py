"""Bounded task execution with policy gates, approvals and auditable outcomes."""

from __future__ import annotations

import contextlib
import json
import re
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import Event, Lock
from typing import Any, ClassVar

from pydantic import BaseModel, ValidationError

from navya.approvals import ApprovalManager, ApprovalRequest
from navya.audit import AuditLogger
from navya.config import Settings
from navya.planners.rules import stated_content
from navya.policy import PolicyEngine
from navya.registry import ToolDefinition, ToolRegistry, UnknownToolError
from navya.schemas import (
    AuditEvent,
    RiskLevel,
    TaskPlan,
    TaskResult,
    TaskState,
    ToolCall,
    ToolResult,
)

Approver = Callable[[ApprovalRequest], bool]
Observer = Callable[[str], None]


_PUNCTUATION = "\"'()<>[]{},.;:!?"


def _phrase(text: str) -> str:
    text = re.sub(r"\s+([,.!?;:])", r"\1", text.casefold())
    return " ".join(text.split()).strip("\"'“”‘’ ")


def named_in_goal(value: str, goal: str) -> bool:
    """Whether ``value`` appears in the goal: a whole token, or for several words a
    whole phrase (spacing before punctuation and letter case ignored)."""

    if len(value.split()) > 1:
        phrase = _phrase(value)
        return bool(phrase) and re.search(
            rf"(?<!\w){re.escape(phrase)}(?!\w)", _phrase(goal)
        ) is not None

    def normal(token: str) -> str:
        token = token.strip(_PUNCTUATION)
        return token if "://" in token else token.casefold()

    return normal(value) in {normal(t) for t in re.split(r"[\s\"'<>{}]+", goal)}


class CancellationToken:
    """Cooperative cancel/pause signal checked at every action boundary."""

    def __init__(self, stop_file: Path | None = None, pause_file: Path | None = None) -> None:
        self.stop_file = stop_file
        self.pause_file = pause_file
        self._navya_acting = 0  # >0 while Navya acts or waits for an approval
        self._notes: list[str] = []  # follow-ups you typed while the task runs
        self._notes_lock = Lock()
        self.accepts_notes = False  # True while an agent that reads them is running
        self._cancel = Event()
        self._running = Event()
        self._running.set()

    @property
    def takeover_paused_for_navya(self) -> bool:
        """True while Navya's own actions or approval dialogs move the mouse."""

        return self._navya_acting > 0

    @contextmanager
    def takeover_suspended(self) -> Iterator[None]:
        self._navya_acting += 1
        try:
            yield
        finally:
            self._navya_acting -= 1

    def add_note(self, text: str) -> None:
        """A follow-up from you while the task runs ("use the other file")."""

        text = " ".join(text.split())
        if text:
            with self._notes_lock:
                self._notes.append(text[:1000])

    def take_notes(self) -> list[str]:
        with self._notes_lock:
            notes, self._notes = self._notes, []
        return notes

    def cancel(self) -> None:
        """Request cancellation of the active task (also wakes a paused task)."""

        self._cancel.set()
        self._running.set()

    def pause(self) -> None:
        """Ask the task to hold before its next action."""

        self._running.clear()

    def resume(self) -> None:
        """Release a paused task."""

        self._running.set()

    @property
    def cancelled(self) -> bool:
        """Whether cancellation has been requested."""

        if self.stop_file is not None and self.stop_file.exists():
            self.cancel()
        return self._cancel.is_set()

    @property
    def paused(self) -> bool:
        """Whether the task is currently asked to hold."""

        if self.pause_file is not None and self.pause_file.exists():
            return True
        return not self._running.is_set()

    def wait_while_paused(self, timeout: float) -> bool:
        """Block until resumed or cancelled; False if the timeout elapsed."""

        deadline = time.monotonic() + timeout
        while self.paused and not self.cancelled:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True


class TaskStateMachine:
    """Small, auditable state machine for one task lifecycle."""

    _ALLOWED_TRANSITIONS: ClassVar[dict[TaskState, set[TaskState]]] = {
        TaskState.CREATED: {TaskState.PLANNED, TaskState.CANCELLED, TaskState.FAILED},
        TaskState.PLANNED: {TaskState.RUNNING, TaskState.CANCELLED, TaskState.FAILED},
        TaskState.RUNNING: {
            TaskState.AWAITING_APPROVAL,
            TaskState.VERIFYING,
            TaskState.COMPLETED,
            TaskState.PAUSED,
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
        approver: Approver | None = None,
        approvals: ApprovalManager | None = None,
        observer: Observer | None = None,
        skill_packs: list[Any] | None = None,
    ) -> None:
        self.observer = observer
        # Called with (tool, arguments) just before each step runs, e.g. by Spotlight.
        self.step_hooks: list[Callable[[str, dict[str, Any]], None]] = []
        self.skill_packs = list(skill_packs or [])  # enabled user skills (navya.skillpacks)
        self.task_end_hooks: list[Callable[[], Any]] = []  # e.g. end per-task app grants
        self.current_goal = ""
        self.settings = settings
        self.registry = registry
        self.policy = policy
        self.audit = audit
        self.approver = approver
        self.approvals = approvals or ApprovalManager()

    def end_task(self) -> None:
        """Run cleanup that must happen when a whole task ends (not each plan)."""

        for hook in self.task_end_hooks:
            with suppress(Exception):  # cleanup must not hide the task's result
                hook()

    def run(
        self, plan: TaskPlan, cancellation: CancellationToken | None = None
    ) -> TaskResult:
        """Run a plan with hard step limits and fail-closed policy checks."""

        token = cancellation or CancellationToken()
        self.current_goal = plan.goal.split("\n")[0]  # what the undo journal calls this task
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
        if self._batch_approve(plan, token) is False:
            first = next(c for c in plan.steps if self._batchable(plan, c))
            message = "Approval was denied or expired; nothing was run."
            results.append(ToolResult(tool_name=first.name, success=False, message=message))
            self._audit(plan, first.name, first.arguments, None, "denied", "not_run", message)
            machine.transition(TaskState.AWAITING_APPROVAL)
            machine.transition(TaskState.NEEDS_USER_INPUT)
            return TaskResult(task_id=plan.task_id, state=machine.state, results=results)

        def finish(error: str | None = None) -> TaskResult:
            return TaskResult(
                task_id=plan.task_id, state=machine.state, results=results, error=error
            )

        def stop(
            call: ToolCall,
            state: TaskState,
            message: str,
            decision: str,
            outcome: str,
            risk: RiskLevel | None = None,
            error: bool = True,
        ) -> TaskResult:
            results.append(ToolResult(tool_name=call.name, success=False, message=message))
            self._audit(plan, call.name, call.arguments, risk, decision, outcome, message)
            machine.transition(state)
            return finish(message if error else None)

        for call in plan.steps:
            halt = self._check_control(token, machine)
            if halt is not None:
                return stop(call, TaskState.CANCELLED, halt, "cancelled", "cancelled", error=False)

            self._notify(f"-> {call.name}")

            try:
                definition = self.registry.get(call.name)
            except UnknownToolError as exc:
                return stop(call, TaskState.FAILED, str(exc), "rejected", "failed")

            try:
                arguments = self.registry.validate_arguments(call.name, call.arguments)
            except ValidationError as exc:
                results.append(
                    ToolResult(
                        tool_name=call.name,
                        success=False,
                        message="Tool arguments are invalid.",
                    )
                )
                safe = "; ".join(
                    f"{'.'.join(str(part) for part in err['loc'])}: {err['type']}"
                    for err in exc.errors()
                )
                self._audit(
                    plan,
                    call.name,
                    call.arguments,
                    definition.risk,
                    "rejected",
                    "failed",
                    f"Invalid arguments ({safe})",
                )
                machine.transition(TaskState.FAILED)
                return finish("Tool arguments are invalid.")

            unbound = self._unbound(definition, arguments, call, plan)
            if unbound is not None:
                reason = (
                    f"The request does not say what to send ('{unbound}' must be quoted, after "
                    "a colon, or after 'saying'); ask the user for the exact text."
                    if unbound in definition.content_fields
                    else f"Argument '{unbound}' must appear in the user's goal."
                )
                return stop(
                    call,
                    TaskState.FAILED,
                    reason,
                    "rejected",
                    "blocked",
                    definition.risk,
                )

            decision = self.policy.evaluate(definition.risk, definition.name)
            if not decision.allowed:
                return stop(
                    call, TaskState.FAILED, decision.reason, "rejected", "blocked", decision.risk
                )

            for hook in list(self.step_hooks):
                with contextlib.suppress(Exception):  # display/overlay only: never fails the task
                    hook(call.name, dict(call.arguments))

            if self.settings.dry_run and definition.side_effecting:
                message = "Dry-run: side-effecting implementation was not invoked."
                results.append(
                    ToolResult(tool_name=call.name, success=True, skipped=True, message=message)
                )
                self._audit(
                    plan, call.name, call.arguments, decision.risk, "dry_run", "skipped", message
                )
                continue

            if decision.requires_approval:
                if self.approver is None:
                    results.append(
                        ToolResult(tool_name=call.name, success=False, message=decision.reason)
                    )
                    self._audit(
                        plan,
                        call.name,
                        call.arguments,
                        decision.risk,
                        "approval_required",
                        "not_run",
                        decision.reason,
                    )
                    machine.transition(TaskState.AWAITING_APPROVAL)
                    machine.transition(TaskState.NEEDS_USER_INPUT)
                    return finish()
                machine.transition(TaskState.AWAITING_APPROVAL)
                # Steps approved together earlier hold a one-time grant for exactly this call.
                approved = self.approvals.consume(plan.task_id, call.name, call.arguments)
                if not approved:
                    request = self.approvals.request(
                        plan.task_id,
                        call.name,
                        call.arguments,
                        f"{definition.description} (risk: {decision.risk.value})",
                    )
                    with token.takeover_suspended():
                        approved = (
                            self.approver(request)
                            and self.approvals.grant(request.nonce)
                            and self.approvals.consume(plan.task_id, call.name, call.arguments)
                        )
                if not approved:
                    return stop(
                        call,
                        TaskState.NEEDS_USER_INPUT,
                        "Approval was denied or expired; the action was not run.",
                        "denied",
                        "not_run",
                        decision.risk,
                        error=False,
                    )
                self._audit(
                    plan,
                    call.name,
                    call.arguments,
                    decision.risk,
                    "approved",
                    "approved",
                    "User approved this exact action.",
                )
                machine.transition(TaskState.RUNNING)
                if token.cancelled:
                    return stop(
                        call,
                        TaskState.CANCELLED,
                        "Task cancelled before action execution.",
                        "cancelled",
                        "cancelled",
                        error=False,
                    )

            machine.transition(TaskState.VERIFYING)
            result = self._execute(plan, definition, arguments, call.arguments, token)
            results.append(result)
            if not result.success:
                machine.transition(TaskState.CANCELLED if token.cancelled else TaskState.FAILED)
                return finish(result.message)
            machine.transition(TaskState.RUNNING)

        machine.transition(TaskState.COMPLETED)
        return finish()

    @staticmethod
    def _unbound(definition: ToolDefinition, arguments: BaseModel, call: ToolCall,
                 plan: TaskPlan) -> str | None:
        return next(
            (
                field
                for field in definition.goal_bound_fields
                if field not in call.fixed_fields
                and not named_in_goal(
                    str(getattr(arguments, field, "")),
                    stated_content(plan.goal) if field in definition.content_fields else plan.goal,
                )
            ),
            None,
        )

    def _batchable(self, plan: TaskPlan, call: ToolCall) -> bool | None:
        """True: may join a shared approval. False: asks on its own. None: will be refused."""

        try:
            definition = self.registry.get(call.name)
            arguments = self.registry.validate_arguments(call.name, call.arguments)
        except (UnknownToolError, ValidationError):
            return None
        decision = self.policy.evaluate(definition.risk, definition.name)
        if not decision.allowed or self._unbound(definition, arguments, call, plan):
            return None
        return decision.requires_approval and definition.risk in {
            RiskLevel.INTERACTIVE, RiskLevel.LOCAL_WRITE}

    def _batch_approve(self, plan: TaskPlan, token: CancellationToken) -> bool | None:
        """Ask once for the approvable steps before the first refused one.

        Returns None when there is nothing to batch, else whether the user approved.
        Sending data outside the computer is never batched.
        """

        if self.settings.dry_run or not self.settings.batch_approvals or self.approver is None:
            return None
        batch: list[ToolCall] = []
        for call in plan.steps:
            verdict = self._batchable(plan, call)
            if verdict is None:
                break
            if verdict:
                batch.append(call)
        if len(batch) < 2:
            return None
        risks = {self.registry.get(c.name).risk for c in batch}
        risk = RiskLevel.INTERACTIVE if RiskLevel.INTERACTIVE in risks else RiskLevel.LOCAL_WRITE
        request = ApprovalRequest(
            task_id=plan.task_id,
            tool_name=f"{len(batch)} steps",
            target=json.dumps([{"tool": c.name, "arguments": c.arguments} for c in batch]),
            operation=f"{len(batch)} steps",
            consequence=f"Runs these {len(batch)} steps in order without asking again "
            f"(risk: {risk.value})",
            expires_at=time.monotonic() + self.approvals.ttl_seconds,
            nonce="batch",
            step_tools=tuple(c.name for c in batch),
        )
        with token.takeover_suspended():
            approved = bool(self.approver(request))
        if approved:
            for call in batch:
                single = self.approvals.request(plan.task_id, call.name, call.arguments,
                                                "Approved together with other steps.")
                self.approvals.grant(single.nonce)
        return approved

    def _check_control(
        self, token: CancellationToken, machine: TaskStateMachine
    ) -> str | None:
        """Honour cancel/pause at an action boundary; a string means stop with it."""

        if token.cancelled:
            return "Task cancelled before action execution."
        if token.paused:
            machine.transition(TaskState.PAUSED)
            self._notify("Paused before the next step. Run `navya resume` or `navya stop`.")
            resumed = token.wait_while_paused(self.settings.pause_timeout_seconds)
            if token.cancelled:
                return "Task cancelled while paused."
            if not resumed:
                return "Task cancelled: pause timed out."
            machine.transition(TaskState.RUNNING)
            self._notify("Resumed.")
        return None

    def _notify(self, message: str) -> None:
        if self.observer is not None:
            self.observer(message)

    def _execute(
        self,
        plan: TaskPlan,
        definition: ToolDefinition,
        arguments: BaseModel,
        raw_arguments: dict[str, Any],
        token: CancellationToken,
    ) -> ToolResult:
        timeout = definition.timeout_seconds or self.settings.tool_timeout_seconds
        retries = 0 if definition.side_effecting else self.settings.max_retries
        failure = "Tool failed."
        for attempt in range(retries + 1):
            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="navya-tool")
            with token.takeover_suspended():
                future = executor.submit(definition.handler, arguments)
                finished = self._await_safely(future, timeout, token)
            try:
                if isinstance(finished, BaseException):
                    raise finished
                if not finished:
                    message = "Task cancelled while the tool was running; it may still finish."
                    self._audit(
                        plan, definition.name, raw_arguments, definition.risk, "allowed",
                        "cancelled", message,
                    )
                    return ToolResult(tool_name=definition.name, success=False, message=message)
                data = future.result(timeout=0)
                outcome = "failed"
                if not isinstance(data, dict):
                    failure = "Tool returned an invalid result payload."
                else:
                    return self._finalize(plan, definition, arguments, raw_arguments, data)
            except TimeoutError:
                future.cancel()
                outcome = "timeout"
                failure = f"Tool timed out after {timeout:g} seconds."
            except ValueError as exc:
                # Access-policy and validation denials are deterministic: never retried.
                self._audit(
                    plan, definition.name, raw_arguments, definition.risk, "allowed", "failed",
                    f"Tool failed: {exc}",
                )
                return ToolResult(
                    tool_name=definition.name, success=False, message=f"Tool failed: {exc}"
                )
            except Exception as exc:  # noqa: BLE001 - normalize handler failures at the boundary.
                outcome = "failed"
                failure = f"Tool failed: {exc}"
            finally:
                # A later adapter must use cooperative cancellation for any live tool.
                executor.shutdown(wait=False, cancel_futures=True)
            suffix = f" (attempt {attempt + 1} of {retries + 1})" if retries else ""
            self._audit(
                plan, definition.name, raw_arguments, definition.risk, "allowed", outcome,
                failure + suffix,
            )
        return ToolResult(tool_name=definition.name, success=False, message=failure)

    @classmethod
    def _await_safely(
        cls, future: Future[Any], timeout: float, token: CancellationToken
    ) -> bool | BaseException:
        """Wait for a tool, returning (not raising) a timeout so cleanup stays in one place."""

        try:
            return cls._await(future, timeout, token)
        except TimeoutError as exc:
            return exc

    @staticmethod
    def _await(future: Future[Any], timeout: float, token: CancellationToken) -> bool:
        """Wait for a tool; False if cancelled first, TimeoutError past the deadline."""

        deadline = time.monotonic() + timeout
        while not wait([future], timeout=min(0.05, timeout)).done:
            if token.cancelled:
                return False
            if time.monotonic() >= deadline:
                raise TimeoutError
        return True

    def _finalize(
        self,
        plan: TaskPlan,
        definition: ToolDefinition,
        arguments: BaseModel,
        raw_arguments: dict[str, Any],
        data: dict[str, Any],
    ) -> ToolResult:
        verified = True
        if definition.verifier is not None:
            try:
                verified = bool(definition.verifier(arguments, data))
            except Exception:  # noqa: BLE001 - a crashing verifier means unverified.
                verified = False
        if not verified:
            message = "Tool result was not verified."
            self._audit(
                plan, definition.name, raw_arguments, definition.risk, "allowed", "unverified", message
            )
            return ToolResult(
                tool_name=definition.name, success=False, message=message, data=data
            )
        message = "Tool completed and returned a direct result."
        self._audit(
            plan, definition.name, raw_arguments, definition.risk, "allowed", "completed", message
        )
        return ToolResult(
            tool_name=definition.name, success=True, message=message, data=data, verified=True
        )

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
