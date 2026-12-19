"""Smart suggestions, learnt only from your own task history on this PC.

- ``suggestions``: a few requests worth one click on the new-chat screen, favouring what you
  usually ask around this time of day.
- ``routine_hint``: after you've asked the same thing on three different days, a ready-made
  "every day at 9 am" so the reply can offer to make it a routine.

Requests that send messages or ask Claude are never suggested (repeating them should always be
a fresh decision), and neither are failed tasks or things that are already routines.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from navya.history import TaskHistory

LOOKBACK = timedelta(days=30)
NEVER_SUGGEST = frozenset({"messaging.whatsapp_send", "messaging.whatsapp_send_file",
                           "messaging.whatsapp_to_self", "apps.ask_claude"})


@dataclass(frozen=True)
class Suggestion:
    goal: str
    why: str


def _key(goal: str) -> str:
    return " ".join(goal.casefold().split()).rstrip("?.! ")


def _usable(history: TaskHistory, now: datetime) -> list[tuple[str, str, datetime]]:
    """(key, wording, local time) of finished tasks worth repeating, oldest first."""

    zone = now.tzinfo or UTC
    rows = []
    for row, done in history.since(now - LOOKBACK):
        tools = set(row.tools) | set(done or [])
        if row.state != "completed" or tools & NEVER_SUGGEST:
            continue
        try:
            when = datetime.fromisoformat(row.created_at).astimezone(zone)
        except ValueError:
            continue
        rows.append((_key(row.goal), row.goal, when))
    return rows


def _near(hour: int, other: int) -> bool:
    return min((hour - other) % 24, (other - hour) % 24) <= 1


def suggestions(history: TaskHistory, now: datetime | None = None, limit: int = 3,
                routines: list[str] | None = None) -> list[Suggestion]:
    now = now or datetime.now().astimezone()
    skip = {_key(r) for r in routines or []}
    count: Counter[str] = Counter()
    near: Counter[str] = Counter()
    wording: dict[str, str] = {}
    for key, goal, when in _usable(history, now):
        if key in skip:
            continue
        count[key] += 1
        wording[key] = goal  # the latest wording
        if _near(now.hour, when.hour):
            near[key] += 1
    ranked = sorted((k for k in count if count[k] >= 2 or near[k]),
                    key=lambda k: (-(count[k] + 2 * near[k]), -count[k]))
    return [Suggestion(wording[k], "you often ask this around now" if near[k] >= 2
                       else f"you've asked this {count[k]} time{'' if count[k] == 1 else 's'}")
            for k in ranked[:limit]]


def _clock(hour: int) -> str:
    return f"{hour % 12 or 12} {'am' if hour < 12 else 'pm'}"


def routine_hint(history: TaskHistory, goal: str, now: datetime | None = None,
                 routines: list[str] | None = None) -> str | None:
    """'every day at 9 am' once ``goal`` was asked on 3+ different days; else None."""

    now = now or datetime.now().astimezone()
    key = _key(goal)
    if key in {_key(r) for r in routines or []}:
        return None
    times = [when for k, _goal, when in _usable(history, now) if k == key]
    if len({t.date() for t in times}) < 3:
        return None
    hour = Counter(t.hour for t in times).most_common(1)[0][0]
    return f"every day at {_clock(hour)}"
