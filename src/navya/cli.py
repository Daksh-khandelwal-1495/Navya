"""Visible, dry-run-first command-line interface for Navya."""

from __future__ import annotations

import dataclasses
import json
import os
import signal
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, cast

import typer
from pydantic import BaseModel
from rich.console import Console

from navya.agent import Agent, Model
from navya.approvals import ApprovalRequest
from navya.audit import AuditLogger, redact, scrub, verify_chain
from navya.config import Settings
from navya.controller import Approver, CancellationToken, Observer, TaskController
from navya.env_file import load_env_file
from navya.history import TaskHistory
from navya.memory import MemoryStore, register_memory_tools
from navya.observe import describe
from navya.planner import EchoArguments, MockPlanner, Planner, PlanningError
from navya.planners.model import CloudPlanner, OllamaPlanner, ToolInfo
from navya.planners.openai_compat import (
    NVIDIA_DEFAULT_MODEL,
    NVIDIA_FAST_MODEL,
    OpenAICompatibleModel,
)
from navya.planners.rules import RulePlanner
from navya.policy import PolicyEngine
from navya.prefs import Preferences
from navya.privacy import capture_private_safe, set_user_private
from navya.recap import register_recap_tool
from navya.registry import ToolDefinition, ToolRegistry
from navya.schedule import ScheduleStore, register_schedule_tools
from navya.schemas import RiskLevel, TaskPlan, TaskResult, ToolCall
from navya.skillpacks import SkillTrust, discover
from navya.tools.browser import BrowserService, register_browser_tool
from navya.tools.claude_app import (
    ASK_TOOL,
    ClaudeAppAsker,
    PywinautoClaude,
    claude_app_enabled,
    register_claude_app_tool,
)
from navya.tools.clipboard import ClipboardService, register_clipboard_tools
from navya.tools.desktop import (
    DesktopAccessError,
    DesktopService,
    PywinautoBackend,
    register_desktop_tools,
)
from navya.tools.messaging import (
    FILE_TOOL,
    SELF_MESSAGE_TOOL,
    SEND_TOOL,
    PywinautoWhatsApp,
    WhatsAppMessenger,
    WhatsAppSelfMessenger,
    chat_reading_enabled,
    contact_messaging_enabled,
    register_messaging_tool,
    register_whatsapp_tools,
    self_messaging_enabled,
)
from navya.tools.ocr import register_ocr_tool
from navya.tools.screenshot import (
    ScreenshotService,
    cleanup_screenshots,
    register_screenshot_tool,
)
from navya.tools.system import register_policy_tools, register_system_tools
from navya.tools.vision import (
    DESCRIBE_TOOL,
    FIND_ICON_TOOL,
    register_icon_tools,
    register_vision_tool,
)
from navya.tools.window import register_window_tool
from navya.tools.workspace import (
    WorkspaceService,
    register_folder_opener,
    register_workspace_tools,
)
from navya.undo import UndoJournal
from navya.voice import VoiceError, listen_once
from navya.watch import register_watch_tools, shared_watcher

app = typer.Typer(
    help="Navya: local intelligence, thoughtful action.", no_args_is_help=True
)
console = Console()


@app.callback()
def _startup() -> None:
    """Navya: local intelligence, thoughtful action."""

    load_env_file()

LIVE_OPTION = typer.Option(
    "--live", help="Enable real actions after typed confirmation. Default is dry-run."
)


def echo_handler(arguments: BaseModel) -> dict[str, str]:
    """Return the validated message for the harmless mock tool."""

    return {"echo": EchoArguments.model_validate(arguments).message}


def skills_root(base_dir: Path | None = None) -> Path:
    """Where user skills live: NAVYA_SKILLS_DIR, else ./skills."""

    return Path(os.environ.get("NAVYA_SKILLS_DIR") or (base_dir or Path.cwd()) / "skills")


def enabled_skills(settings: Settings, known_tools: set[str], base_dir: Path | None = None) -> list[Any]:
    """Valid skills the user enabled and has not edited since."""

    packs, _problems = discover(skills_root(base_dir), known_tools)
    trust = SkillTrust(settings.data_dir / "skills.json")
    return [p for p in packs if trust.status(p) == "enabled"]


