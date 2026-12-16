"""Visible, dry-run-first command-line interface for Navya."""

from __future__ import annotations

import dataclasses
import json
import signal
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import BaseModel
from rich.console import Console

from navya.approvals import ApprovalRequest
from navya.audit import AuditLogger, verify_chain
from navya.config import Settings
from navya.controller import Approver, CancellationToken, TaskController
from navya.history import TaskHistory
from navya.planner import EchoArguments, MockPlanner, Planner, PlanningError
from navya.planners.model import CloudPlanner, OllamaPlanner, ToolInfo
from navya.planners.rules import RulePlanner
from navya.policy import PolicyEngine
from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel, TaskPlan, TaskResult, ToolCall
from navya.tools.browser import BrowserService, register_browser_tool
from navya.tools.desktop import DesktopService, PywinautoBackend, register_desktop_tools
from navya.tools.screenshot import (
    ScreenshotService,
    cleanup_screenshots,
    register_screenshot_tool,
)
from navya.tools.system import register_policy_tools, register_system_tools
from navya.tools.window import register_window_tool
from navya.tools.workspace import WorkspaceService, register_workspace_tools

app = typer.Typer(
    help="Navya: local intelligence, thoughtful action.", no_args_is_help=True
)
console = Console()

LIVE_OPTION = typer.Option(
    "--live", help="Enable real actions after typed confirmation. Default is dry-run."
)


def echo_handler(arguments: BaseModel) -> dict[str, str]:
    """Return the validated message for the harmless mock tool."""

    return {"echo": EchoArguments.model_validate(arguments).message}


def build_controller(
    base_dir: Path | None = None, live: bool = False, approver: Approver | None = None
) -> TaskController:
    """Build the runtime with every registered tool; dry-run unless ``live``."""

    settings = Settings.default(base_dir)
    if live:
        settings = dataclasses.replace(settings, dry_run=False)
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="system.echo",
            description="Record a goal in the local task result.",
            input_model=EchoArguments,
            risk=RiskLevel.READ_ONLY,
            handler=echo_handler,
        )
    )
    register_system_tools(registry)
    register_policy_tools(registry)
    register_window_tool(registry)
    register_desktop_tools(registry, DesktopService(PywinautoBackend()))
    assert settings.workspace_root is not None
    register_workspace_tools(registry, WorkspaceService(settings.workspace_root))
    register_screenshot_tool(registry, ScreenshotService(settings.data_dir / "screenshots"))
    register_browser_tool(registry, BrowserService(settings.data_dir / "browser_profile"))
    return TaskController(
        settings,
        registry,
        PolicyEngine(),
        AuditLogger(settings.data_dir / "audit.jsonl"),
        approver=approver,
    )


def mode_banner(live: bool) -> str:
    """Visible session mode for every command that can act."""

    return "LIVE ACTIONS" if live else "DRY RUN"


def confirm_live() -> None:
    """Require a typed confirmation before enabling real actions."""

    console.print(
        "LIVE ACTIONS: Navya will perform real actions. "
        "Every consequential action still needs your approval.",
        markup=False,
        style="bold red",
    )
    if typer.prompt("Type LIVE to continue").strip() != "LIVE":
        console.print("Live mode not enabled.", markup=False)
        raise typer.Exit(code=2)


def cli_approver(request: ApprovalRequest) -> bool:
    """Ask the user to approve exactly one action."""

    console.print(f"Approval needed: {request.operation}", markup=False)
    console.print(f"  Target: {request.target}", markup=False)
    console.print(f"  Effect: {request.consequence}", markup=False)
    return typer.confirm("Approve this single action?", default=False)


PLANNER_OPTION = typer.Option(
    "--planner", help="Planner: rules (default), mock, ollama, or cloud (opt-in)."
)


def tool_infos(registry: ToolRegistry) -> list[ToolInfo]:
    """Describe registered tools to a model planner (without risk levels)."""

    infos: list[ToolInfo] = []
    for name in registry.names():
        tool = registry.get(name)
        if name == "policy.blocked_action":
            continue
        props = tool.input_model.model_json_schema().get("properties", {})
        infos.append(
            ToolInfo(name, tool.description, {k: str(v.get("type", "any")) for k, v in props.items()})
        )
    return infos


def make_planner(kind: str) -> Planner:
    """Build a planner by name; model planners only propose, policy still gates."""

    controller = build_controller()
    max_steps = controller.settings.max_steps
    infos = tool_infos(controller.registry)
    if kind == "rules":
        return RulePlanner()
    if kind == "mock":
        return MockPlanner()
    if kind == "ollama":
        return OllamaPlanner.from_env(infos, max_steps=max_steps)
    if kind == "cloud":
        planner = CloudPlanner.from_env(infos, max_steps=max_steps)
        console.print(CloudPlanner.notice, markup=False, style="bold yellow")
        return planner
    raise typer.BadParameter("Planner must be one of: rules, mock, ollama, cloud.")


