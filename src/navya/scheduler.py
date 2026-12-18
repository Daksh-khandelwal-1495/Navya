"""Fires due reminders and runs due routines, read-only.

Routines run unattended, so they get a controller in dry run whose approver always
declines: read-only steps run, anything that would change something is skipped. That is
enforced by the controller, not by asking the model to behave.
"""

from __future__ import annotations

import dataclasses
import sys
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import IO, Any

from navya.agent import AgentOutcome
from navya.audit import scrub
from navya.controller import TaskController
from navya.schedule import ScheduleStore, moment, time_of_day

Notify = Callable[[str, str, dict[str, Any]], None]
_GRACE = timedelta(minutes=10)  # later than this counts as missed (Navya was closed)


def read_only(controller: TaskController) -> TaskController:
    """Make a controller safe to run unattended: dry run, and every approval declined."""

    controller.settings = dataclasses.replace(controller.settings, dry_run=True)
    controller.approver = lambda _request: False
    return controller


class Scheduler:
    """Call ``tick`` regularly (the window does every 20 s); it never runs twice at once."""

    def __init__(self, store: ScheduleStore, notify: Notify,
                 run_routine: Callable[[str], str], grace: timedelta = _GRACE) -> None:
        self.store, self.notify, self.run_routine, self.grace = store, notify, run_routine, grace
        self._busy = threading.Lock()

    def tick(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now = now or datetime.now().astimezone()
        if not self._busy.acquire(blocking=False):
            return []  # a routine from the previous tick is still running
        try:
            fired = []
            for item in self.store.due(now):
                due = datetime.fromisoformat(item["next_run"])
                late = now - due > self.grace
                self.store.mark_ran(item["id"], now)  # first, so a crash never repeats it
                self._fire(item, due, late)
                fired.append(item)
            return fired
        finally:
            self._busy.release()

    def snooze(self, item: dict[str, Any], minutes: int = 10,
               now: datetime | None = None) -> None:
        """Remind again in ``minutes``; the fired reminder itself is already done."""

        now = now or datetime.now().astimezone()
        self.store.add("reminder", item["text"], f"in {minutes} minutes", now)

    def _fire(self, item: dict[str, Any], due: datetime, late: bool) -> None:
        text = item["text"]
        if item["kind"] == "reminder":
            missed = f" (missed, was due {time_of_day(due)})" if late else ""
            self.notify("Reminder", text + missed, item)
            return
        if late:
            upcoming = next((i for i in self.store.items() if i["id"] == item["id"]), None)
            then = f"; it runs next on {moment(datetime.fromisoformat(upcoming['next_run']))}" \
                if upcoming else ""
            self.notify("Routine missed", f"'{text}' was due {time_of_day(due)}{then}.", item)
            return
        try:
            answer = self.run_routine(text)
        except Exception as exc:  # noqa: BLE001 - reported to the user, never retried in a loop
            self.notify(f"Routine failed: {text}", str(exc) or type(exc).__name__, item)
            return
        self.notify(f"Routine: {text}", answer, item)


def routine_report(outcome: AgentOutcome) -> str:
    """What a routine found, without ever presenting skipped work as done."""

    skipped = sorted({r.tool_name for r in outcome.results if r.skipped})
    if skipped:
        return f"Not done, routines only read and report: {', '.join(skipped)}."
    if outcome.state.value != "completed" and outcome.error:
        return f"Stopped: {scrub(outcome.error)}"
    return scrub(outcome.answer) if outcome.answer else "Finished with no answer."


class SchedulerLock:
    """Only one Navya (the window or ``navya scheduler``) fires reminders, so none fire twice."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._file: IO[bytes] | None = None

    def acquire(self) -> bool:
        if self._file is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")  # noqa: SIM115 - held open while the lock is held
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:  # pragma: no cover - Navya targets Windows
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._file = handle
        return True

    def release(self) -> None:
        if self._file is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            self._file.close()
            self._file = None
