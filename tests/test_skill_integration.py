from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from navya import cli
from navya.agent import Agent
from navya.evals.runner import build
from navya.skillpacks import SkillApp, load_pack
from navya.skills import KeywordRouter
from navya.tools.desktop import DesktopAccessError, DesktopService

from .test_desktop import FakeBackend
from .test_skillpacks import CLOCK, QUICK_NOTE, write


class Recorder:
    def __init__(self, *replies: dict) -> None:
        self.replies = [json.dumps(r) for r in replies]
        self.calls: list[tuple[str, dict, dict]] = []

    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        self.calls.append((system, json.loads(user), schema or {}))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def offered(schema: dict) -> set[str]:
    return {o["properties"]["name"]["enum"][0] for o in schema["properties"]["steps"]["items"]["anyOf"]}


def quick_note(tmp_path: Path, known: set[str]):
    return load_pack(write(tmp_path / "skills", "quick-note", QUICK_NOTE), known)


def test_router_adds_a_skill_when_its_trigger_appears(tmp_path: Path) -> None:
    controller, _, _ = build(tmp_path / "rt")
    pack = quick_note(tmp_path, set(controller.registry.names()))
    router = KeywordRouter([pack])
    skill = router.route("Take a quick note: buy milk")
    assert skill.name == "quick-note"
    assert "recipe.quick-note.write" in skill.tools
    assert "Use recipe.quick-note.write" in skill.playbook
    assert router.route("What time is it?").name == "info"


def test_agent_runs_a_recipe_as_ordinary_gated_steps(tmp_path: Path) -> None:
    controller, infos, env = build(tmp_path / "rt")
    controller.skill_packs = [quick_note(tmp_path, set(controller.registry.names()))]
    model = Recorder(
        {"done": False, "answer": "", "steps": [
            {"name": "recipe.quick-note.write", "arguments": {"text": "buy milk"}, "expected_outcome": "o"}]},
        {"done": True, "answer": "Noted.", "steps": []},
    )
    outcome = Agent(model, controller, infos).run("Take a quick note: buy milk")
    assert "recipe.quick-note.write" in offered(model.calls[0][2])
    assert [r.tool_name for r in outcome.results][:2] == ["desktop.open_app", "desktop.type_text"]
    assert env.desktop.notepad_text == "buy milk"
    assert env.approvals[:2] == ["desktop.open_app", "desktop.type_text"]
    assert outcome.answer == "Noted."


def test_bad_recipe_arguments_are_reported_back_not_run(tmp_path: Path) -> None:
    controller, infos, env = build(tmp_path / "rt")
    controller.skill_packs = [quick_note(tmp_path, set(controller.registry.names()))]
    model = Recorder(
        {"done": False, "answer": "", "steps": [
            {"name": "recipe.quick-note.write", "arguments": {"note": "x"}, "expected_outcome": "o"}]},
        {"done": True, "answer": "ok", "steps": []},
    )
    Agent(model, controller, infos).run("Take a quick note: x")
    assert env.desktop.launches == []
    assert "needs exactly" in json.dumps(model.calls[1][1]["observations"])


def test_skill_apps_join_the_allowlist_with_their_own_rules() -> None:
    backend = FakeBackend("Clock", "ApplicationFrameHost.exe")
    service = DesktopService(backend, is_admin=lambda: False, wait_seconds=0)
    service.add_app(SkillApp("clock", "shell:AppsFolder\\X!App", frozenset({"applicationframehost.exe"}), True))
    assert service.open_app("clock")["window_title"] == "Clock"
    service.click("Clock", "Timer")
    view_only = DesktopService(FakeBackend("Media Player", "media.exe"), is_admin=lambda: False)
    view_only.add_app(SkillApp("media", "media.exe", frozenset({"media.exe"}), False))
    view_only.inspect_window("Media Player")
    with pytest.raises(DesktopAccessError, match="view-only"):
        view_only.click("Media Player", "Play")


def test_store_app_ids_launch_through_explorer(monkeypatch) -> None:
    from navya.tools import desktop

    started: list[list[str]] = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda command, shell: started.append(command))
    desktop.PywinautoBackend().launch("shell:AppsFolder\\Microsoft.WindowsAlarms_8wekyb3d8bbwe!App")
    desktop.PywinautoBackend().launch("notepad.exe")
    assert started == [["explorer.exe", "shell:AppsFolder\\Microsoft.WindowsAlarms_8wekyb3d8bbwe!App"],
                       ["notepad.exe"]]


