"""Clipboard helper: read only when asked, never share with a cloud model without your OK."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from navya.tools.clipboard import (
    READ_TOOL,
    WRITE_TOOL,
    ClipboardService,
    register_clipboard_tools,
)


class Board:
    def __init__(self, text: str = "") -> None:
        self.text = text

    def read(self) -> str:
        return self.text

    def write(self, text: str) -> None:
        self.text = text


def test_reading_returns_the_text_marked_as_private_and_untrusted() -> None:
    service = ClipboardService(Board("teh quick brown fox").read, Board().write)
    data = service.read()
    assert data["clipboard_text"] == "teh quick brown fox" and data["characters"] == 19
    assert data["private"] is True and data["untrusted_content"] is True


def test_secrets_in_the_clipboard_are_hidden() -> None:
    service = ClipboardService(Board("my key is sk-ant-api03-abcdefghijklmnopqrstuvwxyz123456").read,
                               Board().write)
    data = service.read()
    assert "abcdefghijklmnop" not in data["clipboard_text"]
    assert data["hidden_secrets"] is True


def test_empty_and_long_clipboards() -> None:
    assert ClipboardService(Board("").read, Board().write).read()["characters"] == 0
    long = ClipboardService(Board("a" * 50_000).read, Board().write).read()
    assert len(long["clipboard_text"]) == 20_000 and long["truncated"] is True


def test_writing_puts_text_on_the_clipboard() -> None:
    board = Board("teh fox")
    service = ClipboardService(board.read, board.write)
    assert service.write("the fox") == {"copied_to_clipboard": 7}
    assert board.text == "the fox"


def test_tool_risks(tmp_path: Path) -> None:
    from navya.registry import ToolRegistry
    from navya.schemas import RiskLevel

    registry = ToolRegistry()
    register_clipboard_tools(registry, ClipboardService(Board().read, Board().write))
    assert registry.get(READ_TOOL).risk == RiskLevel.READ_ONLY
    assert registry.get(WRITE_TOOL).risk == RiskLevel.INTERACTIVE  # changes your clipboard


@pytest.mark.parametrize("goal", ["What's on my clipboard?", "Read my clipboard",
                                  "show me what I copied"])
def test_simple_mode_reads_the_clipboard(goal: str) -> None:
    from navya.planners.rules import RulePlanner

    assert [s.name for s in RulePlanner().plan(goal).steps] == [READ_TOOL]


def test_ai_mode_routes_clipboard_requests() -> None:
    from navya.skills import KeywordRouter, requirements

    goal = "Fix the grammar in my clipboard"
    skill = KeywordRouter().route(goal)
    assert {READ_TOOL, WRITE_TOOL} <= set(skill.tools)
    assert any(READ_TOOL in r.tools for r in requirements(goal, skill))


# ----- the cloud model only sees it with your OK ------------------------------------------------
class Script:
    def __init__(self, remote: bool) -> None:
        self.remote, self.prompts = remote, []
        self.replies = [
            json.dumps({"done": False, "answer": "", "steps": [
                {"name": READ_TOOL, "arguments": {}, "expected_outcome": "o"}]}),
            json.dumps({"done": True, "answer": "Summary", "steps": []}),
        ]

    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        self.prompts.append(user)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def run_agent(tmp_path: Path, model: Script, approver) -> None:
    from navya.agent import Agent
    from navya.audit import AuditLogger
    from navya.config import Settings
    from navya.controller import TaskController
    from navya.planners.model import ToolInfo
    from navya.policy import PolicyEngine
    from navya.registry import ToolRegistry

    registry = ToolRegistry()
    register_clipboard_tools(registry, ClipboardService(Board("secret plans for Friday").read,
                                                        Board().write))
    controller = TaskController(Settings(data_dir=tmp_path / "d", dry_run=False), registry,
                                PolicyEngine(), AuditLogger(tmp_path / "a.jsonl"),
                                approver=approver)
    Agent(model, controller, [ToolInfo(READ_TOOL, "read", {})]).run("Summarise what I copied")


def test_clipboard_reaches_a_cloud_model_only_after_consent(tmp_path: Path) -> None:
    asked: list = []
    declined = Script(remote=True)
    run_agent(tmp_path / "a", declined, lambda r: asked.append(r) or False)
    assert "Friday" not in declined.prompts[1] and "not shared" in declined.prompts[1]
    assert asked and "clipboard" in asked[0].operation.casefold()

    allowed = Script(remote=True)
    run_agent(tmp_path / "b", allowed, lambda r: True)
    assert "Friday" in allowed.prompts[1]


def test_a_local_model_reads_the_clipboard_without_asking(tmp_path: Path) -> None:
    asked: list = []
    local = Script(remote=False)
    run_agent(tmp_path, local, lambda r: asked.append(r) or False)
    assert asked == [] and "Friday" in local.prompts[1]
