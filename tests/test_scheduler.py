"""Phase 7.3: firing reminders and running read-only routines."""

from __future__ import annotations

import dataclasses
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from navya.schedule import ScheduleStore
from navya.scheduler import Scheduler

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 18, 15, 0, tzinfo=IST)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=IST)


class Recorder:
    def __init__(self) -> None:
        self.shown: list[tuple[str, str]] = []

    def __call__(self, title: str, message: str, item: dict) -> None:
        self.shown.append((title, message))


def setup(tmp_path: Path, run=lambda goal: f"answer to {goal}"):
    store = ScheduleStore(tmp_path / "schedule.json")
    notes = Recorder()
    return store, notes, Scheduler(store, notes, run)


def test_a_due_reminder_pops_up_once(tmp_path: Path) -> None:
    store, notes, scheduler = setup(tmp_path)
    store.add("reminder", "call the bank", "at 5", NOW)
    assert scheduler.tick(at(18, 16)) == []
    scheduler.tick(at(18, 17))
    scheduler.tick(at(18, 17, 1))
    assert notes.shown == [("Reminder", "call the bank")]
    assert store.items() == []


def test_a_reminder_missed_while_navya_was_closed_fires_once_marked_late(tmp_path: Path) -> None:
    store, notes, scheduler = setup(tmp_path)
    store.add("reminder", "call the bank", "at 5", NOW)
    scheduler.tick(at(18, 19))
    assert notes.shown == [("Reminder", "call the bank (missed, was due 5:00 pm)")]


def test_a_due_routine_runs_and_reports_then_repeats(tmp_path: Path) -> None:
    ran: list[str] = []
    store, notes, scheduler = setup(tmp_path, run=lambda goal: ran.append(goal) or "3 files")
    store.add("routine", "what files are in my workspace", "every day at 9", NOW)
    scheduler.tick(at(19, 9))
    assert ran == ["what files are in my workspace"]
    assert notes.shown == [("Routine: what files are in my workspace", "3 files")]
    assert datetime.fromisoformat(store.items()[0]["next_run"]) == at(20, 9)


def test_a_missed_routine_is_not_run_late(tmp_path: Path) -> None:
    ran: list[str] = []
    store, notes, scheduler = setup(tmp_path, run=lambda goal: ran.append(goal) or "x")
    store.add("routine", "summarise notes.md", "every day at 9", NOW)
    scheduler.tick(at(19, 13))
    assert ran == []
    expected = "'summarise notes.md' was due 9:00 am; it runs next on Sun 20 Dec 9:00 am."
    assert notes.shown == [("Routine missed", expected)]
    assert datetime.fromisoformat(store.items()[0]["next_run"]) == at(20, 9)


def test_a_failing_routine_is_reported_and_does_not_loop(tmp_path: Path) -> None:
    def boom(goal: str) -> str:
        raise RuntimeError("model offline")

    store, notes, scheduler = setup(tmp_path, run=boom)
    store.add("routine", "summarise notes.md", "every day at 9", NOW)
    scheduler.tick(at(19, 9))
    scheduler.tick(at(19, 9, 1))
    assert notes.shown == [("Routine failed: summarise notes.md", "model offline")]


def test_ticks_never_overlap(tmp_path: Path) -> None:
    started, release = threading.Event(), threading.Event()

    def slow(goal: str) -> str:
        started.set()
        release.wait(5)
        return "done"

    store, notes, scheduler = setup(tmp_path, run=slow)
    store.add("routine", "summarise notes.md", "every day at 9", NOW)
    worker = threading.Thread(target=scheduler.tick, args=(at(19, 9),))
    worker.start()
    started.wait(5)
    assert scheduler.tick(at(19, 9)) == []  # busy: nothing runs twice
    release.set()
    worker.join(5)
    assert len(notes.shown) == 1


def test_routines_run_read_only(tmp_path: Path) -> None:
    from navya.agent import Agent
    from navya.evals.runner import build
    from navya.scheduler import read_only

    controller, infos, env = build(tmp_path)
    controller = read_only(controller)
    assert controller.settings.dry_run is True

    class Model:
        def __init__(self) -> None:
            self.turns = [
                {"done": False, "answer": "", "steps": [
                    {"name": "workspace.create_text_file", "expected_outcome": "o",
                     "arguments": {"relative_path": "routine.txt", "content": "hi"}}]},
                {"done": True, "answer": "Tried to write routine.txt", "steps": []},
            ]

        def complete(self, system: str, user: str, schema: dict | None = None) -> str:
            return json.dumps(self.turns.pop(0) if len(self.turns) > 1 else self.turns[0])

    Agent(Model(), controller, infos).run("every day at 9 write routine.txt")
    assert not (env.workspace / "routine.txt").exists()
    assert controller.approver is not None
    assert controller.approver(None) is False  # type: ignore[arg-type]
    assert dataclasses.is_dataclass(controller.settings)


