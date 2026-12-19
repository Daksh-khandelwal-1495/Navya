"""SQLite task history with retention. Stores metadata only, never tool output."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from navya.audit import scrub
from navya.schemas import TaskPlan, TaskResult


@dataclass(frozen=True, slots=True)
class HistoryRow:
    """One recorded task."""

    task_id: str
    created_at: str
    goal: str
    state: str
    tools: list[str]
    error: str | None


class TaskHistory:
    """Append/list/prune task metadata in a local SQLite file."""

    def __init__(
        self,
        path: Path,
        retention_days: int = 30,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.path = path
        self.retention_days = retention_days
        self._clock = clock
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS tasks (task_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,"
                " goal TEXT NOT NULL, state TEXT NOT NULL, tools TEXT NOT NULL, error TEXT)"
            )
            columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
            if "done_tools" not in columns:  # tables made before Phase 11
                db.execute("ALTER TABLE tasks ADD COLUMN done_tools TEXT")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def record(self, plan: TaskPlan, result: TaskResult, when: datetime | None = None) -> None:
        """Store task metadata and prune expired rows."""

        stamp = (when or self._clock()).isoformat()
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO tasks (task_id, created_at, goal, state, tools, error,"
                " done_tools) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(plan.task_id),
                    stamp,
                    scrub(plan.goal)[:500],
                    result.state.value,
                    json.dumps([step.name for step in plan.steps]),
                    scrub(result.error) if result.error else None,
                    # what really happened: succeeded and not just previewed in dry run
                    json.dumps([r.tool_name for r in result.results
                                if r.success and not r.skipped]),
                ),
            )
        self.prune()

    def recent(self, limit: int = 20) -> list[HistoryRow]:
        """Newest tasks first."""

        with self._connect() as db:
            rows = db.execute(
                "SELECT task_id, created_at, goal, state, tools, error FROM tasks"
                " ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (max(limit, 1),),
            ).fetchall()
        return [HistoryRow(r[0], r[1], r[2], r[3], json.loads(r[4]), r[5]) for r in rows]

    def since(self, start: datetime) -> list[tuple[HistoryRow, list[str] | None]]:
        """Tasks from ``start`` on, oldest first, each with the tools that really ran
        (None for rows recorded before that was kept)."""

        with self._connect() as db:
            rows = db.execute(
                "SELECT task_id, created_at, goal, state, tools, error, done_tools FROM tasks"
                " WHERE created_at >= ? ORDER BY created_at, rowid", (start.isoformat(),),
            ).fetchall()
        return [(HistoryRow(r[0], r[1], r[2], r[3], json.loads(r[4]), r[5]),
                 json.loads(r[6]) if r[6] is not None else None) for r in rows]

    def prune(self) -> int:
        """Delete tasks older than the retention window; returns rows removed."""

        cutoff = (self._clock() - timedelta(days=self.retention_days)).isoformat()
        with self._connect() as db:
            return db.execute("DELETE FROM tasks WHERE created_at < ?", (cutoff,)).rowcount