def build_controller(
    base_dir: Path | None = None,
    live: bool = False,
    approver: Approver | None = None,
    observer: Observer | None = None,
) -> TaskController:
    """Build the runtime with every registered tool; dry-run unless ``live``."""

    settings = Settings.default(base_dir)
    if live:
        settings = dataclasses.replace(settings, dry_run=False)
    set_user_private(Preferences(settings.data_dir / "ui.json").private_apps)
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
    register_ocr_tool(registry)
    desktop = DesktopService(PywinautoBackend())
    register_desktop_tools(registry, desktop)
    assert settings.workspace_root is not None
    files = WorkspaceService(settings.workspace_root)
    undo_journal = UndoJournal(files.root, settings.data_dir / "undo")
    files.journal = undo_journal
    register_workspace_tools(registry, files)
    register_folder_opener(registry, files)
    register_watch_tools(registry, shared_watcher(), desktop, files)
    register_clipboard_tools(registry, ClipboardService())
    register_recap_tool(registry, TaskHistory(settings.data_dir / "history.db",
                                              settings.history_retention_days))
    register_screenshot_tool(
        registry, ScreenshotService(settings.data_dir / "screenshots", capture_image=capture_private_safe)
    )
    register_browser_tool(registry, BrowserService(settings.data_dir / "browser_profile"))
    memory_store = MemoryStore(settings.data_dir / "memory.json")
    register_memory_tools(registry, memory_store)
    register_schedule_tools(registry, ScheduleStore(settings.data_dir / "schedule.json"))
    allowed_external: frozenset[str] = frozenset()
    whatsapp = PywinautoWhatsApp()  # one app driver for every WhatsApp tool (and Spotlight)
    if self_messaging_enabled():
        register_messaging_tool(
            registry,
            WhatsAppSelfMessenger(whatsapp, os.environ.get("NAVYA_WHATSAPP_SELF_NAME", "")),
        )
        allowed_external = frozenset({SELF_MESSAGE_TOOL})
    if contact_messaging_enabled() or chat_reading_enabled():
        register_whatsapp_tools(
            registry, WhatsAppMessenger(whatsapp), files,
            send=contact_messaging_enabled(), read=chat_reading_enabled(),
        )
        if contact_messaging_enabled():
            allowed_external = allowed_external | {SEND_TOOL, FILE_TOOL}
    claude_app = PywinautoClaude()
    if claude_app_enabled():
        register_claude_app_tool(registry, ClaudeAppAsker(claude_app))
        allowed_external = allowed_external | {ASK_TOOL}
    if os.environ.get("NAVYA_CLOUD_SHARE_SCREENSHOTS") == "1":
        try:
            vision = OpenAICompatibleModel.nvidia_from_env()
        except PlanningError:
            vision = None  # cloud not configured: the local OCR tool still works
        if vision is not None:
            register_vision_tool(registry, vision)
            register_icon_tools(registry, desktop, vision)
            allowed_external = allowed_external | {DESCRIBE_TOOL, FIND_ICON_TOOL}
    packs = enabled_skills(settings, set(registry.names()), base_dir)
    for pack in packs:
        for skill_app in pack.apps:
            try:
                desktop.add_app(skill_app)
            except DesktopAccessError:
                continue  # two skills defining one app: the first wins
    controller = TaskController(
        settings,
        registry,
        PolicyEngine(allowed_external=allowed_external),
        AuditLogger(settings.data_dir / "audit.jsonl"),
        approver=approver,
        observer=observer or (lambda message: console.print(message, markup=False)),
        skill_packs=packs,
    )
    controller.task_end_hooks.append(desktop.clear_grants)
    controller.memory = memory_store  # type: ignore[attr-defined]  # matched facts for "my ..."
    controller.desktop = desktop  # type: ignore[attr-defined]  # Spotlight hooks onto it
    controller.whatsapp = whatsapp  # type: ignore[attr-defined]
    controller.undo_journal = undo_journal  # type: ignore[attr-defined]
    controller.last_undo = None  # type: ignore[attr-defined]

    def close_undo_entry() -> None:
        controller.last_undo = undo_journal.finish(controller.current_goal)  # type: ignore[attr-defined]

    controller.task_end_hooks.append(close_undo_entry)
    controller.claude_app = claude_app  # type: ignore[attr-defined]
    return controller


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


def _start_spotlight(controller: TaskController, wanted: bool) -> Any:
    """Spotlight on its own thread for a terminal run; None when off or unavailable."""

    from navya.spotlight import spotlight_enabled

    if not wanted or not spotlight_enabled():
        return None
    from navya.ui.spotlight_thread import BackgroundSpotlight

    background = BackgroundSpotlight()
    light = background.start()
    if light is None:
        return None
    controller.step_hooks.append(light.step)
    for driver in (getattr(controller, "desktop", None), getattr(controller, "whatsapp", None),
                   getattr(controller, "claude_app", None)):
        if driver is not None:
            driver.on_target = light.target
    desktop = getattr(controller, "desktop", None)
    if desktop is not None:
        desktop.on_point = light.point
        desktop.on_annotate = light.annotate
    return background


def _print_receipt(plan: TaskPlan, result: TaskResult, settings: Settings, engine: Any,
                   seconds: float, answer: str) -> None:
    from navya.receipt import model_label, receipt_for_task

    try:
        _data, path = receipt_for_task(plan, result, settings.data_dir, model_label(engine),
                                       bool(getattr(engine, "remote", True)), seconds, answer)
    except Exception as exc:  # noqa: BLE001 - a receipt never fails the task
        console.print(f"Could not make the task receipt: {scrub(str(exc))}", markup=False)
        return
    console.print(f"Task receipt: {path}", markup=False)


def cli_approver(request: ApprovalRequest) -> bool:
    """Ask the user to approve exactly one action."""

    console.print(f"Approval needed: {request.operation}", markup=False)
    console.print(f"  Target: {request.target}", markup=False)
    console.print(f"  Effect: {request.consequence}", markup=False)
    if "external_side_effect" in request.consequence:
        console.print("  This SENDS something outside your computer.", markup=False, style="bold red")
        return typer.prompt("Type SEND to send it, anything else to cancel", default="").strip() == "SEND"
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
        return RulePlanner(allow_self_message=self_messaging_enabled(),
                           allow_claude_app=claude_app_enabled())
    if kind == "mock":
        return MockPlanner()
    if kind == "ollama":
        return OllamaPlanner.from_env(infos, max_steps=max_steps)
    if kind in {"cloud", "nvidia"} and (
        kind == "nvidia" or os.environ.get("NAVYA_CLOUD_PROVIDER") == "nvidia"
    ):
        nvidia = OpenAICompatibleModel.nvidia_from_env(infos, max_steps=max_steps)
        console.print(OpenAICompatibleModel.notice, markup=False, style="bold yellow")
        return cast(Planner, nvidia)
    if kind == "cloud":
        planner = CloudPlanner.from_env(infos, max_steps=max_steps)
        console.print(CloudPlanner.notice, markup=False, style="bold yellow")
        return planner
    raise typer.BadParameter("Planner must be one of: rules, mock, ollama, cloud, nvidia.")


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


