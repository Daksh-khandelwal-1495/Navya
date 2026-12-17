from __future__ import annotations

import json
from pathlib import Path

import pytest

from navya.skillpacks import SkillError, SkillTrust, discover, expand, load_pack

KNOWN = {"desktop.open_app", "desktop.inspect_window", "desktop.type_text", "desktop.click",
         "workspace.create_text_file", "policy.blocked_action"}

QUICK_NOTE = '''
name = "quick-note"
description = "Jot a note into a new Notepad document."
triggers = ["quick note", "jot down"]
tools = ["desktop.open_app", "desktop.inspect_window", "desktop.type_text"]
playbook = "Use recipe.quick-note.write with the note text."

[[recipes]]
name = "write"
description = "Open Notepad and type a note."
parameters = ["text"]
steps = [
  { tool = "desktop.open_app", arguments = { app = "notepad" } },
  { tool = "desktop.type_text", arguments = { window_title = "Untitled - Notepad", control_name = "Text editor", text = "{text}" } },
]
'''

CLOCK = '''
name = "clock"
description = "Windows Clock: timers and alarms."
triggers = ["timer", "alarm", "stopwatch"]
tools = ["desktop.open_app", "desktop.inspect_window", "desktop.click"]
playbook = "Open the clock, inspect it, then click."

[[apps]]
name = "clock"
launch = "shell:AppsFolder\\\\Microsoft.WindowsAlarms_8wekyb3d8bbwe!App"
processes = ["ApplicationFrameHost.exe"]
allow_input = true
'''


def write(root: Path, name: str, text: str, playbook: str | None = None) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "skill.toml").write_text(text, encoding="utf-8")
    if playbook is not None:
        (folder / "playbook.md").write_text(playbook, encoding="utf-8")
    return folder


def test_loads_a_recipe_skill(tmp_path: Path) -> None:
    pack = load_pack(write(tmp_path, "quick-note", QUICK_NOTE), KNOWN)
    assert pack.name == "quick-note"
    assert pack.triggers == ("quick note", "jot down")
    assert [r.name for r in pack.recipes] == ["write"]
    assert pack.recipe_tools()[0].name == "recipe.quick-note.write"
    assert pack.recipe_tools()[0].arguments == {"text": "string"}


def test_loads_an_app_skill_with_a_store_app(tmp_path: Path) -> None:
    pack = load_pack(write(tmp_path, "clock", CLOCK), KNOWN)
    app = pack.apps[0]
    assert app.launch.startswith("shell:AppsFolder\\") and app.processes == frozenset({"applicationframehost.exe"})


def test_playbook_file_is_used_and_counted_in_the_fingerprint(tmp_path: Path) -> None:
    folder = write(tmp_path, "quick-note", QUICK_NOTE.replace('playbook = "Use recipe.quick-note.write with the note text."\n', ""), "From the file.")
    first = load_pack(folder, KNOWN)
    assert first.playbook == "From the file."
    (folder / "playbook.md").write_text("Changed.", encoding="utf-8")
    assert load_pack(folder, KNOWN).digest != first.digest


@pytest.mark.parametrize(
    "change, message",
    [
        (('tools = ["desktop.open_app"', 'tools = ["shell.run"'), "unknown tool"),
        (('name = "quick-note"', 'name = "Quick Note!"'), "name"),
        (('{ tool = "desktop.open_app"', '{ tool = "shell.run"'), "unknown tool"),
        (('text = "{text}"', 'text = "{secret}"'), "parameter"),
        (('tools = ["desktop.open_app"', 'tools = ["policy.blocked_action", "desktop.open_app"'), "policy"),
    ],
)
def test_invalid_skills_are_rejected(tmp_path: Path, change: tuple[str, str], message: str) -> None:
    with pytest.raises(SkillError, match=message):
        load_pack(write(tmp_path, "quick-note", QUICK_NOTE.replace(*change)), KNOWN)


@pytest.mark.parametrize(
    "launch, processes",
    [
        ("powershell.exe", '["powershell.exe"]'),
        ("cmd.exe", '["cmd.exe"]'),
        (r"C:\Windows\regedit.exe", '["regedit.exe"]'),
        ("notepad.exe & calc", '["notepad.exe"]'),
        ("ok.exe", '["explorer.exe"]'),
        ("ok.exe", "[]"),
    ],
)
def test_apps_cannot_be_shells_or_tricks(tmp_path: Path, launch: str, processes: str) -> None:
    import re

    text = re.sub(r"(?m)^launch = .*$", lambda _m: f"launch = '{launch}'", CLOCK)
    text = re.sub(r"(?m)^processes = .*$", lambda _m: f"processes = {processes}", text)
    with pytest.raises(SkillError):
        load_pack(write(tmp_path, "clock", text), KNOWN)


def test_skill_cannot_replace_a_built_in_app(tmp_path: Path) -> None:
    text = CLOCK.replace('name = "clock"\nlaunch', 'name = "notepad"\nlaunch')
    with pytest.raises(SkillError, match="built-in"):
        load_pack(write(tmp_path, "clock", text), KNOWN)


def test_folder_name_must_match(tmp_path: Path) -> None:
    with pytest.raises(SkillError, match="folder"):
        load_pack(write(tmp_path, "other", QUICK_NOTE), KNOWN)


def test_expand_fills_parameters_and_checks_them(tmp_path: Path) -> None:
    pack = load_pack(write(tmp_path, "quick-note", QUICK_NOTE), KNOWN)
    calls = expand(pack, "write", {"text": "buy milk"})
    assert [c.name for c in calls] == ["desktop.open_app", "desktop.type_text"]
    assert calls[1].arguments["text"] == "buy milk"
    with pytest.raises(SkillError):
        expand(pack, "write", {})
    with pytest.raises(SkillError):
        expand(pack, "write", {"text": "x", "extra": "y"})


def test_discover_reports_bad_skills_without_stopping(tmp_path: Path) -> None:
    write(tmp_path, "quick-note", QUICK_NOTE)
    write(tmp_path, "broken", "name = ")
    packs, problems = discover(tmp_path, KNOWN)
    assert [p.name for p in packs] == ["quick-note"]
    assert "broken" in problems[0]


def test_trust_pins_the_exact_files(tmp_path: Path) -> None:
    folder = write(tmp_path / "skills", "quick-note", QUICK_NOTE)
    trust = SkillTrust(tmp_path / "skills.json")
    pack = load_pack(folder, KNOWN)
    assert trust.status(pack) == "disabled"
    trust.enable(pack)
    assert trust.status(pack) == "enabled"
    assert json.loads((tmp_path / "skills.json").read_text())["enabled"]["quick-note"] == pack.digest
    (folder / "skill.toml").write_text(QUICK_NOTE.replace("jot down", "jot down quickly"), encoding="utf-8")
    assert trust.status(load_pack(folder, KNOWN)) == "changed"
    trust.disable("quick-note")
    assert trust.status(pack) == "disabled"
