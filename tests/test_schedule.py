"""Phase 7.1: time phrases and the schedule store."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from navya.schedule import (
    ScheduleError,
    ScheduleStore,
    describe,
    next_occurrence,
    parse_when,
)

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 18, 15, 0, tzinfo=IST)  # Friday 3:00 pm


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=IST)


@pytest.mark.parametrize("phrase, first, repeat", [
    ("in 10 minutes", NOW + timedelta(minutes=10), "once"),
    ("in 2 hours", NOW + timedelta(hours=2), "once"),
    ("in 1 hour", NOW + timedelta(hours=1), "once"),
    ("at 5", at(18, 17), "once"),                 # next 5 o'clock: 5 pm today
    ("at 5pm", at(18, 17), "once"),
    ("at 5:30 pm", at(18, 17, 30), "once"),
    ("at 17:30", at(18, 17, 30), "once"),
    ("at 2", at(19, 2), "once"),                  # 2 pm has passed: 2 am tomorrow
    ("at 9am", at(19, 9), "once"),
    ("at noon", at(19, 12), "once"),
    ("tomorrow at 9", at(19, 9), "once"),
    ("tomorrow at 9pm", at(19, 21), "once"),
    ("every day at 9", at(19, 9), "daily"),
    ("daily at 18:00", at(18, 18), "daily"),
    ("every weekday at 8:30", at(21, 8, 30), "weekdays"),   # Friday afternoon -> Monday
    ("every Monday at 9am", at(21, 9), "weekly"),
    ("every friday at 4pm", at(18, 16), "weekly"),         # still later today
])
def test_time_phrases(phrase: str, first: datetime, repeat: str) -> None:
    when, rule = parse_when(phrase, NOW)
    assert when == first
    assert rule["repeat"] == repeat


@pytest.mark.parametrize("phrase", ["sometime", "at 25", "at 9:75", "in 0 minutes",
                                    "in 500 days", "every blursday at 9", ""])
def test_unclear_times_are_refused(phrase: str) -> None:
    with pytest.raises(ScheduleError):
        parse_when(phrase, NOW)


def test_the_time_phrase_can_sit_inside_a_sentence() -> None:
    when, rule = parse_when("remind me tomorrow at 9 to water the plants", NOW)
    assert when == at(19, 9) and rule["repeat"] == "once"


def test_next_occurrence_of_repeating_rules() -> None:
    _, weekdays = parse_when("every weekday at 8:30", NOW)
    assert next_occurrence(weekdays, at(21, 8, 30)) == at(22, 8, 30)   # Mon -> Tue
    assert next_occurrence(weekdays, at(25, 8, 30)) == at(28, 8, 30)   # Fri -> Mon
    _, weekly = parse_when("every Monday at 9am", NOW)
    assert next_occurrence(weekly, at(21, 9)) == at(28, 9)
    _, once = parse_when("in 10 minutes", NOW)
    assert next_occurrence(once, NOW) is None


def test_store_adds_lists_and_cancels(tmp_path: Path) -> None:
    store = ScheduleStore(tmp_path / "schedule.json")
    store.add("reminder", "call the bank", "at 5", NOW)
    store.add("routine", "what files are in my workspace", "every weekday at 9", NOW)
    items = store.items()
    assert [i["text"] for i in items] == ["call the bank", "what files are in my workspace"]
    assert store.cancel("bank") == 1
    assert [i["text"] for i in store.items()] == ["what files are in my workspace"]
    assert store.cancel("nothing like this") == 0


def test_due_items_and_running_them(tmp_path: Path) -> None:
    store = ScheduleStore(tmp_path / "schedule.json")
    reminder = store.add("reminder", "call the bank", "at 5", NOW)
    routine = store.add("routine", "summarise notes.md", "every day at 9", NOW)
    assert store.due(at(18, 16)) == []
    assert [i["id"] for i in store.due(at(18, 17))] == [reminder["id"]]
    store.mark_ran(reminder["id"], at(18, 17))
    assert all(i["id"] != reminder["id"] for i in store.items())   # one-off: gone
    store.mark_ran(routine["id"], at(19, 9))
    again = next(i for i in store.items() if i["id"] == routine["id"])
    assert datetime.fromisoformat(again["next_run"]) == at(20, 9)
    assert datetime.fromisoformat(again["last_run"]) == at(19, 9)


def test_snooze_moves_a_reminder(tmp_path: Path) -> None:
    store = ScheduleStore(tmp_path / "schedule.json")
    item = store.add("reminder", "call the bank", "at 5", NOW)
    store.snooze(item["id"], 10, at(18, 17))
    moved = store.items()[0]
    assert datetime.fromisoformat(moved["next_run"]) == at(18, 17, 10)


def test_store_survives_restarts_is_bounded_and_tolerates_corruption(tmp_path: Path) -> None:
    path = tmp_path / "schedule.json"
    ScheduleStore(path).add("reminder", "stretch", "in 10 minutes", NOW)
    assert ScheduleStore(path).items()[0]["text"] == "stretch"
    small = ScheduleStore(tmp_path / "small.json", limit=2)
    small.add("reminder", "a", "in 10 minutes", NOW)
    small.add("reminder", "b", "in 10 minutes", NOW)
    with pytest.raises(ScheduleError, match="at most 2"):
        small.add("reminder", "c", "in 10 minutes", NOW)
    with pytest.raises(ScheduleError):
        small.add("reminder", "x" * 301, "in 10 minutes", NOW)
    (tmp_path / "bad.json").write_text("{nope", encoding="utf-8")
    assert ScheduleStore(tmp_path / "bad.json").items() == []


def test_descriptions_are_plain(tmp_path: Path) -> None:
    store = ScheduleStore(tmp_path / "schedule.json")
    reminder = store.add("reminder", "call the bank", "at 5", NOW)
    routine = store.add("routine", "summarise notes.md", "every weekday at 9", NOW)
    assert describe(reminder) == "reminder 'call the bank' at Fri 18 Dec 5:00 pm"
    assert describe(routine) == ("routine 'summarise notes.md' every weekday at 9:00 am "
                                 "(next Mon 21 Dec 9:00 am)")


def test_brief_form_for_the_sidebar(tmp_path: Path) -> None:
    from navya.schedule import brief

    store = ScheduleStore(tmp_path / "schedule.json")
    assert brief(store.add("reminder", "call the bank", "at 5", NOW)) == "Fri 5:00 pm · call the bank"
    assert brief(store.add("routine", "check notes", "every weekday at 9", NOW)) == (
        "Weekdays 9:00 am · check notes")
    assert brief(store.add("routine", "plan week", "every monday at 8", NOW)) == (
        "Mondays 8:00 am · plan week")
