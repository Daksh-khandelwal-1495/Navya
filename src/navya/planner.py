"""Planner interface and deterministic local test implementation."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from navya.schemas import TaskPlan, ToolCall


class PlanningError(ValueError):
    """Raised when a planner cannot produce a valid, bounded plan."""


class Planner(Protocol):
    """Produces a typed plan without being able to execute tools."""

    def plan(self, goal: str) -> TaskPlan:
        """Return a bounded plan for a non-empty user goal."""


class EchoArguments(BaseModel):
    """Input contract for the milestone's harmless demonstration tool."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2_000)


class MockPlanner:
    """Deterministic planner used until a provider adapter is introduced."""

    def plan(self, goal: str) -> TaskPlan:
        """Create one read-only echo step, without interpreting it as authority."""

        normalized_goal = goal.strip()
        if not normalized_goal:
            raise ValueError("A task goal cannot be empty.")
        return TaskPlan(
            goal=normalized_goal,
            summary="Mock plan: record the requested goal without performing external actions.",
            steps=[
                ToolCall(
                    name="system.echo",
                    arguments={"message": normalized_goal},
                    expected_outcome="The requested goal is recorded in the local task result.",
                )
            ],
        )
