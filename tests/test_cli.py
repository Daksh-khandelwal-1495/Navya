from __future__ import annotations

from typer.testing import CliRunner

from navya.cli import app


def test_status_shows_dry_run(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["status"])

    assert result.exit_code == 0
    assert "DRY RUN" in result.stdout


def test_plan_prints_structured_mock_plan() -> None:
    result = CliRunner().invoke(app, ["plan", "record this task"])

    assert result.exit_code == 0
    assert '"name": "system.echo"' in result.stdout


def test_run_is_dry_run_and_creates_audit_log(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["run", "record this task"])

    assert result.exit_code == 0
    assert "Navya run: DRY RUN" in result.stdout
    assert (tmp_path / "data" / "audit.jsonl").exists()
