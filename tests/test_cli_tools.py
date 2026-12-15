from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from navya.cli import app


@pytest.fixture(autouse=True)
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def invoke(args: list[str], input: str | None = None):
    return CliRunner().invoke(app, args, input=input)


def test_tools_lists_registered_tools() -> None:
    result = invoke(["tools"])
    assert result.exit_code == 0
    for name in (
        "system.time",
        "workspace.list_files",
        "workspace.read_text_file",
        "workspace.create_text_file",
        "screen.capture",
        "browser.read_page",
    ):
        assert name in result.stdout


def test_call_read_only_tool_runs_in_dry_run() -> None:
    result = invoke(["call", "system.time"])
    assert result.exit_code == 0
    assert "DRY RUN" in result.stdout
    assert "utc" in result.stdout


def test_dry_run_skips_file_creation(in_tmp: Path) -> None:
    args = json.dumps({"relative_path": "a.txt", "content": "hi"})
    result = invoke(["call", "workspace.create_text_file", "--args", args])
    assert result.exit_code == 0
    assert "skipped" in result.stdout.lower() or "Dry-run" in result.stdout
    assert not (in_tmp / "data" / "workspace" / "a.txt").exists()


def test_live_requires_typed_confirmation_and_approval(in_tmp: Path) -> None:
    args = json.dumps({"relative_path": "a.txt", "content": "hi"})
    result = invoke(
        ["call", "workspace.create_text_file", "--args", args, "--live"],
        input="LIVE\ny\n",
    )
    assert result.exit_code == 0
    assert "LIVE ACTIONS" in result.stdout
    assert (in_tmp / "data" / "workspace" / "a.txt").read_text() == "hi"


def test_live_with_wrong_confirmation_aborts(in_tmp: Path) -> None:
    args = json.dumps({"relative_path": "a.txt", "content": "hi"})
    result = invoke(
        ["call", "workspace.create_text_file", "--args", args, "--live"],
        input="nope\ny\n",
    )
    assert result.exit_code != 0
    assert not (in_tmp / "data" / "workspace" / "a.txt").exists()


def test_denied_approval_does_not_write(in_tmp: Path) -> None:
    args = json.dumps({"relative_path": "a.txt", "content": "hi"})
    result = invoke(
        ["call", "workspace.create_text_file", "--args", args, "--live"],
        input="LIVE\nn\n",
    )
    assert result.exit_code != 0
    assert not (in_tmp / "data" / "workspace" / "a.txt").exists()


def test_unknown_tool_and_bad_json_fail_safely() -> None:
    assert invoke(["call", "shell.run"]).exit_code != 0
    assert invoke(["call", "system.time", "--args", "{not json"]).exit_code != 0
    assert invoke(["call", "system.time", "--args", "[1]"]).exit_code != 0
    assert invoke(["--bogus"]).exit_code != 0


def test_traversal_is_blocked_end_to_end() -> None:
    args = json.dumps({"relative_path": "../evil.txt"})
    result = invoke(["call", "workspace.read_text_file", "--args", args])
    assert result.exit_code != 0


def test_list_files_after_live_create(in_tmp: Path) -> None:
    args = json.dumps({"relative_path": "n.md", "content": "x"})
    invoke(["call", "workspace.create_text_file", "--args", args, "--live"], input="LIVE\ny\n")
    result = invoke(["call", "workspace.list_files"])
    assert "n.md" in result.stdout


def test_log_shows_recent_events() -> None:
    invoke(["call", "system.time"])
    result = invoke(["log", "-n", "5"])
    assert result.exit_code == 0
    assert "system.time" in result.stdout


def test_status_reports_mode_and_tools() -> None:
    result = invoke(["status"])
    assert "DRY RUN" in result.stdout
    assert "workspace.list_files" in result.stdout