def pause_file(settings: Settings) -> Path:
    return settings.data_dir / "PAUSE"


def show_plan(plan: TaskPlan) -> None:
    """Print every planned step, with secrets hidden, before anything runs."""

    count = len(plan.steps)
    console.print(f"Plan ({count} step{'' if count == 1 else 's'}):", markup=False)
    for number, step in enumerate(plan.steps, start=1):
        detail = f" {json.dumps(redact(step.arguments))}" if step.arguments else ""
        console.print(f"  {number}. {step.name}{detail}", markup=False, soft_wrap=True)


def stop_file(settings: Settings) -> Path:
    return settings.data_dir / "STOP"


@contextmanager
def stop_controls(settings: Settings, watch_user: bool = False) -> Iterator[CancellationToken]:
    """Emergency stop for one task: Ctrl+C or ``navya stop`` from another terminal.

    For live tasks it also lets you take over: move the mouse to pause, Esc twice to stop.
    """

    path = stop_file(settings)
    path.unlink(missing_ok=True)  # a stale request must not block a new task
    held = pause_file(settings)
    held.unlink(missing_ok=True)
    token = CancellationToken(stop_file=path, pause_file=held)

    def interrupt(_signum: int, _frame: object) -> None:
        if token.cancelled:
            raise KeyboardInterrupt  # second Ctrl+C: leave immediately
        token.cancel()
        console.print("Stop requested.", markup=False)

    previous = signal.signal(signal.SIGINT, interrupt)
    watcher = None
    if watch_user and os.environ.get("NAVYA_TAKEOVER", "1") != "0":
        from navya import takeover

        watcher = takeover.TakeoverMonitor(
            token, notify=lambda message: console.print(message, markup=False, style="bold yellow")
        )
        watcher.start()
    try:
        yield token
    finally:
        if watcher is not None:
            watcher.stop()
        signal.signal(signal.SIGINT, previous)


def _execute(plan: TaskPlan, live: bool, heading: str, keep_screenshots: bool = False) -> None:
    show_plan(plan)
    if live:
        confirm_live()
    controller = build_controller(live=live, approver=cli_approver if live else None)
    shots_dir = controller.settings.data_dir / "screenshots"
    before = _screenshots(shots_dir)
    with stop_controls(controller.settings, watch_user=live) as token:
        try:
            result: TaskResult = controller.run(plan, token)
        finally:
            controller.end_task()
    _finish_screenshots(shots_dir, before, keep_screenshots)
    if getattr(controller, "last_undo", None) is not None:
        console.print("Changed files in the workspace. Put them back with: navya undo", markup=False)
    settings = controller.settings
    TaskHistory(
        settings.data_dir / "history.db", settings.history_retention_days
    ).record(plan, result)
    console.print(f"{heading}: {mode_banner(live)}", markup=False)
    console.print_json(result.model_dump_json(indent=2))
    if result.state.value != "completed":
        raise typer.Exit(code=1)


def _finish_screenshots(shots_dir: Path, before: set[Path], keep: bool) -> None:
    created = sorted(_screenshots(shots_dir) - before)
    if created and not keep:
        removed = cleanup_screenshots(created)
        console.print(
            f"Screenshots deleted after task: {removed} (use --keep-screenshots to keep).",
            markup=False,
        )


def _screenshots(shots_dir: Path) -> set[Path]:
    return set(shots_dir.glob("*.png")) if shots_dir.exists() else set()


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
def undo(
    yes: bool = typer.Option(False, "--yes", help="Undo without asking first."),
) -> None:
    """Put back the workspace files the last task created, copied or moved."""

    settings = Settings.default()
    assert settings.workspace_root is not None
    journal = UndoJournal(settings.workspace_root, settings.data_dir / "undo")
    entry = journal.last()
    if entry is None:
        console.print("Nothing to undo.", markup=False)
        return
    console.print(f"Last task: {entry.goal}", markup=False)
    for line in entry.describe():
        console.print(f"  - {line}", markup=False)
    if not yes:
        typer.confirm("Undo these changes?", abort=True)
    for line in journal.undo(entry.id):
        console.print(line, markup=False)


@app.command()
def memory(
    forget: str = typer.Option("", "--forget", help="Forget memories containing this text."),
    clear: bool = typer.Option(False, "--clear", help="Forget everything (asks first)."),
) -> None:
    """Show what Navya remembers (kept only on this PC), or forget some or all of it."""

    store = MemoryStore(Settings.default().data_dir / "memory.json")
    if clear:
        typer.confirm("Forget everything Navya remembers?", abort=True)
        removed = store.forget("")["forgotten"]
        console.print(f"forgot {removed}", markup=False)
        return
    if forget:
        console.print(f"forgot {store.forget(forget)['forgotten']}", markup=False)
        return
    items = store.all()
    if not items:
        console.print("Navya remembers nothing yet. Say 'remember that ...' in a task.", markup=False)
    for item in items:
        console.print(f"- {item}", markup=False)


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


def best_model_kind() -> str:
    """nvidia when configured, otherwise the local model."""

    from navya.ui.session import default_mode

    return "nvidia" if default_mode() == "Cloud AI agent" else "ollama"


