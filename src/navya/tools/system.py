"""Harmless system information tools."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel


class TimeArguments(BaseModel):
    """The time tool takes no arguments."""

    model_config = ConfigDict(extra="forbid")


def register_system_tools(
    registry: ToolRegistry, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> None:
    """Register ``system.time``, a read-only UTC clock."""

    registry.register(
        ToolDefinition(
            name="system.time",
            description="Return the current UTC time.",
            input_model=TimeArguments,
            risk=RiskLevel.READ_ONLY,
            handler=lambda _arguments: {"utc": now().replace(microsecond=0).isoformat()},
        )
    )


class BlockedActionArguments(BaseModel):
    """The request text that policy refused."""

    model_config = ConfigDict(extra="forbid")

    request: str = Field(min_length=1, max_length=2_000)


def register_policy_tools(registry: ToolRegistry) -> None:
    """Register ``policy.blocked_action``: PROHIBITED, so it can never execute.

    Planners route disallowed requests here so the user gets an audited,
    clearly worded refusal from the policy engine rather than silence.
    """

    def never(_arguments: BaseModel) -> dict[str, str]:
        raise RuntimeError("policy.blocked_action must never execute")

    registry.register(
        ToolDefinition(
            name="policy.blocked_action",
            description="Marks a request that Navya policy prohibits.",
            input_model=BlockedActionArguments,
            risk=RiskLevel.PROHIBITED,
            handler=never,
        )
    )
