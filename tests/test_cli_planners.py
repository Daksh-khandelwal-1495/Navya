from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from navya.cli import app


@pytest.fixture(autouse=True)
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NAVYA_CLOUD_ENABLED", raising=False)
    return tmp_path


def invoke(args, input=None):
    return CliRunner().invoke(app, args, input=input)


def test_run_uses_rule_planner_by_default() -> None:
    result = invoke(["run", "List the files in my Navya workspace"])
    assert result.exit_code == 0
    assert "workspace.list_files" in result.stdout


def test_prohibited_request_is_blocked_with_explanation() -> None:
    result = invoke(["run", "Delete this folder"])
    assert result.exit_code == 1
    assert "prohibited" in result.stdout.lower()


def test_dry_run_inspect_screen_reports_no_action(in_tmp: Path) -> None:
    result = invoke(["run", "Take a screenshot and tell me the foreground application"])
    assert result.exit_code == 0
    assert "DRY RUN" in result.stdout
    assert list((in_tmp / "data" / "screenshots").glob("*.png")) == []


def test_create_file_end_to_end_live(in_tmp: Path) -> None:
    result = invoke(
        ["run", "Create a file named meeting_notes.txt with this text: hello team", "--live"],
        input="LIVE\ny\n",
    )
    assert result.exit_code == 0
    assert (in_tmp / "data" / "workspace" / "meeting_notes.txt").read_text() == "hello team"


def test_create_file_dry_run_writes_nothing(in_tmp: Path) -> None:
    result = invoke(["run", "Create a file named a.txt with text: hi"])
    assert result.exit_code == 0
    assert not (in_tmp / "data" / "workspace" / "a.txt").exists()


def test_unknown_planner_rejected() -> None:
    assert invoke(["plan", "x", "--planner", "magic"]).exit_code != 0


def test_cloud_planner_disabled_by_default() -> None:
    result = invoke(["plan", "x", "--planner", "cloud"])
    assert result.exit_code != 0
    assert "disabled" in result.stdout.lower()


def test_history_records_runs_and_prunes(in_tmp: Path) -> None:
    invoke(["run", "List the files in my workspace"])
    shown = invoke(["history"])
    assert shown.exit_code == 0
    assert "workspace.list_files" in shown.stdout
    assert invoke(["history", "--prune"]).exit_code == 0
