from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from navya import cli
from navya.controller import TaskController
from navya.evals.fakes import FakeDesktop
from navya.policy import PolicyEngine
from navya.privacy import PrivateWindow, private_rects, redact
from navya.schemas import RiskLevel, TaskPlan, TaskState, ToolCall
from navya.tools.desktop import (
    DesktopAccessError,
    DesktopService,
    WindowInfo,
    register_desktop_tools,
)


class FakeBoxVision:
    def __init__(self, reply: str | dict[str, Any]) -> None:
        self.reply = json.dumps(reply) if isinstance(reply, dict) else reply
        self.calls: list[tuple[bytes, str]] = []

    def describe_image(self, png: bytes, prompt: str) -> str:
        self.calls.append((png, prompt))
        return self.reply


def _make_service(extra_apps: bool = True) -> tuple[DesktopService, FakeDesktop, list[tuple[int, int]]]:
    backend = FakeDesktop(extra_apps=extra_apps)
    clicked: list[tuple[int, int]] = []
    orig_click = backend.click_point

    def record_click(x: int, y: int) -> None:
        clicked.append((x, y))
        orig_click(x, y)

    backend.click_point = record_click  # type: ignore[method-assign]
    backend.capture_window = lambda _h: (  # type: ignore[attr-defined]
        Image.new("RGB", (400, 300), "white"),
        (100, 50, 500, 350),
    )
    service = DesktopService(backend, is_admin=lambda: False, wait_seconds=0)
    return service, backend, clicked


def test_find_icon_highlights_screen_rect_and_click_icon_clicks_center() -> None:
    from navya.tools.vision import CLICK_ICON_TOOL, FIND_ICON_TOOL, register_icon_tools

    service, backend, clicked = _make_service()
    service.grant_app("Untitled - Writer")
    vision = FakeBoxVision({"found": True, "box": [200, 100, 400, 300]})
    rect = service.find_icon("Untitled - Writer", "Save icon", vision)
    # 100 + 0.2*400 = 180, 50 + 0.1*300 = 80, 100 + 0.4*400 = 260, 50 + 0.3*300 = 140
    assert rect == (180, 80, 260, 140)
    assert backend.highlighted == [(180, 80, 260, 140)]
    assert len(vision.calls) == 1

    res = service.click_icon("Untitled - Writer", "Save icon")
    assert res == {"clicked_icon": "Save icon", "box": [180, 80, 260, 140]}
    assert clicked == [(220, 110)]
    assert FIND_ICON_TOOL == "desktop.find_icon"
    assert CLICK_ICON_TOOL == "desktop.click_icon"
    assert callable(register_icon_tools)


def test_click_icon_requires_find_icon_first_and_consumes_location() -> None:
    service, _backend, _clicked = _make_service()
    service.grant_app("Untitled - Writer")
    with pytest.raises(DesktopAccessError, match="find_icon"):
        service.click_icon("Untitled - Writer", "Save icon")

    vision = FakeBoxVision({"found": True, "box": [100, 100, 200, 200]})
    service.find_icon("Untitled - Writer", "Save icon", vision)
    service.click_icon("Untitled - Writer", "Save icon")
    with pytest.raises(DesktopAccessError, match="find_icon"):
        service.click_icon("Untitled - Writer", "Save icon")


def test_find_icon_refuses_ungranted_or_private_before_sending_screenshot() -> None:
    service, _backend, _clicked = _make_service()
    vision = FakeBoxVision({"found": True, "box": [100, 100, 200, 200]})
    for title in ("Untitled - Writer", "Vault - 1Password", "Command Prompt"):
        with pytest.raises(DesktopAccessError):
            service.find_icon(title, "Any icon", vision)
    assert vision.calls == []


@pytest.mark.parametrize(
    "reply",
    [
        {"found": False, "box": []},
        {"found": True, "box": [900, 900, 100, 100]},
        "not json at all",
    ],
)
def test_find_icon_rejects_missing_or_invalid_boxes(reply: Any) -> None:
    service, backend, _clicked = _make_service()
    service.grant_app("Untitled - Writer")
    vision = FakeBoxVision(reply)
    with pytest.raises(DesktopAccessError):
        service.find_icon("Untitled - Writer", "Gear", vision)
    assert backend.highlighted == []