def make_model(kind: str, infos: list[ToolInfo]) -> Model:
    """Build the language model that drives the agent loop."""

    if kind == "auto":
        kind = best_model_kind()
    if kind == "ollama":
        return OllamaPlanner.from_env(infos)
    if kind == "nvidia" or (kind == "cloud" and os.environ.get("NAVYA_CLOUD_PROVIDER") == "nvidia"):
        nvidia = OpenAICompatibleModel.nvidia_from_env(infos, share_results=True)
        console.print(OpenAICompatibleModel.notice, markup=False, style="bold yellow")
        mode = os.environ.get("NAVYA_TWO_SPEED", "hedge")
        if mode == "0":
            return nvidia
        from navya.planners.tiered import TieredModel

        fast = OpenAICompatibleModel.nvidia_from_env(infos, share_results=True)
        fast.model = os.environ.get("NAVYA_NVIDIA_FAST_MODEL") or NVIDIA_FAST_MODEL
        # Measured: Lightning is slower than Ultra on the free tier (median 9.8 s vs 4.4 s),
        # so by default Ultra answers and Lightning only hedges calls slower than 12 s.
        return TieredModel(nvidia, fast, route=(mode == "1"))
    if kind == "cloud":
        model = CloudPlanner.from_env(infos, share_results=True)
        console.print(
            "CLOUD AGENT: your task, the tool list and tool results (file and page text) "
            "will be sent to a remote model. Screen text read on request is sent too; screenshot images are never sent.",
            markup=False,
            style="bold yellow",
        )
        return model
    raise typer.BadParameter("Model must be ollama, cloud or nvidia.")


def run_routine(goal: str, model: str = "auto", base_dir: Path | None = None) -> str:
    """Run a scheduled routine unattended and read-only; say what it found."""

    from navya.scheduler import read_only, routine_report

    controller = read_only(build_controller(base_dir))
    infos = [t for t in tool_infos(controller.registry) if t.name != "system.echo"]
    outcome = Agent(make_model(model, infos), controller, infos).run(goal)
    settings = controller.settings
    TaskHistory(settings.data_dir / "history.db", settings.history_retention_days).record(
        outcome.plan, outcome.as_result()
    )
    return routine_report(outcome)


@app.command()
def schedule(
    remind: str = typer.Option("", "--remind", help="Add a reminder with this text."),
    routine: str = typer.Option("", "--routine", help="Add a read-only routine (a task)."),
    when: str = typer.Option("", "--when", help="e.g. 'at 5 pm', 'in 10 minutes', "
                             "'every weekday at 9'."),
    cancel: str = typer.Option("", "--cancel", help="Cancel items containing this text."),
) -> None:
    """Show, add or cancel reminders and routines (kept only on this PC)."""

    from datetime import datetime

    from navya.schedule import ScheduleError, ScheduleStore, describe

    store = ScheduleStore(Settings.default().data_dir / "schedule.json")
    if cancel:
        console.print(f"cancelled {store.cancel(cancel)}", markup=False)
        return
    if remind or routine:
        if not when:
            raise typer.BadParameter("Say when with --when, e.g. --when 'at 5 pm'.")
        try:
            item = store.add("reminder" if remind else "routine", remind or routine, when,
                             datetime.now().astimezone())
        except ScheduleError as exc:
            raise typer.BadParameter(str(exc)) from exc
        console.print(f"scheduled {describe(item)}", markup=False)
        console.print("Reminders pop up while the Navya window or 'navya scheduler' is running.",
                      markup=False)
        return
    items = store.items()
    if not items:
        console.print("Nothing is scheduled. Say 'remind me at 5 to ...' in a task.", markup=False)
    for item in items:
        console.print(f"- {describe(item)}", markup=False)


@app.command()
def scheduler(
    model: str = typer.Option("auto", "--model", help="Brain for routines: auto, ollama, nvidia."),
    speak_out: bool = typer.Option(False, "--speak", help="Also say reminders aloud."),
    startup: bool = typer.Option(
        False, "--startup", help="Add a Startup-folder shortcut so Navya Scheduler starts at login."
    ),
    remove_startup: bool = typer.Option(
        False, "--remove-startup", help="Remove the Startup-folder shortcut."
    ),
) -> None:
    """Keep reminders and routines running without the window (Ctrl+C to stop)."""

    import queue
    import sys
    import threading
    import tkinter as tk

    from navya.schedule import ScheduleStore
    from navya.scheduler import (
        Scheduler,
        SchedulerLock,
        install_startup_shortcut,
        remove_startup_shortcut,
        scheduler_launch_command,
        startup_shortcut_path,
    )
    from navya.speech import speak
    from navya.ui.app import apply_theme
    from navya.ui.notice import Notice

    if startup and remove_startup:
        raise typer.BadParameter("Choose either --startup or --remove-startup.")
    if remove_startup:
        path = startup_shortcut_path()
        if remove_startup_shortcut(path):
            console.print(f"Removed Startup shortcut: {path}", markup=False)
        else:
            console.print(f"No Startup shortcut found at: {path}", markup=False)
        return
    if startup:
        try:
            target, args = scheduler_launch_command(model, speak_out)
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        if sys.platform != "win32":
            console.print("Startup shortcuts are supported on Windows only.", markup=False)
            raise typer.Exit(code=1)
        path = install_startup_shortcut(startup_shortcut_path(), target, args, Path.cwd())
        console.print(f"Startup shortcut created: {path}", markup=False)
        console.print(f"Target: {target} {args}", markup=False)
        console.print("Remove anytime with: navya scheduler --remove-startup", markup=False)
        return

    settings = Settings.default()
    lock = SchedulerLock(settings.data_dir / "scheduler.lock")
    if not lock.acquire():
        console.print("Another Navya (the window or a scheduler) is already handling reminders.",
                      markup=False)
        raise typer.Exit(code=1)
    root = tk.Tk()
    root.withdraw()
    apply_theme(root)
    events: queue.Queue[tuple[str, str, dict[str, Any]]] = queue.Queue()
    work = Scheduler(ScheduleStore(settings.data_dir / "schedule.json"),
                     lambda title, message, item: events.put((title, message, item)),
                     lambda goal: run_routine(goal, model))

    def show() -> None:
        while not events.empty():
            title, message, item = events.get_nowait()
            console.print(f"{title}: {message}", markup=False)
            snooze = (lambda i=item: work.snooze(i)) if title == "Reminder" else None
            Notice(root, title, message, on_snooze=snooze)
            if speak_out:
                speak(f"{title}. {message}")
        root.after(200, show)

    def tick() -> None:
        threading.Thread(target=work.tick, daemon=True).start()
        root.after(20_000, tick)

    console.print("Navya scheduler running; reminders pop up here. Ctrl+C to stop.", markup=False)
    root.after(200, show)
    root.after(500, tick)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        lock.release()


