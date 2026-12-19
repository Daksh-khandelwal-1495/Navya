"""Smart suggestions: learnt from your own history on this PC, never from a model."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from navya.history import TaskHistory
from navya.schemas import TaskPlan, TaskResult, TaskState, ToolCall, ToolResult
from navya.suggest import routine_hint, suggestions

NOW = datetime(2026, 12, 19, 9, 5, tzinfo=UTC)
DAY = timedelta(days=1)


def record(history: TaskHistory, goal: str, when: datetime, tools: tuple[str, ...] = ("system.time",),
           state: TaskState = TaskState.COMPLETED) -> None:
    plan = TaskPlan(task_id=uuid4(), goal=goal, summary="s",
                    steps=[ToolCall(name=t, arguments={}, expected_outcome="o") for t in tools])
    results = [ToolResult(tool_name=t, success=True, message="ok") for t in tools]
    history.record(plan, TaskResult(task_id=plan.task_id, state=state, results=results), when)


@pytest.fixture
def history(tmp_path: Path) -> TaskHistory:
    return TaskHistory(tmp_path / "h.db", retention_days=60, clock=lambda: NOW)


def test_nothing_to_suggest_without_history(history: TaskHistory) -> None:
    assert suggestions(history, now=NOW) == []


def test_frequent_requests_come_first_and_this_hour_wins_ties(history: TaskHistory) -> None:
    for n in range(3):
        record(history, "What files are in my workspace?", NOW - (n + 1) * DAY + timedelta(hours=6))
    for n in range(3):
        record(history, "Who has unread messages for me on WhatsApp?", NOW - (n + 1) * DAY,
               tools=("messaging.whatsapp_unread",))
    record(history, "Open Calculator", NOW - DAY, tools=("desktop.open_app",))
    found = suggestions(history, now=NOW)
    assert [s.goal for s in found][:2] == ["Who has unread messages for me on WhatsApp?",
                                           "What files are in my workspace?"]
    assert found[0].why == "you often ask this around now"
    assert len(found) <= 3


def test_sends_failures_and_routines_are_not_suggested(history: TaskHistory) -> None:
    for n in range(3):
        record(history, "Text Mom on WhatsApp: hi", NOW - (n + 1) * DAY,
               tools=("messaging.whatsapp_send",))
        record(history, "Do the hard thing", NOW - (n + 1) * DAY, state=TaskState.FAILED)
        record(history, "Check the weather page", NOW - (n + 1) * DAY)
    found = suggestions(history, now=NOW, routines=["check the weather page"])
    assert found == []


def test_routine_hint_after_three_different_days(history: TaskHistory) -> None:
    goal = "Who has unread messages for me on WhatsApp?"
    record(history, goal, NOW - DAY)
    record(history, goal, NOW - DAY + timedelta(minutes=5))  # same day: counts once
    assert routine_hint(history, goal, now=NOW) is None
    record(history, goal, NOW - 2 * DAY)
    record(history, goal, NOW)
    assert routine_hint(history, goal, now=NOW) == "every day at 9 am"


def test_no_routine_hint_for_sends_or_existing_routines(history: TaskHistory) -> None:
    for n in range(3):
        record(history, "Text Mom: hi", NOW - n * DAY, tools=("messaging.whatsapp_send",))
        record(history, "Open Calculator", NOW - n * DAY, tools=("desktop.open_app",))
    assert routine_hint(history, "Text Mom: hi", now=NOW) is None
    assert routine_hint(history, "open calculator", now=NOW, routines=["Open Calculator"]) is None
    assert routine_hint(history, "Open Calculator", now=NOW) == "every day at 9 am"
