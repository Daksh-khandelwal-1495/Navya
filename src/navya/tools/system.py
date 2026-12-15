"""Harmless system information tools."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict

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
