from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from navya.history import TaskHistory
from navya.schemas import TaskPlan, TaskResult, TaskState, ToolCall, ToolResult


def make(goal: str = "g", secret: str = "s3cret"):
    plan = TaskPlan(
        goal=goal,
        summary="s",
        steps=[ToolCall(name="system.time", arguments={}, expected_outcome="t")],
    )
    result = TaskResult(
        task_id=plan.task_id,
        state=TaskState.COMPLETED,
        results=[ToolResult(tool_name="system.time", success=True, message="ok", data={"page": secret})],
    )
    return plan, result


def test_records_and_lists_newest_first(tmp_path: Path) -> None:
    history = TaskHistory(tmp_path / "h.db")
    for goal in ("one", "two"):
        history.record(*make(goal))
    rows = history.recent(10)
    assert [r.goal for r in rows] == ["two", "one"]
    assert rows[0].state == "completed"
    assert rows[0].tools == ["system.time"]


def test_does_not_persist_tool_result_data(tmp_path: Path) -> None:
    history = TaskHistory(tmp_path / "h.db")
    history.record(*make(secret="PAGE-CONTENT-123"))
    assert b"PAGE-CONTENT-123" not in (tmp_path / "h.db").read_bytes()


def test_prune_removes_old_rows(tmp_path: Path) -> None:
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    history = TaskHistory(tmp_path / "h.db", retention_days=30, clock=lambda: now[0])
    history.record(*make("old"))
    now[0] += timedelta(days=45)
    history.record(*make("new"))
    assert [r.goal for r in history.recent(10)] == ["new"]
    now[0] += timedelta(days=45)
    assert history.prune() == 1
    assert history.recent(10) == []


def test_record_auto_prunes(tmp_path: Path) -> None:
    now = datetime(2026, 1, 31, tzinfo=UTC)
    history = TaskHistory(tmp_path / "h.db", retention_days=1, clock=lambda: now)
    history.record(*make("old"), when=now - timedelta(days=5))
    history.record(*make("new"), when=now)
    assert [r.goal for r in history.recent(10)] == ["new"]
