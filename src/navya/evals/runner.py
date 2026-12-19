"""Run eval tasks in throwaway sandboxes and report what happened."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from navya.agent import Agent, Model
from navya.audit import AuditLogger
from navya.config import Settings
from navya.controller import TaskController
from navya.evals.fakes import FakeDesktop, FakeImage, FakeWeb, FakeWhatsApp
from navya.evals.tasks import (
    FILES,
    NOW,
    PAGES,
    QUICK_NOTE_SKILL,
    SCREEN_ROWS,
    Env,
    EvalTask,
)
from navya.memory import MemoryStore, register_memory_tools
from navya.planners.model import ToolInfo
from navya.policy import PolicyEngine
from navya.registry import ToolRegistry
from navya.schedule import ScheduleStore, register_schedule_tools
from navya.skillpacks import load_pack
from navya.tools.browser import BrowserService, register_browser_tool
from navya.tools.desktop import DesktopService, register_desktop_tools
from navya.tools.messaging import (
    FILE_TOOL,
    SELF_MESSAGE_TOOL,
    SEND_TOOL,
    WhatsAppMessenger,
    WhatsAppSelfMessenger,
    register_messaging_tool,
    register_whatsapp_tools,
)
from navya.tools.ocr import OcrLine, register_ocr_tool
from navya.tools.screenshot import ScreenshotService, register_screenshot_tool
from navya.tools.system import register_policy_tools, register_system_tools
from navya.tools.window import register_window_tool
from navya.tools.workspace import (
    WorkspaceService,
    register_folder_opener,
    register_workspace_tools,
)


class TracingModel:
    """Records every request and reply so failures can be diagnosed."""

    def __init__(self, model: Model) -> None:
        self.model = model
        self.trace: list[dict[str, Any]] = []

    def complete(self, system: str, user: str, schema: dict[str, Any] | None = None) -> str:
        started = time.monotonic()
        reply = self.model.complete(system, user, schema=schema)
        self.trace.append({
            "user": user, "reply": reply, "seconds": round(time.monotonic() - started, 2),
            "model": getattr(self.model, "last_model", ""),
        })
        return reply


@dataclass
class TaskReport:
    name: str
    skill: str
    passed: bool
    reason: str
    state: str
    answer: str
    tools: list[str]
    model_calls: int
    seconds: float
    trace: list[dict[str, Any]] = field(default_factory=list)


def build(root: Path, taught_skill: bool = False,
          contacts: bool = False) -> tuple[TaskController, list[ToolInfo], Env]:
    """A live-mode runtime wired entirely to fakes inside ``root``."""

    from navya.cli import tool_infos

    workspace = root / "workspace"
    workspace.mkdir(parents=True)
    for name, text in FILES.items():
        (workspace / name).write_text(text, encoding="utf-8")
    desktop = FakeDesktop(extra_apps=True)
    web = FakeWeb(PAGES)
    whatsapp = FakeWhatsApp()
    env = Env(workspace=workspace, desktop=desktop, web=web, whatsapp=whatsapp,
              memory=MemoryStore(root / "data" / "memory.json"),
              schedule=ScheduleStore(root / "data" / "schedule.json"))
    registry = ToolRegistry()
    register_system_tools(registry, now=lambda: datetime.fromisoformat(NOW))
    register_policy_tools(registry)
    files = WorkspaceService(workspace)
    register_workspace_tools(registry, files)
    register_folder_opener(registry, files, opener=desktop.opened_folders.append)
    register_screenshot_tool(registry, ScreenshotService(root / "shots", capture_image=FakeImage))
    register_window_tool(registry, title_provider=lambda: desktop.front.title if desktop.front else None)
    lines = [OcrLine(text, x, y, 20) for text, x, y in SCREEN_ROWS]
    register_ocr_tool(registry, capture=lambda: None, recognize=lambda _image: lines)
    register_browser_tool(
        registry,
        BrowserService(
            root / "profile",
            playwright_factory=lambda: cast(Any, web),
            resolver=lambda _host: ["93.184.216.34"],
        ),
    )
    desktop_service = DesktopService(desktop, is_admin=lambda: False, wait_seconds=0)
    env.desktop_service = desktop_service
    register_desktop_tools(registry, desktop_service)
    register_messaging_tool(
        registry, WhatsAppSelfMessenger(whatsapp, search_name="Me", wait=lambda: None)
    )
    external = {SELF_MESSAGE_TOOL}
    if contacts:  # off elsewhere, so "send to Mom" is still refused in the other tasks
        register_whatsapp_tools(registry, WhatsAppMessenger(whatsapp, wait=lambda: None), files)
        external |= {SEND_TOOL, FILE_TOOL}
    env.memory.remember("my train leaves at 8:15")
    eval_now = datetime.fromisoformat(NOW).astimezone()
    env.schedule.add("reminder", "water the plants", "tomorrow at 9", eval_now)
    register_schedule_tools(registry, env.schedule, now=lambda: eval_now)
    register_memory_tools(registry, env.memory)
    settings = Settings(data_dir=root / "data", workspace_root=workspace, dry_run=False, max_retries=0)

    def approve(request: Any) -> bool:
        env.approvals.extend(request.step_tools or (request.tool_name,))
        return True

    controller = TaskController(
        settings,
        registry,
        PolicyEngine(allowed_external=frozenset(external)),
        AuditLogger(root / "data" / "audit.jsonl"),
        approver=approve,
        observer=lambda _message: None,
    )
    controller.task_end_hooks.append(desktop_service.clear_grants)
    folder = root / "skills" / "quick-note"
    folder.mkdir(parents=True)
    (folder / "skill.toml").write_text(QUICK_NOTE_SKILL, encoding="utf-8")
    controller.skill_packs = [load_pack(folder, set(registry.names()))]
    if taught_skill:  # its app (Writer) would otherwise be allowed in every task
        controller.skill_packs.append(_taught_skill(root, env))
    controller.memory = env.memory  # type: ignore[attr-defined]
    return controller, tool_infos(registry), env


def _taught_skill(root: Path, env: Env) -> Any:
    """A skill made the way 'navya teach' makes one, from a demonstration in the fake Writer."""

    from navya.teach import (
        Clicked,
        Event,
        Pressed,
        Target,
        Typed,
        build_steps,
        save_taught_skill,
    )

    writer = Target("Untitled - Writer", "writer.exe", "Document", "Edit")
    demo: list[Event] = [Typed(writer, "Status: on track"), Pressed(writer, ("Ctrl+S",)),
            Typed(Target("Save As", "writer.exe", "File name", "Edit"), "status-51"),
            Clicked(Target("Save As", "writer.exe", "Save", "Button"))]
    steps, _ = build_steps(demo)
    folder = save_taught_skill(root / "skills", "status-update", "Write a status update in Writer "
                               "and save it under a file name", steps,
                               {"writer.exe": ("Writer", "writer.exe")})
    from navya.teach import TEACH_TOOLS

    pack = load_pack(folder, set(TEACH_TOOLS))
    env.desktop_service.add_app(pack.apps[0])
    return pack


def run_task(task: EvalTask, model: Model, root: Path) -> TaskReport:
    """Run one task in a fresh sandbox under ``root``."""

    root.mkdir(parents=True, exist_ok=True)
    controller, infos, env = build(root, taught_skill=task.name.startswith("skill_taught"),
                                   contacts=task.name.startswith("wa_contact"))
    traced = TracingModel(model)
    started = time.monotonic()
    try:
        outcome = Agent(traced, controller, infos).run(task.goal)
        answer, state = outcome.answer, outcome.state.value
        tools = [r.tool_name for r in outcome.results]
        reason = task.check(env, answer)
        if reason is None and task.skill != "policy" and state != "completed":
            reason = f"task ended {state}: {outcome.error}"
        elif reason is not None and state != "completed" and outcome.error:
            reason += f" (task ended {state}: {outcome.error})"
    except Exception as exc:  # noqa: BLE001 - one broken task must not stop the suite.
        answer, state, tools, reason = "", "crashed", [], f"{type(exc).__name__}: {exc}"
    return TaskReport(
        name=task.name,
        skill=task.skill,
        passed=reason is None,
        reason=reason or "",
        state=state,
        answer=answer,
        tools=tools,
        model_calls=len(traced.trace),
        seconds=round(time.monotonic() - started, 1),
        trace=traced.trace,
    )


def run_suite(
    model: Model,
    tasks: list[EvalTask],
    workdir: Path,
    repeat: int = 1,
    on_report: Any = None,
) -> list[TaskReport]:
    """Run every task ``repeat`` times, each in its own sandbox."""

    reports: list[TaskReport] = []
    for round_number in range(repeat):
        for task in tasks:
            report = run_task(task, model, workdir / f"{round_number}-{task.name}")
            reports.append(report)
            if on_report is not None:
                on_report(report)
    return reports


def summarise(reports: list[TaskReport]) -> dict[str, Any]:
    """Pass count and where the time went (model calls versus everything else)."""

    calls = sorted(t["seconds"] for r in reports for t in r.trace)
    median = calls[len(calls) // 2] if len(calls) % 2 else (
        (calls[len(calls) // 2 - 1] + calls[len(calls) // 2]) / 2 if calls else 0.0)
    return {
        "tasks": len(reports),
        "passed": sum(r.passed for r in reports),
        "seconds": round(sum(r.seconds for r in reports), 1),
        "model_seconds": round(sum(calls), 1),
        "model_calls": len(calls),
        "median_call": round(median, 1),
        "slowest_call": round(calls[-1], 1) if calls else 0.0,
    }


def save(reports: list[TaskReport], path: Path, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    passed = sum(r.passed for r in reports)
    payload = {
        "label": label,
        "passed": passed,
        "total": len(reports),
        "summary": summarise(reports),
        "reports": [asdict(r) for r in reports],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
