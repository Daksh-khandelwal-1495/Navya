"""Reminders and routines: when things should happen, kept on this PC.

Time phrases are parsed here, deterministically, so a model never does time arithmetic.
Times are local wall-clock times, stored with their UTC offset.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

_MAX_TEXT = 300
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_TIME = re.compile(
    r"(?P<word>noon|midnight)|(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>[ap]\.?m\.?)?(?![\w:])",
    re.IGNORECASE,
)
_IN = re.compile(r"\bin\s+(\d+)\s*(minutes?|mins?|hours?|hrs?)\b", re.IGNORECASE)
_EVERY = re.compile(
    r"\b(every\s+day|daily|every\s+weekday|every\s+(" + "|".join(_DAYS) + r"))\b",
    re.IGNORECASE,
)
Rule = dict[str, Any]
_FILLER = {"the", "my", "a", "an", "to", "for", "about", "of", "reminder", "reminders",
           "routine", "routines", "one", "scheduled", "all"}


class ScheduleError(ValueError):
    """A time phrase or schedule change that Navya will not guess at."""


def _clock(phrase: str) -> tuple[int, int, bool]:
    """Hour, minute, and whether the hour is unambiguous (am/pm or 24-hour)."""

    match = _TIME.search(phrase)
    if match is None:
        raise ScheduleError(f"No time found in {phrase!r}; say e.g. 'at 5 pm' or 'in 10 minutes'.")
    if match.group("word"):
        return (12, 0, True) if match.group("word").casefold() == "noon" else (0, 0, True)
    hour, minute = int(match.group("h")), int(match.group("m") or 0)
    ampm = (match.group("ap") or "").casefold().replace(".", "")
    if minute > 59 or hour > 23 or (ampm and not 1 <= hour <= 12):
        raise ScheduleError(f"{match.group(0)!r} is not a time of day.")
    if ampm:
        return (hour % 12) + (12 if ampm == "pm" else 0), minute, True
    return hour, minute, hour == 0 or hour > 12


def next_occurrence(rule: Rule, after: datetime) -> datetime | None:
    """The first run of a repeating rule strictly after ``after``; None for one-off rules."""

    if rule["repeat"] == "once":
        return None
    day = after.replace(hour=rule["hour"], minute=rule["minute"], second=0, microsecond=0)
    for _ in range(8):
        if day > after and (
            rule["repeat"] == "daily"
            or (rule["repeat"] == "weekdays" and day.weekday() < 5)
            or (rule["repeat"] == "weekly" and day.weekday() == rule["weekday"])
        ):
            return day
        day += timedelta(days=1)
    raise ScheduleError(f"Cannot work out when {rule!r} runs next.")  # pragma: no cover


def parse_when(phrase: str, now: datetime) -> tuple[datetime, Rule]:
    """First run and rule for phrases like 'at 5', 'in 10 minutes', 'every weekday at 9'."""

    text = " ".join(phrase.split())
    if relative := _IN.search(text):
        amount, unit = int(relative.group(1)), relative.group(2).casefold()
        minutes = amount * (60 if unit.startswith("h") else 1)
        if not 1 <= minutes <= 7 * 24 * 60:
            raise ScheduleError("Say a delay between 1 minute and 7 days.")
        return now + timedelta(minutes=minutes), {"repeat": "once", "phrase": relative.group(0)}
    if every := _EVERY.search(text):
        words = every.group(1).casefold().split()
        hour, minute, _explicit = _clock(text[every.end():])
        rule: Rule = {"hour": hour, "minute": minute, "phrase": text[every.start():]}
        if words[-1] in ("day", "daily") or words == ["daily"]:
            rule["repeat"] = "daily"
        elif words[-1] == "weekday":
            rule["repeat"] = "weekdays"
        else:
            rule.update(repeat="weekly", weekday=_DAYS.index(words[-1]))
        first = next_occurrence(rule, now)
        assert first is not None
        return first, rule
    if re.search(r"\b(every|each)\b", text, re.IGNORECASE):
        raise ScheduleError("Repeat every day, every weekday, or every <day of the week>.")
    tomorrow = re.search(r"\btomorrow\b", text, re.IGNORECASE)
    at = re.search(r"\bat\s+(.*)$", text, re.IGNORECASE)
    if not at:
        raise ScheduleError(f"No time found in {phrase!r}; say e.g. 'at 5 pm' or 'in 10 minutes'.")
    hour, minute, explicit = _clock(at.group(1))
    base = now.replace(second=0, microsecond=0)
    if tomorrow:  # "tomorrow at 9" means 9 as written (9 am) unless am/pm says otherwise
        candidates = [(base + timedelta(days=1)).replace(hour=hour, minute=minute)]
    else:  # "at 5": the next 5 o'clock, am or pm, that is still ahead
        hours = [hour] if explicit else sorted({hour % 12, hour % 12 + 12})
        candidates = [(base + timedelta(days=d)).replace(hour=h, minute=minute)
                      for d in (0, 1) for h in hours]
    future = [c for c in candidates if c > now]
    if not future:  # pragma: no cover - two days of candidates always include a future one
        raise ScheduleError("That time has passed.")
    return min(future), {"repeat": "once", "phrase": at.group(0)}


def time_of_day(when: datetime) -> str:
    hour = when.hour % 12 or 12
    return f"{hour}:{when.minute:02d} {'am' if when.hour < 12 else 'pm'}"


def moment(when: datetime) -> str:
    return f"{when:%a} {when.day} {when:%b} {time_of_day(when)}"


def describe(item: dict[str, Any]) -> str:
    """'reminder 'call the bank' at Fri 18 Dec 5:00 pm' and similar."""

    rule, when = item["rule"], datetime.fromisoformat(item["next_run"])
    head = f"{item['kind']} '{item['text']}'"
    if rule["repeat"] == "once":
        return f"{head} at {moment(when)}"
    every = {"daily": "every day", "weekdays": "every weekday"}.get(
        rule["repeat"], f"every {_DAYS[rule.get('weekday', 0)].capitalize()}"
    )
    at = time_of_day(when.replace(hour=rule["hour"], minute=rule["minute"]))
    return f"{head} {every} at {at} (next {moment(when)})"


def brief(item: dict[str, Any]) -> str:
    """Short form for narrow lists: 'Fri 5:00 pm · call the bank', 'Weekdays 9:00 am · ...'."""

    rule, when = item["rule"], datetime.fromisoformat(item["next_run"])
    if rule["repeat"] == "once":
        head = f"{when:%a} {time_of_day(when)}"
    else:
        days = {"daily": "Daily", "weekdays": "Weekdays"}.get(
            rule["repeat"], f"{_DAYS[rule.get('weekday', 0)].capitalize()}s"
        )
        head = f"{days} {time_of_day(when)}"
    return f"{head} · {item['text']}"


class ScheduleStore:
    """Scheduled reminders and routines in a small JSON file, at most ``limit`` of them."""

    def __init__(self, path: Path, limit: int = 100) -> None:
        self.path, self.limit = path, limit
        self._lock = threading.RLock()

    def _load(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = data.get("items", []) if isinstance(data, dict) else []
        return [i for i in items if isinstance(i, dict) and {"id", "next_run", "rule"} <= i.keys()]

    def _save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)

    def items(self) -> list[dict[str, Any]]:
        return sorted(self._load(), key=lambda i: datetime.fromisoformat(i["next_run"]))

    def add(self, kind: str, text: str, when: str, now: datetime) -> dict[str, Any]:
        if kind not in ("reminder", "routine"):
            raise ScheduleError(f"Unknown kind {kind!r}.")
        text = " ".join(text.split())
        if not text or len(text) > _MAX_TEXT:
            raise ScheduleError(f"Say what to do in 1 to {_MAX_TEXT} characters.")
        first, rule = parse_when(when, now)
        item = {"id": uuid.uuid4().hex[:8], "kind": kind, "text": text, "rule": rule,
                "next_run": first.isoformat(), "last_run": None, "created": now.isoformat()}
        with self._lock:
            items = self._load()
            if len(items) >= self.limit:
                raise ScheduleError(f"Navya keeps at most {self.limit} scheduled items; cancel one.")
            self._save([*items, item])
        return item

    def cancel(self, words: str) -> int:
        """Cancel items by id, by text containing ``words``, or whose text has all its words.

        Filler such as 'the', 'my' or 'reminder' is ignored, so 'the plants reminder' finds
        'water the plants'. Filler alone matches nothing.
        """

        needle = " ".join(words.split()).casefold()
        wanted = set(re.findall(r"[\w']+", needle)) - _FILLER
        if not needle or not wanted:
            return 0

        def matches(item: dict[str, Any]) -> bool:
            text = item["text"].casefold()
            return item["id"] == needle or needle in text or wanted <= set(re.findall(r"[\w']+", text))

        with self._lock:
            items = self._load()
            kept = [i for i in items if not matches(i)]
            self._save(kept)
        return len(items) - len(kept)

    def due(self, now: datetime) -> list[dict[str, Any]]:
        return [i for i in self.items() if datetime.fromisoformat(i["next_run"]) <= now]

    def mark_ran(self, item_id: str, now: datetime) -> None:
        with self._lock:
            items, kept = self._load(), []
            for item in items:
                if item["id"] == item_id:
                    upcoming = next_occurrence(item["rule"], now)
                    if upcoming is None:
                        continue  # one-off: done
                    item = {**item, "next_run": upcoming.isoformat(), "last_run": now.isoformat()}
                kept.append(item)
            self._save(kept)

    def snooze(self, item_id: str, minutes: int, now: datetime) -> None:
        with self._lock:
            item = next((i for i in self._load() if i["id"] == item_id), None)
            if item is None:
                return
            if item["rule"]["repeat"] == "once":
                items = [{**i, "next_run": (now + timedelta(minutes=minutes)).isoformat()}
                         if i["id"] == item_id else i for i in self._load()]
                self._save(items)
                return
            self.mark_ran(item_id, now)  # a repeating item keeps its rule; snooze a copy
            self.add(item["kind"], item["text"], f"in {minutes} minutes", now)


class _ReminderArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=_MAX_TEXT)
    when: str = Field(min_length=1, max_length=80)


class _RoutineArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal: str = Field(min_length=1, max_length=_MAX_TEXT)
    when: str = Field(min_length=1, max_length=80)


class _CancelArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=_MAX_TEXT)


class _NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


def register_schedule_tools(
    registry: ToolRegistry, store: ScheduleStore,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
) -> None:
    """Reminders and routines; what and when must be the user's own words."""

    def cancel(words: str) -> dict[str, Any]:
        removed = store.cancel(words)
        if removed == 0:  # an error, so a model cannot report a cancel that did not happen
            listed = "; ".join(describe(i) for i in store.items()) or "nothing"
            raise ScheduleError(f"Nothing scheduled matches {words!r}. Scheduled: {listed}.")
        return {"cancelled": removed}

    def reminder(a: Any) -> dict[str, Any]:
        args = _ReminderArguments.model_validate(a)
        return {"scheduled_item": describe(store.add("reminder", args.message, args.when, now()))}

    def routine(a: Any) -> dict[str, Any]:
        args = _RoutineArguments.model_validate(a)
        return {"scheduled_item": describe(store.add("routine", args.goal, args.when, now()))}

    registry.register(ToolDefinition(
        name="schedule.add_reminder",
        description="Pop up a reminder later. message: what to remind about, copied from the "
                    "request; when: the time phrase copied exactly, e.g. 'at 5', 'in 10 "
                    "minutes', 'tomorrow at 9', 'every weekday at 9'.",
        input_model=_ReminderArguments, risk=RiskLevel.LOCAL_WRITE, handler=reminder,
        goal_bound_fields=("message", "when"),
    ))
    registry.register(ToolDefinition(
        name="schedule.add_routine",
        description="Run a task later or repeatedly and report the answer, e.g. 'every weekday "
                    "at 9' + 'tell me what is due in notes.md'. goal and when are copied from "
                    "the request. Routines can only read and report, never change anything.",
        input_model=_RoutineArguments, risk=RiskLevel.LOCAL_WRITE, handler=routine,
        goal_bound_fields=("goal", "when"),
    ))
    registry.register(ToolDefinition(
        name="schedule.list",
        description="List scheduled reminders and routines.",
        input_model=_NoArguments, risk=RiskLevel.READ_ONLY,
        handler=lambda _a: {"scheduled": [describe(i) for i in store.items()]},
    ))
    registry.register(ToolDefinition(
        name="schedule.cancel",
        description="Cancel scheduled items whose text contains these words from the request.",
        input_model=_CancelArguments, risk=RiskLevel.LOCAL_WRITE,
        handler=lambda a: cancel(_CancelArguments.model_validate(a).text),
        goal_bound_fields=("text",),
    ))
