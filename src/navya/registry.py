"""Explicit registry of typed tools available to Navya."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from navya.schemas import RiskLevel

ToolHandler = Callable[[BaseModel], dict[str, Any]]
ToolVerifier = Callable[[BaseModel, dict[str, Any]], bool]


class UnknownToolError(LookupError):
    """Raised when a plan asks for a tool absent from the allowlist."""


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """A registered tool and its policy-relevant metadata."""

    name: str
    description: str
    input_model: type[BaseModel]
    risk: RiskLevel
    handler: ToolHandler
    timeout_seconds: float | None = None
    verifier: ToolVerifier | None = None
    goal_bound_fields: tuple[str, ...] = ()
    # Fields that must be stated as content in the goal (quoted, after a colon, "saying ..."),
    # not merely appear in it: "reply with whatever she needs" states no message.
    content_fields: tuple[str, ...] = ()

    @property
    def side_effecting(self) -> bool:
        """Whether invoking this tool could change local or external state."""

        return self.risk is not RiskLevel.READ_ONLY


class ToolRegistry:
    """A closed collection of explicitly registered tool definitions."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        """Add a tool once; duplicate names are rejected to avoid shadowing."""

        if definition.name in self._tools:
            raise ValueError(f"Tool already registered: {definition.name}")
        self._tools[definition.name] = definition

    def get(self, name: str) -> ToolDefinition:
        """Return one registered tool or fail closed."""

        try:
            return self._tools[name]
        except KeyError as exc:
            raise UnknownToolError(f"Unknown tool: {name}") from exc

    def names(self) -> tuple[str, ...]:
        """Return the allowlisted tool names in registration order."""

        return tuple(self._tools)

    def validate_arguments(self, name: str, arguments: dict[str, Any]) -> BaseModel:
        """Validate untrusted planner arguments before any handler is called."""

        return self.get(name).input_model.model_validate(arguments)