@app.command()
def teach(
    name: Annotated[str, typer.Argument(help="Name for the new skill, e.g. log-hours.")],
) -> None:
    """Show Navya a task once; it drafts a skill you review and enable."""

    import re
    import time as clock

    from navya.privacy import is_private
    from navya.skill_learn import start_menu_app
    from navya.teach import (
        TeachError,
        build_steps,
        default_open_first,
        launches_for,
        save_taught_skill,
    )
    from navya.teach_recorder import record_with_bar
    from navya.tools.desktop import PywinautoBackend, WindowInfo

    root = skills_root()
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,39}$", name):
        raise typer.BadParameter("Use lowercase letters, digits and dashes, e.g. log-hours.")
    if (root / name).exists():
        raise typer.BadParameter(f"A skill named {name!r} already exists.")
    backend = PywinautoBackend()
    open_before = {w.process.casefold() for w in backend.windows()}
    console.print(
        "Navya will watch you do the task once. It keeps only: clicks on named buttons and "
        "fields, the final text of fields you type in (never password fields), and shortcut "
        "keys like Enter, Tab or Ctrl+S. Chat and mail apps, browsers, terminals and private "
        "windows are ignored. Press Esc twice when you are done.", markup=False)
    for left in (3, 2, 1):
        console.print(f"Starting in {left}...", markup=False)
        clock.sleep(1)
    recorder = record_with_bar(backend)
    steps, skipped = build_steps(
        recorder.events, private=lambda t: is_private(WindowInfo(0, t.window_title, t.process)))
    for note in skipped:
        if "Navya itself" not in note:
            console.print(f"  (left out) {note}", markup=False)
    if not steps:
        console.print("Nothing Navya may repeat was recorded; no skill was made.", markup=False)
        raise typer.Exit(code=1)
    console.print("Navya saw:", markup=False)
    for number, step in enumerate(steps, start=1):
        console.print(f"  {number}. {step.describe()}", markup=False)
    typed = [n for n, s in enumerate(steps, start=1) if s.kind == "type"]
    literal: set[int] = set()
    if typed:
        answer = typer.prompt(
            f"Typed text in steps {', '.join(map(str, typed))} becomes a value you give each "
            "time. Step numbers to keep exactly as typed instead (or Enter for none)",
            default="", show_default=False)
        literal = {int(n) - 1 for n in re.findall(r"\d+", answer) if int(n) in typed}
    description = typer.prompt("Describe the skill in a few words", default=name.replace("-", " "))
    open_first = typer.confirm(f"Start by opening the app ({steps[0].process})?",
                               default=default_open_first(steps, open_before))
    apps = launches_for(steps, start_menu_app)
    try:
        folder = save_taught_skill(root, name, description, steps, apps, literal, open_first)
    except TeachError as exc:
        console.print(f"Not saved: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    console.print(f"Draft skill written to {folder / 'skill.toml'} (not enabled).", markup=False)
    console.print(f"Review it, then turn it on with: navya skills enable {name}", markup=False)


@app.command()
def xray(
    save: Annotated[
        Path | None,
        typer.Option("--save", help="Save a Privacy X-Ray proof PNG instead of opening the window."),
    ] = None,
    no_ocr: Annotated[
        bool, typer.Option("--no-ocr", help="Hide local OCR bounding boxes on the capture.")
    ] = False,
) -> None:
    """Open live Privacy X-Ray ('What Navya sees') or save a redacted proof PNG."""

    from navya import xray as xray_mod

    if save is not None:
        snapshot = xray_mod.capture_xray_snapshot(show_ocr=not no_ocr)
        target = save.expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        xray_mod.render_proof_card(snapshot).save(target)
        console.print(f"Saved Privacy X-Ray proof to {target} ({snapshot.summary()})", markup=False)
        return

    import tkinter as tk

    from navya.ui.app import apply_theme

    root = tk.Tk()
    root.withdraw()
    apply_theme(root)
    settings = Settings.default()
    viewer = xray_mod.NavyaXRayWindow(root, settings.data_dir)

    def close_all() -> None:
        viewer.close()
        root.destroy()

    viewer.window.protocol("WM_DELETE_WINDOW", close_all)
    root.mainloop()


@app.command()
def agent(
    goal: Annotated[str, typer.Argument(help="The task for the AI agent.")],
    model: Annotated[str, typer.Option("--model", help="ollama (local), cloud or nvidia.")] = "ollama",
    live: Annotated[bool, LIVE_OPTION] = False,
    keep_screenshots: Annotated[bool, KEEP_OPTION] = False,
    spotlight: Annotated[bool | None, typer.Option(
        "--spotlight/--no-spotlight", help="Show each step on screen (default: on with --live).")] = None,
) -> None:
    """Let a language model work step by step; policy and approvals still apply."""

    if not goal.strip():
        raise typer.BadParameter("A task goal cannot be empty.")
    infos = [t for t in tool_infos(build_controller().registry) if t.name != "system.echo"]
    try:
        engine = make_model(model, infos)
    except PlanningError as exc:
        console.print(f"Agent unavailable: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    if live:
        confirm_live()
    controller = build_controller(live=live, approver=cli_approver if live else None)
    settings = controller.settings
    shots_dir = settings.data_dir / "screenshots"
    before = _screenshots(shots_dir)
    light = _start_spotlight(controller, live if spotlight is None else spotlight)
    started = time.monotonic()
    try:
        with stop_controls(settings, watch_user=live) as token:
            outcome = Agent(engine, controller, infos).run(goal.strip(), token)
    finally:
        if light is not None:
            light.stop()
    _finish_screenshots(shots_dir, before, keep_screenshots)
    _print_receipt(outcome.plan, outcome.as_result(), settings, engine, time.monotonic() - started,
                   outcome.answer)
    TaskHistory(settings.data_dir / "history.db", settings.history_retention_days).record(
        outcome.plan, outcome.as_result()
    )
    console.print(f"Navya agent: {mode_banner(live)} - {outcome.state.value}", markup=False)
    for item in outcome.results:
        status_word = "skipped" if item.skipped else "ok" if item.success else "failed"
        console.print(f"  {item.tool_name}: {status_word} - {item.message}", markup=False)
    changed = [
        r for r in outcome.results
        if r.success and not r.skipped and controller.registry.get(r.tool_name).side_effecting
    ]
    if not live:
        console.print("Dry run: nothing on this computer was changed.", markup=False)
    elif not changed:
        console.print("No files or apps were changed.", markup=False)
    skipped = sorted({r.tool_name for r in outcome.results if r.skipped})
    if skipped:
        # The model may describe skipped work as done, so its wording is not shown.
        console.print(
            f"Not done (dry run): {', '.join(skipped)}. Add --live to perform it.", markup=False
        )
    elif outcome.answer:
        console.print(f"Model's answer (unverified): {scrub(outcome.answer)}", markup=False)
    if outcome.error:
        label = "Warning" if outcome.state.value == "completed" else "Stopped"
        console.print(f"{label}: {scrub(outcome.error)}", markup=False)
    if outcome.state.value != "completed":
        raise typer.Exit(code=1)


def ollama_models() -> list[str] | None:
    """Names of locally available Ollama models, or None if no server answers."""

    import httpx

    try:
        reply = httpx.get("http://localhost:11434/api/tags", timeout=2.0, trust_env=False)
        reply.raise_for_status()
        return [str(m["name"]) for m in reply.json().get("models", [])]
    except (httpx.HTTPError, ValueError, KeyError):
        return None


@app.command()
def doctor() -> None:
    """Show which sources of intelligence are available right now."""

    console.print("rules planner: ready (fixed phrase matching, no AI)", markup=False)
    models = ollama_models()
    chosen = os.environ.get("NAVYA_OLLAMA_MODEL")
    if models is None:
        console.print("local LLM (Ollama): not reachable on localhost:11434", markup=False)
    else:
        console.print(f"local LLM (Ollama): running; models: {', '.join(models) or 'none'}", markup=False)
        console.print(f"NAVYA_OLLAMA_MODEL: {chosen or 'not set'}", markup=False)
    enabled = os.environ.get("NAVYA_CLOUD_ENABLED") == "1"
    key = "set" if os.environ.get("NAVYA_CLOUD_API_KEY") else "not set"
    provider = os.environ.get("NAVYA_CLOUD_PROVIDER") or "anthropic"
    nvidia_key = "key set" if os.environ.get("NAVYA_NVIDIA_API_KEY") else "no key"
    console.print(
        f"cloud LLM (NVIDIA): {nvidia_key}; model "
        f"{os.environ.get('NAVYA_NVIDIA_MODEL') or NVIDIA_DEFAULT_MODEL}",
        markup=False,
    )
    console.print(f"'Cloud AI' uses: {provider}", markup=False)
    console.print(
        f"cloud LLM (Anthropic): {'enabled' if enabled else 'disabled'}; API key {key}; "
        f"model {os.environ.get('NAVYA_CLOUD_MODEL') or 'not set'}",
        markup=False,
    )


@app.command()
def pause() -> None:
    """Hold the task running from this folder before its next step."""

    path = pause_file(Settings.default())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("pause", encoding="utf-8")
    console.print("Pause requested. Run `navya resume` to continue.", markup=False)


@app.command()
def resume() -> None:
    """Continue a paused task."""

    pause_file(Settings.default()).unlink(missing_ok=True)
    console.print("Resume requested.", markup=False)


@app.command()
def listen() -> None:
    """Push-to-talk: transcribe one sentence. Nothing is run."""

    console.print("Listening... speak now.", markup=False)
    try:
        heard = listen_once()
    except VoiceError as exc:
        console.print(str(exc), markup=False)
        raise typer.Exit(code=1) from exc
    console.print(f"Heard: {heard}", markup=False)


@app.command()
def ui() -> None:
    """Open the Navya desktop window."""

    from navya.ui.app import main

    main()


@app.command("eval")
def eval_command(
    model: Annotated[str, typer.Option("--model", help="ollama (local) or cloud.")] = "ollama",
    repeat: Annotated[int, typer.Option("--repeat", min=1, max=10)] = 1,
    task: Annotated[list[str] | None, typer.Option("--task", help="Run only these tasks.")] = None,
    label: Annotated[str, typer.Option("--label", help="Name for the saved report.")] = "",
    skill: Annotated[
        list[str] | None, typer.Option("--skill", help="Only tasks of this kind, e.g. app, web.")
    ] = None,
) -> None:
    """Score the AI agent on fixed tasks against simulated apps (changes nothing real)."""

    import tempfile
    from datetime import UTC, datetime

    from navya.evals.runner import run_suite, save
    from navya.evals.tasks import TASKS

    chosen = [
        t for t in TASKS
        if (not task or t.name in task) and (not skill or t.skill in skill)
    ]
    if not chosen:
        raise typer.BadParameter(f"Unknown task. Choose from: {', '.join(t.name for t in TASKS)}")
    infos: list[ToolInfo] = []
    try:
        engine = make_model(model, infos)
    except PlanningError as exc:
        console.print(f"Agent unavailable: {exc}", markup=False)
        raise typer.Exit(code=1) from exc

    def show(report: Any) -> None:
        mark = "PASS" if report.passed else "FAIL"
        console.print(
            f"{mark}  {report.name:<22} {report.seconds:>6.1f}s  {report.model_calls} calls"
            + (f"  - {report.reason}" if report.reason else ""),
            markup=False,
            soft_wrap=True,
        )

    with tempfile.TemporaryDirectory(prefix="navya-eval-") as work:
        reports = run_suite(engine, chosen, Path(work), repeat=repeat, on_report=show)
    passed = sum(r.passed for r in reports)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = Settings.default().data_dir / "evals" / f"{stamp}{'-' + label if label else ''}.json"
    save(reports, path, label)
    from navya.evals.runner import summarise

    summary = summarise(reports)
    console.print(f"Passed {passed}/{len(reports)}. Report: {path}", markup=False, soft_wrap=True)
    console.print(
        f"Time {summary['seconds']}s, of which model {summary['model_seconds']}s over "
        f"{summary['model_calls']} calls (median {summary['median_call']}s, slowest "
        f"{summary['slowest_call']}s).",
        markup=False,
    )


@app.command()
def chat(
    model: Annotated[str, typer.Option("--model", help="auto, nvidia, cloud or ollama.")] = "auto",
    live: Annotated[bool, LIVE_OPTION] = False,
    voice: Annotated[bool, typer.Option("--speak", help="Read answers aloud.")] = False,
) -> None:
    """Talk to Navya; it remembers the conversation for follow-ups. Type exit to stop."""

    from navya.speech import speak

    infos = [t for t in tool_infos(build_controller().registry) if t.name != "system.echo"]
    try:
        engine = make_model(model, infos)
    except PlanningError as exc:
        console.print(f"Agent unavailable: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    if live:
        confirm_live()
    controller = build_controller(live=live, approver=cli_approver if live else None)
    console.print(f"Navya chat ({mode_banner(live)}). Type exit to stop.", markup=False)
    history: list[dict[str, str]] = []
    for _ in range(1_000):
        try:
            text = typer.prompt("You", default="", show_default=False).strip()
        except (typer.Abort, EOFError):
            break
        if text.lower() in {"exit", "quit", "bye"}:
            break
        if not text:
            continue
        with stop_controls(controller.settings, watch_user=live) as token:
            outcome = Agent(engine, controller, infos).run(text, token, history=history)
        for item in outcome.results:
            mark = "-" if item.skipped else "ok" if item.success else "x"
            console.print(f"  [{mark}] {describe(item)}", markup=False, soft_wrap=True)
        reply = scrub(outcome.answer) if outcome.answer else ""
        if any(r.skipped for r in outcome.results):
            reply = "That needs real actions; run chat with --live to do it."
        if reply:
            console.print(f"Navya: {reply}", markup=False, soft_wrap=True)
        if outcome.error:
            console.print(f"  ({scrub(outcome.error)})", markup=False, soft_wrap=True)
        if voice and reply:
            speak(reply)
        history = [*history, {"request": text, "answer": reply or (outcome.error or "")}][-5:]


skills_app = typer.Typer(help="Plug-in skills for particular apps and behaviours.", no_args_is_help=True)
app.add_typer(skills_app, name="skills")


def _skill_catalogue() -> tuple[list[Any], list[str], SkillTrust]:
    controller = build_controller()
    packs, problems = discover(skills_root(), set(controller.registry.names()))
    return packs, problems, SkillTrust(controller.settings.data_dir / "skills.json")


def _grants(pack: Any) -> list[str]:
    lines = [f"Triggers: {', '.join(pack.triggers)}", f"Uses tools: {', '.join(pack.tools) or 'none'}"]
    for skill_app in pack.apps:
        access = "clicking and typing allowed" if skill_app.allow_input else "view only"
        owners = ", ".join(sorted(skill_app.processes))
        lines.append(f"Adds app {skill_app.name}: starts {skill_app.launch}; windows owned by {owners}; {access}")
    for recipe in pack.recipes:
        steps = "; ".join(f"{s.tool} {s.arguments}" for s in recipe.steps)
        lines.append(f"Recipe {recipe.name}({', '.join(recipe.parameters)}): {steps}")
    return lines


@skills_app.command("list")
def skills_list() -> None:
    """Show installed skills and whether each is enabled."""

    packs, problems, trust = _skill_catalogue()
    if not packs and not problems:
        console.print(f"No skills in {skills_root()}.", markup=False)
    for pack in packs:
        console.print(f"{pack.name:<20} {trust.status(pack):<9} {pack.description}", markup=False)
    for problem in problems:
        console.print(f"invalid: {problem}", markup=False, soft_wrap=True)


@skills_app.command("show")
def skills_show(name: Annotated[str, typer.Argument(help="Skill name.")]) -> None:
    """Show everything a skill can do."""

    packs, _, trust = _skill_catalogue()
    pack = next((p for p in packs if p.name == name), None)
    if pack is None:
        raise typer.BadParameter(f"No valid skill named {name!r}.")
    console.print(f"{pack.name} ({trust.status(pack)}): {pack.description}", markup=False)
    for line in _grants(pack):
        console.print(f"  {line}", markup=False, soft_wrap=True)


@skills_app.command("enable")
def skills_enable(name: Annotated[str, typer.Argument(help="Skill name.")]) -> None:
    """Review what a skill grants and enable it (pinned to its current files)."""

    packs, _, trust = _skill_catalogue()
    pack = next((p for p in packs if p.name == name), None)
    if pack is None:
        raise typer.BadParameter(f"No valid skill named {name!r}.")
    console.print(f"Enabling {pack.name}: {pack.description}", markup=False)
    for line in _grants(pack):
        console.print(f"  {line}", markup=False, soft_wrap=True)
    console.print("Every step still needs the usual approvals.", markup=False)
    if not typer.confirm("Enable this skill?", default=False):
        console.print("Not enabled.", markup=False)
        raise typer.Exit(code=1)
    trust.enable(pack)
    console.print(f"Enabled {pack.name}. Editing its files disables it until enabled again.", markup=False)


@skills_app.command("disable")
def skills_disable(name: Annotated[str, typer.Argument(help="Skill name.")]) -> None:
    """Disable a skill."""

    _, _, trust = _skill_catalogue()
    trust.disable(name)
    console.print(f"Disabled {name}.", markup=False)


def spoken_reply(outcome: Any) -> str:
    """What Navya says back after a spoken request."""

    if any(r.skipped for r in outcome.results):
        return "That needs real actions. Start talk with live actions to do it."
    if outcome.answer:
        return str(scrub(outcome.answer))
    if outcome.error:
        return f"I could not finish: {scrub(outcome.error)}"
    return "Done."


@app.command()
def talk(
    model: Annotated[str, typer.Option("--model", help="auto, nvidia, cloud or ollama.")] = "auto",
    live: Annotated[bool, LIVE_OPTION] = False,
) -> None:
    """Talk to Navya: it acts, answers aloud and listens again. Say "stop listening" to end."""

    from navya import conversation, speech, voice

    infos = [t for t in tool_infos(build_controller().registry) if t.name != "system.echo"]
    try:
        engine = make_model(model, infos)
    except PlanningError as exc:
        console.print(f"Agent unavailable: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    if live:
        confirm_live()
    approver = conversation.voice_approver(voice.listen_once, speech.speak) if live else None
    controller = build_controller(live=live, approver=approver)
    history: list[dict[str, str]] = []

    def respond(heard: str) -> str:
        with stop_controls(controller.settings, watch_user=live) as token:
            outcome = Agent(engine, controller, infos).run(heard, token, history=history)
        for item in outcome.results:
            console.print(f"  - {describe(item)}", markup=False, soft_wrap=True)
        reply = spoken_reply(outcome)
        history[:] = [*history, {"request": heard, "answer": reply}][-5:]
        return reply

    console.print(f"Listening ({mode_banner(live)}). Say 'stop listening' to end.", markup=False)
    conversation.Conversation(
        voice.listen_once, speech.speak, respond,
        notify=lambda message: console.print(message, markup=False, soft_wrap=True),
    ).run()
    console.print("Conversation ended.", markup=False)


@skills_app.command("learn")
def skills_learn(
    title: Annotated[str, typer.Argument(help="Title (or part) of the open app window to learn.")],
) -> None:
    """Draft a skill from an open app's window; review it, then enable it."""

    from navya.skill_learn import LearnError, learn_app

    controller = build_controller()
    try:
        folder = learn_app(title, DesktopService(PywinautoBackend()), skills_root(),
                           known_tools=set(controller.registry.names()))
    except (LearnError, DesktopAccessError) as exc:
        console.print(f"Not learned: {exc}", markup=False)
        raise typer.Exit(code=1) from exc
    console.print(f"Draft written to {folder / 'skill.toml'}.", markup=False, soft_wrap=True)
    console.print(f"Review it, then run: navya skills enable {folder.name}", markup=False)


@app.command()
def smoke(
    app_name: Annotated[list[str] | None, typer.Option("--app", help="Only these apps.")] = None,
) -> None:
    """Open each built-in and skill app, check its controls, and close what was opened."""

    from navya.smoke import BUILT_IN, SmokeTarget, run_smoke

    controller = build_controller()
    desk = DesktopService(PywinautoBackend())
    targets = [SmokeTarget(name, expect) for name, expect in BUILT_IN.items()]
    packs, problems = discover(skills_root(), set(controller.registry.names()))
    for pack in packs:
        for skill_app in pack.apps:
            try:
                desk.add_app(skill_app)
            except DesktopAccessError:
                continue
            targets.append(SmokeTarget(skill_app.name, pack.expect))
    if app_name:
        targets = [t for t in targets if t.app in app_name]
    console.print("Opening apps on your screen; please do not use the mouse for a moment.",
                  markup=False)
    results = run_smoke(desk, targets)
    for result in results:
        mark = "PASS" if result.passed else "FAIL"
        detail = result.error or (f"missing {', '.join(result.missing)}" if result.missing else "")
        console.print(f"{mark}  {result.app:<20} {result.seconds:>5.1f}s  {detail}", markup=False)
    for problem in problems:
        console.print(f"invalid skill: {problem}", markup=False, soft_wrap=True)
    passed = sum(r.passed for r in results)
    console.print(f"{passed}/{len(results)} apps passed.", markup=False)
    if passed != len(results):
        raise typer.Exit(code=1)