def plan_goal(goal: str, planner_name: str) -> TaskPlan:
    """Plan a goal, turning planner failures into a clean CLI exit."""

    try:
        return make_planner(planner_name).plan(goal)
    except PlanningError as exc:
        console.print(f"Planning failed: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


KEEP_OPTION = typer.Option(
    "--keep-screenshots", help="Keep screenshots captured during this task."
)


def stop_file(settings: Settings) -> Path:
    return settings.data_dir / "STOP"


@contextmanager
def stop_controls(settings: Settings) -> Iterator[CancellationToken]:
    """Emergency stop for one task: Ctrl+C or ``navya stop`` from another terminal."""

    path = stop_file(settings)
    path.unlink(missing_ok=True)  # a stale request must not block a new task
    token = CancellationToken(stop_file=path)

    def interrupt(_signum: int, _frame: object) -> None:
        if token.cancelled:
            raise KeyboardInterrupt  # second Ctrl+C: leave immediately
        token.cancel()
        console.print("Stop requested.", markup=False)

    previous = signal.signal(signal.SIGINT, interrupt)
    try:
        yield token
    finally:
        signal.signal(signal.SIGINT, previous)


def _execute(plan: TaskPlan, live: bool, heading: str, keep_screenshots: bool = False) -> None:
    if live:
        confirm_live()
    controller = build_controller(live=live, approver=cli_approver if live else None)
    shots_dir = controller.settings.data_dir / "screenshots"
    before = set(shots_dir.glob("*.png")) if shots_dir.exists() else set()
    with stop_controls(controller.settings) as token:
        result: TaskResult = controller.run(plan, token)
    created = sorted((set(shots_dir.glob("*.png")) if shots_dir.exists() else set()) - before)
    if created and not keep_screenshots:
        removed = cleanup_screenshots(created)
        console.print(
            f"Screenshots deleted after task: {removed} (use --keep-screenshots to keep).",
            markup=False,
        )
    settings = controller.settings
    TaskHistory(
        settings.data_dir / "history.db", settings.history_retention_days
    ).record(plan, result)
    console.print(f"{heading}: {mode_banner(live)}", markup=False)
    console.print_json(result.model_dump_json(indent=2))
    if result.state.value != "completed":
        raise typer.Exit(code=1)


@app.command()
def status() -> None:
    """Show the current safe runtime status."""

    controller = build_controller()
    console.print(f"Navya status: {mode_banner(not controller.settings.dry_run)}", markup=False)
    console.print(f"Data directory: {controller.settings.data_dir}", markup=False)
    console.print("Registered tools:", markup=False)
    for name in controller.registry.names():
        console.print(f"  {name}", markup=False)
    console.print(f"Maximum steps: {controller.settings.max_steps}", markup=False)
    console.print(
        f"Default tool timeout: {controller.settings.tool_timeout_seconds:g}s", markup=False
    )


@app.command()
def tools() -> None:
    """List registered tools with risk levels."""

    registry = build_controller().registry
    for name in registry.names():
        tool = registry.get(name)
        console.print(f"{name} [{tool.risk.value}] - {tool.description}", markup=False)


@app.command()
def plan(
    goal: Annotated[str, typer.Argument(help="The task to plan.")],
    planner: Annotated[str, PLANNER_OPTION] = "rules",
) -> None:
    """Print a structured plan without executing it."""

    task_plan = plan_goal(goal, planner)
    console.print_json(task_plan.model_dump_json(indent=2))


@app.command()
def run(
    goal: Annotated[str, typer.Argument(help="The task to run.")],
    live: Annotated[bool, LIVE_OPTION] = False,
    keep_screenshots: Annotated[bool, KEEP_OPTION] = False,
    planner: Annotated[str, PLANNER_OPTION] = "rules",
) -> None:
    """Plan a goal and run it (dry-run unless --live)."""

    _execute(plan_goal(goal, planner), live, "Navya run", keep_screenshots)


@app.command()
def call(
    tool: Annotated[str, typer.Argument(help="Registered tool name.")],
    args: Annotated[str, typer.Option("--args", help="Tool arguments as a JSON object.")] = "{}",
    live: Annotated[bool, LIVE_OPTION] = False,
    keep_screenshots: Annotated[bool, KEEP_OPTION] = False,
) -> None:
    """Run a single registered tool through the full policy pipeline."""

    try:
        parsed: Any = json.loads(args)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"--args is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise typer.BadParameter("--args must be a JSON object.")
    task_plan = TaskPlan(
        goal=f"call {tool} {args}"[:2000],
        summary="Direct single-tool call.",
        steps=[ToolCall(name=tool, arguments=parsed, expected_outcome="Tool returns a result.")],
    )
    _execute(task_plan, live, "Navya call", keep_screenshots)


@app.command()
def log(
    count: Annotated[int, typer.Option("-n", help="Number of recent events.")] = 20,
    verify: Annotated[bool, typer.Option("--verify", help="Check the log for tampering.")] = False,
) -> None:
    """Show recent audit events or verify the log's hash chain."""

    path = Settings.default().data_dir / "audit.jsonl"
    if not path.exists():
        console.print("No audit events yet.", markup=False)
        return
    if verify:
        bad = verify_chain(path)
        if bad is not None:
            console.print(f"Audit log altered or damaged at line {bad}.", markup=False)
            raise typer.Exit(code=1)
        console.print("Audit log chain is intact.", markup=False)
        return
    for line in path.read_text(encoding="utf-8").splitlines()[-max(count, 1) :]:
        event = json.loads(line)
        console.print(
            f"{event['timestamp']} {event['tool_name']} {event['decision']}/{event['outcome']}"
            f" - {event['message']}",
            markup=False,
        )


@app.command()
def history(
    count: Annotated[int, typer.Option("-n", help="Number of recent tasks.")] = 20,
    prune: Annotated[bool, typer.Option("--prune", help="Delete tasks past retention.")] = False,
) -> None:
    """Show recent task history (metadata only) or prune expired entries."""

    settings = Settings.default()
    store = TaskHistory(settings.data_dir / "history.db", settings.history_retention_days)
    if prune:
        console.print(f"Pruned {store.prune()} task(s).", markup=False)
        return
    for row in store.recent(count):
        console.print(
            f"{row.created_at} {row.state} {', '.join(row.tools) or '-'} - {row.goal}",
            markup=False,
        )


@app.command()
def stop() -> None:
    """Emergency stop: cancel the task running from this folder."""

    path = stop_file(Settings.default())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("stop", encoding="utf-8")
    console.print("Stop requested.", markup=False)
