"""Your week with Navya: "What did you do for me this week?"

Built only from the task history kept on this PC (data/history.db). It counts what really
happened: steps that succeeded and were not just previewed in dry run. Nothing is estimated.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from navya.history import TaskHistory
from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

RECAP_TOOL = "history.recap"

# What a step counts as, in the order the recap lists them.
KINDS: dict[str, tuple[str, ...]] = {
    "files changed": ("workspace.create_text_file", "workspace.copy_file", "workspace.move_file",
                      "workspace.create_folder"),
    "messages sent": ("messaging.whatsapp_send", "messaging.whatsapp_send_file",
                      "messaging.whatsapp_to_self"),
    "apps opened": ("desktop.open_app",),
    "reminders and routines": ("schedule.add_reminder", "schedule.add_routine"),
    "things shown on screen": ("desktop.point_at", "desktop.annotate"),
    "watches started": ("watch.start",),
    "questions to Claude": ("apps.ask_claude",),
}
_SINGULAR = {"files changed": "file changed", "messages sent": "message sent",
             "apps opened": "app opened", "reminders and routines": "reminder or routine",
             "things shown on screen": "thing shown on screen",
             "watches started": "watch started", "questions to Claude": "question to Claude"}


def recap(history: TaskHistory, days: int = 7, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    rows = history.since(now - timedelta(days=days))
    finished = [(row, done) for row, done in rows if row.state == "completed"]
    did: Counter[str] = Counter()
    previews = 0
    for row, done in finished:
        ran = done if done is not None else row.tools  # older rows: assume the plan ran
        if done is not None and len(done) < len(row.tools):
            previews += 1
        for tool in ran:
            for kind, names in KINDS.items():
                if tool in names:
                    did[kind] += 1
    asked: Counter[str] = Counter()
    first_wording: dict[str, str] = {}
    for row, _done in rows:
        key = " ".join(row.goal.casefold().split())
        asked[key] += 1
        first_wording[key] = row.goal  # the latest wording
    favourites = [{"request": first_wording[k], "times": n}
                  for k, n in asked.most_common(3) if n > 1]
    days_seen: Counter[str] = Counter()
    for row, _done in rows:
        try:
            days_seen[datetime.fromisoformat(row.created_at).astimezone(UTC).strftime("%A")] += 1
        except ValueError:
            continue
    return {
        "recap_days": days, "tasks": len(rows), "finished": len(finished),
        "not_finished": len(rows) - len(finished),
        "did": {kind: did[kind] for kind in KINDS if did[kind]},
        "favourites": favourites, "previews": previews,
        "busiest_day": days_seen.most_common(1)[0][0] if days_seen else "",
    }


def describe_recap(data: dict[str, Any]) -> str:
    days = int(data.get("recap_days", 7))
    span = "today" if days == 1 else f"in the last {days} days"
    if not data.get("tasks"):
        return f"{span[:1].upper()}{span[1:]} Navya has no tasks in its history yet."
    plural = "" if data["tasks"] == 1 else "s"
    opening = (f"{span[:1].upper()}{span[1:]} you gave Navya {data['tasks']} task{plural}; "
               f"{data['finished']} finished")
    parts = [opening]
    if data.get("not_finished"):
        parts[-1] += f" and {data['not_finished']} stopped or failed"
    did = [f"{n} {(_SINGULAR[k] if n == 1 else k)}" for k, n in data.get("did", {}).items()]
    if did:
        parts.append("Navya did: " + ", ".join(did))
    if data.get("previews"):
        parts.append(f"{data['previews']} task{'' if data['previews'] == 1 else 's'} only "
                     "previewed (dry run), not counted")
    if data.get("favourites"):
        top = data["favourites"][0]
        parts.append(f"most asked: “{top['request']}” ({top['times']} times)")
    if data.get("busiest_day") and days > 1:
        parts.append(f"busiest day: {data['busiest_day']}")
    return ". ".join(parts) + "."


class RecapArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(default=7, ge=1, le=31)


def register_recap_tool(registry: ToolRegistry, history: TaskHistory,
                        now: Callable[[], datetime] | None = None) -> None:
    def run(raw: Any) -> dict[str, Any]:
        days = RecapArguments.model_validate(raw).days
        return recap(history, days, now() if now else None)

    registry.register(ToolDefinition(
        name=RECAP_TOOL,
        description="Sum up what Navya did for the user over the last N days (1 = today, 7 = "
        "this week, 30 = this month), from the history on this PC.",
        input_model=RecapArguments, risk=RiskLevel.READ_ONLY, handler=run,
    ))
