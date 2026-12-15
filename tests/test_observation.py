from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from navya.cli import app
from navya.registry import ToolRegistry
from navya.schemas import RiskLevel
from navya.tools.screenshot import ScreenshotService, cleanup_screenshots
from navya.tools.window import register_window_tool


def test_foreground_window_tool_reports_title_read_only() -> None:
    registry = ToolRegistry()
    register_window_tool(registry, title_provider=lambda: "Notepad")
    tool = registry.get("screen.foreground_window")
    assert tool.risk is RiskLevel.READ_ONLY
    assert tool.handler(registry.validate_arguments("screen.foreground_window", {})) == {
        "title": "Notepad"
    }


def test_foreground_window_unavailable_title_is_empty_string() -> None:
    registry = ToolRegistry()
    register_window_tool(registry, title_provider=lambda: None)
    tool = registry.get("screen.foreground_window")
    assert tool.handler(registry.validate_arguments("screen.foreground_window", {})) == {"title": ""}


class FakeImage:
    def save(self, path: Path, format: str) -> None:
        path.write_bytes(b"png")


def test_cleanup_removes_only_listed_captures(tmp_path: Path) -> None:
    service = ScreenshotService(tmp_path / "shots", capture_image=FakeImage)
    first = service.capture().path
    second = service.capture().path
    removed = cleanup_screenshots([first])
    assert removed == 1
    assert not first.exists() and second.exists()


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_screenshot_is_deleted_after_task_by_default(in_tmp: Path) -> None:
    result = CliRunner().invoke(app, ["call", "screen.capture"])
    assert result.exit_code == 0
    assert list((in_tmp / "data" / "screenshots").glob("*.png")) == []
    assert "deleted" in result.stdout.lower()


def test_screenshot_kept_when_requested(in_tmp: Path) -> None:
    result = CliRunner().invoke(app, ["call", "screen.capture", "--keep-screenshots"])
    assert result.exit_code == 0
    assert len(list((in_tmp / "data" / "screenshots").glob("*.png"))) == 1


def test_window_tool_registered_in_cli(in_tmp: Path) -> None:
    result = CliRunner().invoke(app, ["call", "screen.foreground_window"])
    assert result.exit_code == 0
    assert "title" in result.stdout
    json.loads(result.stdout[result.stdout.index("{") :])
