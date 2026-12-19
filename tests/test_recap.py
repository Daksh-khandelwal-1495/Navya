"""Your week with Navya: a recap built only from the history kept on this PC."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from navya.history import TaskHistory
from navya.recap import RECAP_TOOL, recap, register_recap_tool
from navya.schemas import TaskPlan, TaskResult, TaskState, ToolCall, ToolResult

NOW = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)  # a Saturday


def record(history: TaskHistory, goal: str, tools: list[str], when: datetime,
           state: TaskState = TaskState.COMPLETED, skipped: bool = False) -> None:
    plan = TaskPlan(task_id=uuid4(), goal=goal, summary="s",
                    steps=[ToolCall(name=t, arguments={}, expected_outcome="o") for t in tools])
    results = [ToolResult(tool_name=t, success=True, message="ok", skipped=skipped) for t in tools]
    history.record(plan, TaskResult(task_id=plan.task_id, state=state, results=results), when)


@pytest.fixture
def history(tmp_path: Path) -> TaskHistory:
    h = TaskHistory(tmp_path / "history.db", retention_days=60, clock=lambda: NOW)
    day = timedelta(days=1)
    record(h, "What time is it?", ["system.time"], NOW - day)
    record(h, "what time is it?", ["system.time"], NOW - 2 * day)
    record(h, "Create a file named a.txt with text: hi", ["workspace.create_text_file"], NOW - day)
    record(h, "Text Mom on WhatsApp: home soon", ["messaging.whatsapp_send"], NOW - 2 * day)
    record(h, "Text Mom on WhatsApp: preview", ["messaging.whatsapp_send"], NOW - 2 * day,
           skipped=True)  # dry run: did not happen
    record(h, "Open Calculator", ["desktop.open_app"], NOW - 3 * day)
    record(h, "Remind me to stretch in 20 minutes", ["schedule.add_reminder"], NOW - 3 * day)
    record(h, "Do something hard", ["desktop.click"], NOW - 2 * day, state=TaskState.FAILED)
    record(h, "Old task", ["workspace.create_text_file"], NOW - 10 * day)
    return h


def test_recap_counts_only_what_really_happened_this_week(history: TaskHistory) -> None:
    data = recap(history, days=7, now=NOW)
    assert data["tasks"] == 8 and data["finished"] == 7 and data["not_finished"] == 1
    assert data["did"] == {"files changed": 1, "messages sent": 1, "apps opened": 1,
                           "reminders and routines": 1}
    assert data["favourites"][0] == {"request": "What time is it?", "times": 2}
    assert data["busiest_day"] == "Thursday"  # four tasks on 17 December
    assert data["previews"] == 1  # the dry-run send


def test_today_and_an_empty_week(history: TaskHistory, tmp_path: Path) -> None:
    today = recap(history, days=1, now=NOW)
    assert today["tasks"] == 2
    empty = recap(TaskHistory(tmp_path / "none.db", clock=lambda: NOW), days=7, now=NOW)
    assert empty["tasks"] == 0 and empty["did"] == {}


def test_old_history_rows_without_done_tools_still_count(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:  # the table as it was before Phase 11
        db.execute("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,"
                   " goal TEXT NOT NULL, state TEXT NOT NULL, tools TEXT NOT NULL, error TEXT)")
        db.execute("INSERT INTO tasks VALUES ('1', ?, 'Open Paint', 'completed', "
                   "'[\"desktop.open_app\"]', NULL)", ((NOW - timedelta(days=1)).isoformat(),))
    data = recap(TaskHistory(path, clock=lambda: NOW), days=7, now=NOW)
    assert data["did"] == {"apps opened": 1}


def test_recap_tool_and_wording(history: TaskHistory) -> None:
    from navya.observe import describe_data
    from navya.registry import ToolRegistry

    registry = ToolRegistry()
    register_recap_tool(registry, history, now=lambda: NOW)
    data = registry.get(RECAP_TOOL).handler({"days": 7})
    text = describe_data(data)
    assert text.startswith("In the last 7 days")
    assert "8 tasks" in text and "1 message sent" in text and "Thursday" in text
    assert registry.get(RECAP_TOOL).risk.value == "read_only"


@pytest.mark.parametrize("goal,days", [
    ("What did you do for me this week?", 7), ("weekly recap", 7), ("My week with Navya", 7),
    ("What did you do today?", 1), ("What have you done for me this month?", 30),
])
def test_simple_mode_recaps(goal: str, days: int) -> None:
    from navya.planners.rules import RulePlanner

    plan = RulePlanner().plan(goal)
    assert [(s.name, s.arguments) for s in plan.steps] == [(RECAP_TOOL, {"days": days})]
