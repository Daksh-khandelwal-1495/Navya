"""Visible, dry-run-first command-line interface for Navya."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import BaseModel
from rich.console import Console

from navya.approvals import ApprovalRequest
from navya.audit import AuditLogger
from navya.config import Settings
from navya.controller import Approver, TaskController
from navya.planner import EchoArguments, MockPlanner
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
from navya.tools.system import register_system_tools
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


KEEP_OPTION = typer.Option(
    "--keep-screenshots", help="Keep screenshots captured during this task."
)


def _execute(plan: TaskPlan, live: bool, heading: str, keep_screenshots: bool = False) -> None:
    if live:
        confirm_live()
    controller = build_controller(live=live, approver=cli_approver if live else None)
    shots_dir = controller.settings.data_dir / "screenshots"
    before = set(shots_dir.glob("*.png")) if shots_dir.exists() else set()
    result: TaskResult = controller.run(plan)
    created = sorted((set(shots_dir.glob("*.png")) if shots_dir.exists() else set()) - before)
    if created and not keep_screenshots:
        removed = cleanup_screenshots(created)
        console.print(
            f"Screenshots deleted after task: {removed} (use --keep-screenshots to keep).",
            markup=False,
        )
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
def plan(goal: Annotated[str, typer.Argument(help="The task to plan.")]) -> None:
    """Print a deterministic structured plan without executing it."""

    task_plan = MockPlanner().plan(goal)
    console.print_json(task_plan.model_dump_json(indent=2))


@app.command()
def run(
    goal: Annotated[str, typer.Argument(help="The task to run.")],
    live: Annotated[bool, LIVE_OPTION] = False,
    keep_screenshots: Annotated[bool, KEEP_OPTION] = False,
) -> None:
    """Plan a goal and run it (dry-run unless --live)."""

    _execute(MockPlanner().plan(goal), live, "Navya run", keep_screenshots)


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
) -> None:
    """Show recent audit events."""

    path = Settings.default().data_dir / "audit.jsonl"
    if not path.exists():
        console.print("No audit events yet.", markup=False)
        return
    for line in path.read_text(encoding="utf-8").splitlines()[-max(count, 1) :]:
        event = json.loads(line)
        console.print(
            f"{event['timestamp']} {event['tool_name']} {event['decision']}/{event['outcome']}"
            f" - {event['message']}",
            markup=False,
        )