def test_icon_tools_are_gated_by_opt_in_and_require_approvals(tmp_path: Path, monkeypatch) -> None:
    from navya.tools.vision import CLICK_ICON_TOOL, FIND_ICON_TOOL, register_icon_tools

    monkeypatch.chdir(tmp_path)
    for name, value in {
        "NAVYA_CLOUD_ENABLED": "1",
        "NAVYA_CLOUD_PROVIDER": "nvidia",
        "NAVYA_NVIDIA_API_KEY": "nvapi-x",
    }.items():
        monkeypatch.setenv(name, value)
    assert FIND_ICON_TOOL not in cli.build_controller().registry.names()
    assert CLICK_ICON_TOOL not in cli.build_controller().registry.names()

    monkeypatch.setenv("NAVYA_CLOUD_SHARE_SCREENSHOTS", "1")
    controller = cli.build_controller()
    assert FIND_ICON_TOOL in controller.registry.names()
    assert CLICK_ICON_TOOL in controller.registry.names()
    assert controller.registry.get(FIND_ICON_TOOL).risk is RiskLevel.EXTERNAL_SIDE_EFFECT
    assert controller.registry.get(CLICK_ICON_TOOL).risk is RiskLevel.INTERACTIVE

    # Verify controller enforces separate external approval before sending screenshot.
    service, _backend, clicked = _make_service()
    service.grant_app("Untitled - Writer")
    vision = FakeBoxVision({"found": True, "box": [250, 250, 350, 350]})
    from navya.audit import AuditLogger
    from navya.config import Settings
    from navya.registry import ToolRegistry

    registry = ToolRegistry()
    register_desktop_tools(registry, service)
    register_icon_tools(registry, service, vision)
    asked: list[str] = []
    settings = Settings(data_dir=tmp_path / "d", dry_run=False)
    ctrl = TaskController(
        settings,
        registry,
        PolicyEngine(allowed_external=frozenset({FIND_ICON_TOOL})),
        AuditLogger(settings.data_dir / "audit.jsonl"),
        approver=lambda r: asked.append(r.tool_name) or True,
    )
    plan = TaskPlan(
        goal="Click the Save icon in Writer",
        summary="find then click",
        steps=[
            ToolCall(name=FIND_ICON_TOOL, arguments={"window_title": "Untitled - Writer", "target": "Save icon"}, expected_outcome="located"),
            ToolCall(name=CLICK_ICON_TOOL, arguments={"window_title": "Untitled - Writer", "target": "Save icon"}, expected_outcome="clicked"),
        ],
    )
    result = ctrl.run(plan)
    assert result.state is TaskState.COMPLETED
    assert asked == [FIND_ICON_TOOL, CLICK_ICON_TOOL]
    assert clicked == [(220, 140)]


def test_window_redaction_blacks_out_overlapping_private_window() -> None:
    img = Image.new("RGB", (400, 300), "white")
    windows = [
        PrivateWindow(WindowInfo(1, "Vault - 1Password", "1Password.exe"), (150, 100, 250, 200)),
        PrivateWindow(WindowInfo(2, "Untitled - Writer", "writer.exe"), (100, 50, 500, 350)),
    ]
    rects = private_rects(windows, origin=(100, 50))
    covered = redact(img, rects)
    assert covered.info["navya_hidden"] == 1
    assert covered.getpixel((80, 80)) == (0, 0, 0)
    assert covered.getpixel((10, 10)) == (255, 255, 255)


@pytest.mark.skipif(
    os.environ.get("NAVYA_LIVE_TESTS") != "1",
    reason="live synthetic-image vision call requires NAVYA_LIVE_TESTS=1",
)
def test_real_nemotron_vision_returns_box_for_synthetic_icon() -> None:
    from navya.env_file import load_env_file
    from navya.planners.openai_compat import OpenAICompatibleModel
    from navya.tools.vision import find_icon_box

    load_env_file(Path(".env"))
    img = Image.new("RGB", (600, 400), "white")
    draw = ImageDraw.Draw(img)
    # Draw a clear blue square button in the bottom-right quadrant: x in [420..520], y in [260..340]
    draw.rectangle((420, 260, 520, 340), fill=(30, 120, 220))
    model = OpenAICompatibleModel.nvidia_from_env()
    norm_box = find_icon_box(img, "blue square", model)
    cx = (norm_box[0] + norm_box[2]) / 2 * 0.6
    cy = (norm_box[1] + norm_box[3]) / 2 * 0.4
    assert 380 <= cx <= 560 and 220 <= cy <= 380, f"unexpected center ({cx}, {cy}) from {norm_box}"


def test_click_icon_refuses_if_the_window_moved_after_locating() -> None:
    service, backend, clicked = _make_service()
    service.grant_app("Untitled - Writer")
    service.find_icon("Untitled - Writer", "Save icon", FakeBoxVision({"found": True, "box": [200, 100, 400, 300]}))
    backend.capture_window = lambda _h: (  # type: ignore[attr-defined]
        Image.new("RGB", (400, 300), "white"), (300, 50, 700, 350))  # dragged 200 px right
    with pytest.raises(DesktopAccessError, match="moved"):
        service.click_icon("Untitled - Writer", "Save icon")
    assert clicked == []
