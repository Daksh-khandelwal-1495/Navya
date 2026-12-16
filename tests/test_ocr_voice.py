from __future__ import annotations

import subprocess

import pytest

from navya.planners.rules import RulePlanner
from navya.registry import ToolRegistry
from navya.schemas import RiskLevel
from navya.tools.ocr import register_ocr_tool
from navya.voice import VoiceError, listen_once


def test_screen_text_tool_is_read_only_capped_and_untrusted() -> None:
    images: list[str] = []
    registry = ToolRegistry()
    register_ocr_tool(
        registry,
        capture=lambda: "IMAGE",
        recognize=lambda image: images.append(image) or "x" * 9000,
    )
    tool = registry.get("screen.read_text")
    assert tool.risk is RiskLevel.READ_ONLY
    assert images == []
    data = tool.handler(registry.validate_arguments("screen.read_text", {}))
    assert images == ["IMAGE"]
    assert len(data["text"]) == 5000
    assert data["untrusted_content"] is True


@pytest.mark.parametrize("goal", ["Read the text on my screen", "What does my screen say?"])
def test_rules_route_screen_reading(goal: str) -> None:
    assert [s.name for s in RulePlanner().plan(goal).steps] == ["screen.read_text"]


def fake_run(stdout: str = "", code: int = 0):
    calls: list[tuple] = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, code, stdout, "boom")

    return run, calls


def test_listen_once_returns_transcript_without_a_shell() -> None:
    run, calls = fake_run("list my files\r\n")
    assert listen_once(run=run) == "list my files"
    command, kwargs = calls[0]
    assert command[0] == "powershell.exe"
    assert not kwargs.get("shell")
    assert kwargs["timeout"] > 0


@pytest.mark.parametrize("stdout, code", [("", 0), ("", 1)])
def test_listen_once_reports_silence_and_failure(stdout: str, code: int) -> None:
    run, _ = fake_run(stdout, code)
    with pytest.raises(VoiceError):
        listen_once(run=run)


def test_listen_once_reports_a_hung_recognizer() -> None:
    def run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 1)

    with pytest.raises(VoiceError):
        listen_once(run=run)
