"""Window-independent task runner used by the desktop UI."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from navya import cli
from navya.agent import Agent
from navya.audit import redact, scrub
from navya.controller import Approver, CancellationToken, TaskController
from navya.history import TaskHistory
from navya.schemas import TaskPlan, TaskResult, ToolResult

# label -> (kind, model or planner name)
_MODE_TABLE = {
    "Simple commands (no AI)": ("plan", "rules"),
    "Local AI agent": ("agent", "ollama"),
    "Cloud AI agent": ("agent", "cloud"),
}
MODES = list(_MODE_TABLE)
Emit = Callable[[str, str], None]


def describe(result: ToolResult) -> str:
    """Turn a tool result into short readable text."""

    data: dict[str, Any] = result.data
    if result.skipped:
        return f"{result.tool_name}: not done (dry run)"
    if not result.success:
        return f"{result.tool_name}: {result.message}"
    if "files" in data:
        body = ", ".join(data["files"]) or "no files yet"
        return f"{result.tool_name}: files: {body}"
    for key in ("content", "text", "utc", "title", "path", "launched", "clicked", "typed_into"):
        if key in data:
            value = str(data[key])
            if key == "title" and "headings" in data:
                value += "\n  " + "\n  ".join(str(h) for h in data["headings"][:12])
            return f"{result.tool_name}: {value[:1500]}"
    if "controls" in data:
        names = ", ".join(c["name"] for c in data["controls"][:60])
        return f"{result.tool_name}: {names}"
    return f"{result.tool_name}: done"


class UiSession:
    """Runs one task at a time and reports through ``emit(text, kind)``."""

    def __init__(self, emit: Emit, approve: Approver, base_dir: Path | None = None) -> None:
        self.emit = emit
        self.approve = approve
        self.base_dir = base_dir
        self._token: CancellationToken | None = None

    def pause(self) -> None:
        if self._token:
            self._token.pause()
            self.emit("Pause requested; takes effect before the next step.", "info")

    def resume(self) -> None:
        if self._token:
            self._token.resume()
            self.emit("Resume requested.", "info")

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
        self.emit(f"{cli.mode_banner(live)} - {goal}", "heading")
        shots = settings.data_dir / "screenshots"
        before = cli._screenshots(shots)
        plan: TaskPlan
        result: TaskResult
        answer = ""
        if kind == "plan":
            plan = cli.make_planner(name).plan(goal)
            count = len(plan.steps)
            self.emit(f"Plan ({count} step{'' if count == 1 else 's'})", "info")
            for number, step in enumerate(plan.steps, start=1):
                self.emit(f"  {number}. {step.name} {redact(step.arguments) or ''}", "info")
            result = controller.run(plan, self._token)
        else:
            infos = [t for t in cli.tool_infos(controller.registry) if t.name != "system.echo"]
            model = cli.make_model(name, infos)
            if name == "cloud":
                self.emit("Your task and tool results are sent to a remote model.", "warning")
            outcome = Agent(model, controller, infos).run(goal, self._token)
            plan, result, answer = outcome.plan, outcome.as_result(), outcome.answer
        cli._finish_screenshots(shots, before, keep=False)
        TaskHistory(settings.data_dir / "history.db", settings.history_retention_days).record(
            plan, result
        )
        for item in result.results:
            self.emit(describe(item), "result" if item.success else "error")
        if answer and not any(r.skipped for r in result.results):
            self.emit(f"Model's answer (unverified): {scrub(answer)}", "answer")
        if result.error:
            self.emit(result.error, "error")
        return result.state.value
