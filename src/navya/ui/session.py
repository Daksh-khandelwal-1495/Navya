"""Window-independent task runner used by the desktop UI."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from navya import cli
from navya.agent import Agent
from navya.audit import redact, scrub
from navya.controller import Approver, CancellationToken, TaskController
from navya.history import TaskHistory
from navya.observe import describe
from navya.receipt import model_label as receipt_model_label
from navya.schemas import TaskPlan, TaskResult

# label -> (kind, model or planner name)
_MODE_TABLE = {
    "Simple commands (no AI)": ("plan", "rules"),
    "Local AI agent": ("agent", "ollama"),
    "Cloud AI agent": ("agent", "cloud"),
}
MODES = list(_MODE_TABLE)
Emit = Callable[[str, str], None]


def default_mode() -> str:
    """Start on the strongest brain that is configured."""

    nvidia = (
        os.environ.get("NAVYA_CLOUD_ENABLED") == "1"
        and os.environ.get("NAVYA_CLOUD_PROVIDER") == "nvidia"
        and bool(os.environ.get("NAVYA_NVIDIA_API_KEY"))
    )
    if nvidia:
        return "Cloud AI agent"
    if os.environ.get("NAVYA_OLLAMA_MODEL"):
        return "Local AI agent"
    return MODES[0]


class UiSession:
    """Runs one task at a time and reports through ``emit(text, kind)``."""

    def __init__(self, emit: Emit, approve: Approver, base_dir: Path | None = None,
                 spotlight: Any = None) -> None:
        self.emit = emit
        self.approve = approve
        self.base_dir = base_dir
        self.spotlight = spotlight  # shows each step on screen (navya.spotlight.Spotlight)
        self.last_receipt: Path | None = None
        self.last_receipt_data: Any = None
        self._token: CancellationToken | None = None
        self._running = False
        self.instructions = ""  # your custom instructions (Settings)
        self.last_undo: Any = None  # navya.undo.UndoEntry of the last task, if it changed files
        self.undo_journal: Any = None
        self.auto_resume: float | None = None  # carry on this long after a takeover
        self.history: list[dict[str, str]] = []
        self.last_answer = ""

    def new_conversation(self) -> None:
        self.history.clear()
        self.emit("New conversation: earlier messages are forgotten.", "info")

    def pause(self) -> None:
        if self._token:
            self._token.pause()
            self.emit("Pause requested; takes effect before the next step.", "info")

    def resume(self) -> None:
        if self._token:
            self._token.resume()
            self.emit("Resume requested.", "info")

    def steer(self, text: str) -> str:
        """A follow-up typed while a task runs: 'noted' (the agent reads it at its next turn),
        'fixed plan' (Simple mode cannot change course) or 'idle' (nothing is running)."""

        token = self._token
        if token is None or token.cancelled or not self._running:
            return "idle"
        if not token.accepts_notes:
            return "fixed plan"
        token.add_note(text)
        return "noted"

    def stop(self) -> None:
        if self._token:
            self._token.cancel()
            self.emit("Stop requested.", "warning")

    def _controller(self, live: bool) -> TaskController:
        controller = cli.build_controller(
            self.base_dir,
            live=live,
            approver=self.approve if live else None,
            observer=lambda message: self.emit(message, "step"),
        )
        if self.spotlight is not None:
            controller.step_hooks.append(self.spotlight.step)
            for driver in (getattr(controller, "desktop", None),
                           getattr(controller, "whatsapp", None),
                           getattr(controller, "claude_app", None)):
                if driver is not None:
                    driver.on_target = self.spotlight.target
            desktop = getattr(controller, "desktop", None)
            point = getattr(self.spotlight, "point", None)
            if desktop is not None and point is not None:
                desktop.on_point = point
            marks = getattr(self.spotlight, "annotate", None)
            if desktop is not None and marks is not None:
                desktop.on_annotate = marks
        return controller

    def run(self, goal: str, mode: str, live: bool) -> str:
        """Run one task to the end and return its final state; never raises."""

        try:
            return self._run(goal.strip(), mode, live)
        except Exception as exc:  # noqa: BLE001 - the window must show errors, not die.
            self.emit(scrub(str(exc)) or type(exc).__name__, "error")
            return "failed"

    def _run(self, goal: str, mode: str, live: bool) -> str:
        if not goal:
            raise ValueError("Type a task first.")
        kind, name = _MODE_TABLE[mode]
        controller = self._controller(live)
        settings = controller.settings
        stop_file, pause_file = cli.stop_file(settings), cli.pause_file(settings)
        for stale in (stop_file, pause_file):
            stale.unlink(missing_ok=True)
        # ``navya stop`` / ``navya pause`` from a terminal work on window tasks too.
        self._token = CancellationToken(stop_file=stop_file, pause_file=pause_file)
        watcher = None
        if live and os.environ.get("NAVYA_TAKEOVER", "1") != "0":
            from navya.takeover import TakeoverMonitor

            watcher = TakeoverMonitor(self._token, notify=lambda m: self.emit(m, "warning"),
                                      auto_resume=self.auto_resume)
            watcher.start()
        self._running = True
        self.last_undo = None
        self.undo_journal = getattr(controller, "undo_journal", None)
        try:
            return self._run_task(goal, kind, name, live, controller, settings, stop_file)
        finally:
            self._running = False
            self.last_undo = getattr(controller, "last_undo", None)
            for late in self._token.take_notes():
                self.emit(f"I finished before reading your note “{late}”. Send it again "
                          "as a new request.", "warning")
            if watcher is not None:
                watcher.stop()
            if self.spotlight is not None:
                self.spotlight.finish()

    def _run_task(
        self, goal: str, kind: str, name: str, live: bool, controller: TaskController,
        settings: Any, stop_file: Path,
    ) -> str:
        assert self._token is not None
        self.emit(f"{cli.mode_banner(live)} - {goal}", "heading")
        shots = settings.data_dir / "screenshots"
        before = cli._screenshots(shots)
        plan: TaskPlan
        result: TaskResult
        answer = ""
        started = time.monotonic()
        model_label, remote = "Rules (on this PC)", False
        if kind == "plan":
            plan = cli.make_planner(name).plan(goal)
            count = len(plan.steps)
            self.emit(f"Plan ({count} step{'' if count == 1 else 's'})", "info")
            for number, step in enumerate(plan.steps, start=1):
                self.emit(f"  {number}. {step.name} {redact(step.arguments) or ''}", "info")
            try:
                result = controller.run(plan, self._token)
            finally:
                controller.end_task()
        else:
            infos = [t for t in cli.tool_infos(controller.registry) if t.name != "system.echo"]
            model = cli.make_model(name, infos)
            remote = bool(getattr(model, "remote", True))
            model_label = receipt_model_label(model)
            if name == "cloud":
                self.emit("Your task and tool results are sent to a remote model.", "warning")
            outcome = Agent(model, controller, infos, instructions=self.instructions).run(
                goal, self._token, history=self.history)
            plan, result, answer = outcome.plan, outcome.as_result(), outcome.answer
            self.history = [*self.history, {"request": goal, "answer": answer or (outcome.error or "")}][-5:]
        cli._finish_screenshots(shots, before, keep=False)
        TaskHistory(settings.data_dir / "history.db", settings.history_retention_days).record(
            plan, result
        )
        for item in result.results:
            kind = "skipped" if item.skipped else "result" if item.success else "error"
            self.emit(describe(item), kind)
        self.last_answer = ""
        if answer and not any(r.skipped for r in result.results):
            self.last_answer = scrub(answer)
            self.emit(f"Model's answer (unverified): {self.last_answer}", "answer")
        if result.error:
            self.emit(result.error, "error")
        self._receipt(plan, result, settings, model_label, remote, time.monotonic() - started, answer)
        return result.state.value

    def _receipt(self, plan: TaskPlan, result: TaskResult, settings: Any, model: str,
                 remote: bool, seconds: float, answer: str) -> None:
        """Save a Task Receipt card; a failure here never fails the task."""

        from navya.receipt import receipt_for_task

        try:
            data, path = receipt_for_task(plan, result, settings.data_dir, model, remote, seconds,
                                          answer)
        except Exception as exc:  # noqa: BLE001
            self.emit(f"Could not make the task receipt: {scrub(str(exc))}", "warning")
            return
        self.last_receipt, self.last_receipt_data = path, data
        self.emit(str(path), "receipt")