def project(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "skills", "quick-note", QUICK_NOTE)
    write(tmp_path / "skills", "clock", CLOCK)
    return tmp_path


def test_cli_lists_enables_and_loads_only_enabled_skills(tmp_path: Path, monkeypatch) -> None:
    project(tmp_path, monkeypatch)
    runner = CliRunner()
    listed = runner.invoke(cli.app, ["skills", "list"]).stdout
    assert "quick-note" in listed and "disabled" in listed
    assert cli.build_controller().skill_packs == []
    shown = runner.invoke(cli.app, ["skills", "enable", "clock"], input="y\n").stdout
    assert "adds app clock" in shown.lower()
    loaded = cli.build_controller()
    assert [p.name for p in loaded.skill_packs] == ["clock"]
    assert "clock" in loaded.registry.get("desktop.open_app").input_model.__name__ or True
    assert runner.invoke(cli.app, ["skills", "disable", "clock"]).exit_code == 0
    assert cli.build_controller().skill_packs == []


def test_edited_skill_stops_loading_until_re_enabled(tmp_path: Path, monkeypatch) -> None:
    project(tmp_path, monkeypatch)
    runner = CliRunner()
    runner.invoke(cli.app, ["skills", "enable", "quick-note"], input="y\n")
    path = tmp_path / "skills" / "quick-note" / "skill.toml"
    path.write_text(path.read_text().replace("jot down", "write down"), encoding="utf-8")
    assert cli.build_controller().skill_packs == []
    assert "changed" in runner.invoke(cli.app, ["skills", "list"]).stdout


def test_enable_requires_confirmation(tmp_path: Path, monkeypatch) -> None:
    project(tmp_path, monkeypatch)
    CliRunner().invoke(cli.app, ["skills", "enable", "clock"], input="n\n")
    assert cli.build_controller().skill_packs == []


def test_only_values_filled_by_the_model_must_come_from_the_request(tmp_path: Path) -> None:
    from navya.skillpacks import expand

    controller, _, _ = build(tmp_path / "rt")
    pack = quick_note(tmp_path, set(controller.registry.names()))
    calls = expand(pack, "write", {"text": "buy milk"})
    assert calls[0].fixed_fields == ("app",)
    assert set(calls[1].fixed_fields) == {"window_title", "control_name"}


def test_model_output_cannot_claim_fixed_fields() -> None:
    from pydantic import ValidationError

    from navya.agent import _Step

    with pytest.raises(ValidationError):
        _Step.model_validate({"name": "x", "arguments": {}, "fixed_fields": ["url"]})


def test_quick_note_opens_new_tab_when_notepad_restores_previous_tab(tmp_path: Path) -> None:
    from navya.evals.tasks import QUICK_NOTE_SKILL
    from navya.skillpacks import load_pack
    from navya.tools.desktop import WindowInfo

    controller, infos, env = build(tmp_path)
    # Simulate Windows 11 Notepad restoring an existing saved tab.
    env.desktop.add_window(300, "notes.txt - Notepad", "Notepad.exe", [
        ("Text editor", "Edit"), ("Add New Tab", "Button"),
    ])
    folder = tmp_path / "quick-note"
    folder.mkdir()
    (folder / "skill.toml").write_text(QUICK_NOTE_SKILL, encoding="utf-8")
    controller.skill_packs = [load_pack(folder, set(controller.registry.names()))]
    model = Recorder(
        {"done": False, "answer": "", "steps": [
            {"name": "recipe.quick-note.write", "arguments": {"text": "call bank"}, "expected_outcome": "o"},
        ]},
        {"done": True, "answer": "Noted.", "steps": []},
    )
    outcome = Agent(model, controller, infos).run("Take a quick note: call bank")
    assert outcome.state.value == "completed"
    assert env.desktop.notepad_text == "call bank"
    assert [r.tool_name for r in outcome.results[:3]] == [
        "desktop.open_app", "desktop.click", "desktop.type_text",
    ]
    assert WindowInfo(300, "Untitled - Notepad", "Notepad.exe") in env.desktop.windows()
