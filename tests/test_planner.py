from __future__ import annotations

import pytest

from navya.planner import MockPlanner


def test_mock_planner_is_deterministic_and_typed() -> None:
    plan = MockPlanner().plan("  inspect the task  ")

    assert plan.goal == "inspect the task"
    assert plan.steps[0].name == "system.echo"
    assert plan.steps[0].arguments == {"message": "inspect the task"}


def test_mock_planner_rejects_empty_goal() -> None:
    with pytest.raises(ValueError, match="cannot be empty"):
        MockPlanner().plan("   ")