def _outcome(answer: str = "", skipped: tuple[str, ...] = (), error: str | None = None,
             state: str = "completed"):
    from navya.agent import AgentOutcome
    from navya.schemas import TaskPlan, TaskState, ToolResult

    results = [ToolResult(tool_name=name, success=True, skipped=True, message="dry run")
               for name in skipped]
    return AgentOutcome(plan=TaskPlan(goal="g", summary="s", steps=[]), state=TaskState(state),
                        results=results, answer=answer, error=error)


def test_routine_reports_never_present_skipped_work_as_done() -> None:
    from navya.scheduler import routine_report

    assert routine_report(_outcome("You have 3 files.")) == "You have 3 files."
    assert routine_report(_outcome("I wrote it", skipped=("workspace.create_text_file",))) == (
        "Not done, routines only read and report: workspace.create_text_file.")
    assert routine_report(_outcome(error="model offline", state="failed")) == (
        "Stopped: model offline")
    assert routine_report(_outcome()) == "Finished with no answer."


def test_only_one_navya_handles_the_schedule(tmp_path: Path) -> None:
    from navya.scheduler import SchedulerLock

    first, second = SchedulerLock(tmp_path / "scheduler.lock"), SchedulerLock(tmp_path / "scheduler.lock")
    assert first.acquire() is True
    assert second.acquire() is False
    first.release()
    assert second.acquire() is True
    second.release()


def test_snoozing_a_fired_reminder_reminds_again(tmp_path: Path) -> None:
    store, _notes, scheduler = setup(tmp_path)
    item = store.add("reminder", "call the bank", "at 5", NOW)
    scheduler.tick(at(18, 17))
    assert store.items() == []
    scheduler.snooze(item, 10, at(18, 17))
    again = store.items()[0]
    assert again["text"] == "call the bank"
    assert datetime.fromisoformat(again["next_run"]) == at(18, 17, 10)


def test_startup_shortcut_path_uses_appdata(monkeypatch, tmp_path: Path) -> None:
    from navya.scheduler import startup_shortcut_path

    monkeypatch.setenv("APPDATA", str(tmp_path))
    expected = tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Navya Scheduler.lnk"
    assert startup_shortcut_path() == expected


def test_scheduler_launch_command_prefers_pythonw_and_validates_model(tmp_path: Path) -> None:
    import pytest

    from navya.scheduler import scheduler_launch_command

    py = tmp_path / "python.exe"
    pyw = tmp_path / "pythonw.exe"
    py.write_text("", encoding="utf-8")
    assert scheduler_launch_command("auto", False, python=py) == (
        str(py), "-m navya scheduler --model auto",
    )
    pyw.write_text("", encoding="utf-8")
    assert scheduler_launch_command("nvidia", True, python=py) == (
        str(pyw), "-m navya scheduler --model nvidia --speak",
    )
    with pytest.raises(ValueError):
        scheduler_launch_command("bad;model", False, python=py)


def test_cli_scheduler_startup_and_remove_in_temp_appdata(monkeypatch, tmp_path: Path) -> None:
    import sys

    from typer.testing import CliRunner

    from navya import cli
    from navya.scheduler import startup_shortcut_path

    if sys.platform != "win32":
        return
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    res = runner.invoke(cli.app, ["scheduler", "--startup", "--model", "nvidia", "--speak"])
    assert res.exit_code == 0, res.stdout
    shortcut = startup_shortcut_path()
    assert shortcut.is_file()
    assert "Navya Scheduler.lnk" in res.stdout

    removed = runner.invoke(cli.app, ["scheduler", "--remove-startup"])
    assert removed.exit_code == 0, removed.stdout
    assert not shortcut.exists()
    again = runner.invoke(cli.app, ["scheduler", "--remove-startup"])
    assert again.exit_code == 0
    assert "no startup shortcut" in again.stdout.lower()
