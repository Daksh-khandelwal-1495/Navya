"""Visible, dry-run-first command-line interface for Navya."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from pydantic import BaseModel
from rich.console import Console

from navya.audit import AuditLogger
from navya.config import Settings
from navya.controller import TaskController
from navya.planner import EchoArguments, MockPlanner
from navya.policy import PolicyEngine
from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

app = typer.Typer(
    help="Navya: local intelligence, thoughtful action.", no_args_is_help=True
)
console = Console()


def echo_handler(arguments: BaseModel) -> dict[str, str]:
    """Return the validated message for the milestone's harmless mock tool."""

    return {"echo": EchoArguments.model_validate(arguments).message}


def build_controller(base_dir: Path | None = None) -> TaskController:
    """Build the milestone-one runtime with its sole harmless registered tool."""

    settings = Settings.default(base_dir)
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
    return TaskController(
        settings,
        registry,
        PolicyEngine(),
        AuditLogger(settings.data_dir / "audit.jsonl"),
    )


@app.command()
def status() -> None:
    """Show the current safe runtime status."""

    controller = build_controller()
    console.print("Navya status: DRY RUN")
    console.print(f"Data directory: {controller.settings.data_dir}")
    console.print(f"Registered tools: {', '.join(controller.registry.names())}")
    console.print(f"Maximum steps: {controller.settings.max_steps}")
    console.print(
        f"Default tool timeout: {controller.settings.tool_timeout_seconds:g}s"
    )


@app.command()
def plan(goal: Annotated[str, typer.Argument(help="The task to plan.")]) -> None:
    """Print a deterministic structured plan without executing it."""

    task_plan = MockPlanner().plan(goal)
    console.print_json(task_plan.model_dump_json(indent=2))


@app.command()
def run(
    goal: Annotated[str, typer.Argument(help="The task to run in dry-run mode.")],
) -> None:
    """Execute the deterministic mock plan with dry-run safeguards enabled."""

    task_plan = MockPlanner().plan(goal)
    result = build_controller().run(task_plan)
    console.print("Navya run: DRY RUN")
    console.print_json(result.model_dump_json(indent=2))
    if not result.state.value == "completed":
        raise typer.Exit(code=1)
