"""Typed, serializable contracts shared by the planner and runtime."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class RiskLevel(StrEnum):
    """Risk classes determined by Navya policy, never by a planner."""

    READ_ONLY = "read_only"
    LOCAL_WRITE = "local_write"
    INTERACTIVE = "interactive"
    EXTERNAL_SIDE_EFFECT = "external_side_effect"
    PROHIBITED = "prohibited"


class TaskState(StrEnum):
    """Explicit task lifecycle states."""

    CREATED = "created"
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    FAILED = "failed"
    NEEDS_USER_INPUT = "needs_user_input"


class ToolCall(BaseModel):
    """A requested call to a named, registered tool."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    expected_outcome: str = Field(min_length=1, max_length=500)
    # Arguments fixed by an enabled skill's recipe (trusted configuration), exempt from
    # the rule that values must appear in the user's request. Only recipe expansion
    # sets this; model output is parsed into separate models that cannot carry it.
    fixed_fields: tuple[str, ...] = ()


class TaskPlan(BaseModel):
    """A bounded sequence of typed tool calls for one user goal."""

    model_config = ConfigDict(extra="forbid")

    task_id: UUID = Field(default_factory=uuid4)
    goal: str = Field(min_length=1, max_length=2_000)
    summary: str = Field(min_length=1, max_length=1_000)
    steps: list[ToolCall] = Field(default_factory=list)


class ToolResult(BaseModel):
    """The normalized, auditable result of one requested tool call."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str
    success: bool
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    skipped: bool = False
    verified: bool = False


class TaskResult(BaseModel):
    """Final state and individual results for a controller run."""

    task_id: UUID
    state: TaskState
    results: list[ToolResult] = Field(default_factory=list)
    error: str | None = None


class AuditEvent(BaseModel):
    """A single append-only audit record with no raw secret fields."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    task_id: UUID
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk: RiskLevel | None = None
    decision: str
    outcome: str
    message: str
