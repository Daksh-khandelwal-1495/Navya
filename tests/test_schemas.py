from __future__ import annotations

import pytest
from pydantic import ValidationError

from navya.schemas import RiskLevel, TaskPlan, ToolCall


def test_tool_call_rejects_unexpected_fields() -> None:
    with pytest.raises(ValidationError):
        ToolCall(name="test.echo", expected_outcome="done", planner_risk="read_only")


def test_task_plan_retains_typed_steps() -> None:
    plan = TaskPlan(
        goal="Record a task",
        summary="A safe plan",
        steps=[
            ToolCall(
                name="test.echo",
                arguments={"message": "hi"},
                expected_outcome="recorded",
            )
        ],
    )

    assert plan.steps[0].name == "test.echo"
    assert RiskLevel.READ_ONLY.value == "read_only"
