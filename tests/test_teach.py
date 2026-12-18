"""Phase 8.2: from a demonstration to a draft skill."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from navya.skillpacks import expand, load_pack
from navya.teach import (
    TEACH_TOOLS,
    Clicked,
    Pressed,
    Target,
    TeachError,
    Typed,
    build_steps,
    draft_taught_skill,
    param_name,
    save_taught_skill,
    stable_title,
)

SHEET = "Week 51 - Timesheet"


def sheet(name: str, kind: str = "Button", title: str = SHEET, password: bool = False) -> Target:
    return Target(title, "timesheet.exe", name, kind, password)


DEMO = [
    Clicked(sheet("New entry")),
    Clicked(sheet("New entry")),                  # double click: one step
    Clicked(sheet("Hours", "Edit")),              # click into a field, then type: the type is enough
    Typed(sheet("Hours", "Edit"), "3"),
    Typed(sheet("Notes", "Edit"), ""),            # touched but left empty: dropped
    Typed(sheet("Notes", "Edit"), "Fixed the login bug"),
    Pressed(sheet(""), ("Ctrl+S",)),
    Pressed(sheet(""), ("Enter",)),
    Clicked(Target("Saved", "timesheet.exe", "OK", "Button")),
]


def test_steps_drop_noise_and_merge_keys() -> None:
    steps, skipped = build_steps(DEMO)
    assert skipped == []
    assert [(s.kind, s.control_name, s.text, s.keys) for s in steps] == [
        ("click", "New entry", "", ()),
        ("type", "Hours", "3", ()),
        ("type", "Notes", "Fixed the login bug", ()),
        ("keys", "", "", ("Ctrl+S", "Enter")),
        ("click", "OK", "", ()),
    ]


@pytest.mark.parametrize("target, reason", [
    (sheet("Password", "Edit", password=True), "password field"),
    (Target("Inbox - Outlook", "olk.exe", "Send", "Button"), "chat or mail app"),
    (Target("WhatsApp", "whatsapp.exe", "Send", "Button"), "chat or mail app"),
    (Target("Bank - Edge", "msedge.exe", "Pay", "Button"), "your browser"),
    (Target("Windows PowerShell", "powershell.exe", "x", "Edit"), "can run commands"),
    (Target("Navya", "python.exe", "Run", "Button"), "Navya itself"),
    (sheet(""), "no name"),
])
def test_private_and_risky_places_are_never_recorded(target: Target, reason: str) -> None:
    steps, skipped = build_steps([Typed(target, "secret 1234"), Clicked(sheet("New entry"))])
    assert [s.control_name for s in steps] == ["New entry"]
    assert len(skipped) == 1 and reason in skipped[0]
    assert "secret" not in skipped[0]  # what was typed is never repeated


def test_a_caller_can_mark_more_windows_private() -> None:
    steps, skipped = build_steps(DEMO, private=lambda t: t.window_title == "Saved")
    assert steps[-1].control_name != "OK" and "private window" in skipped[0]


def test_unknown_keys_are_never_recorded() -> None:
    steps, _ = build_steps([Pressed(sheet(""), ("Ctrl+C",)), Pressed(sheet(""), ("Alt+F4",)),
                            Pressed(sheet(""), ("Enter",))])
    assert [s.keys for s in steps] == [("Enter",)]


def test_nothing_left_to_learn_is_an_error(tmp_path: Path) -> None:
    steps, _ = build_steps([Typed(Target("Chat", "whatsapp.exe", "Message", "Edit"), "hi")])
    with pytest.raises(TeachError, match="Nothing"):
        draft_taught_skill("chat-hello", "Say hi", steps, {})


def test_names_for_titles_and_parameters() -> None:
    assert stable_title("Week 51 - Timesheet") == "Timesheet"
    assert stable_title("Saved") == "Saved"
    assert param_name("Hours worked") == "hours_worked"
    assert param_name("") == "text"
    assert param_name("2nd field!") == "field"


def test_draft_is_a_valid_skill_whose_recipe_replays_with_new_values(tmp_path: Path) -> None:
    steps, _ = build_steps(DEMO)
    text = draft_taught_skill(
        "log-hours", "Log hours in the timesheet", steps,
        {"timesheet.exe": ("Timesheet", "shell:AppsFolder\\Contoso.Timesheet_8wekyb3d8bbwe!App")},
        open_first=True,
    )
    data = tomllib.loads(text)
    assert data["name"] == "log-hours" and "log hours" in data["triggers"]
    assert data["expect"] == ["New entry", "Hours", "Notes"]  # controls of the first window, for smoke
    assert data["apps"][0]["processes"] == ["timesheet.exe"] and data["apps"][0]["allow_input"]
    (tmp_path / "log-hours").mkdir()
    (tmp_path / "log-hours" / "skill.toml").write_text(text, encoding="utf-8")
    pack = load_pack(tmp_path / "log-hours", set(TEACH_TOOLS))
    recipe = pack.recipes[0]
    assert recipe.name == "replay" and recipe.parameters == ("hours", "notes")
    calls = expand(pack, "replay", {"hours": "5", "notes": "Reviewed PRs"})
    assert [(c.name, c.arguments) for c in calls] == [
        ("desktop.open_app", {"app": "timesheet"}),
        ("desktop.click", {"window_title": "Timesheet", "control_name": "New entry"}),
        ("desktop.type_text", {"window_title": "Timesheet", "control_name": "Hours", "text": "5"}),
        ("desktop.type_text", {"window_title": "Timesheet", "control_name": "Notes",
                               "text": "Reviewed PRs"}),
        ("desktop.press_keys", {"window_title": "Timesheet", "keys": ["Ctrl+S", "Enter"]}),
        ("desktop.click", {"window_title": "Saved", "control_name": "OK"}),
    ]
    assert "recipe.log-hours.replay" in pack.playbook


def test_values_the_user_keeps_stay_literal_and_builtin_apps_need_no_entry() -> None:
    steps, _ = build_steps([Typed(Target("Untitled - Notepad", "notepad.exe", "Text editor", "Document"),
                                  "Standup notes")])
    data = tomllib.loads(draft_taught_skill("standup", "Start standup notes", steps, {},
                                            literal={0}, open_first=True))
    recipe = data["recipes"][0]
    assert recipe["parameters"] == []
    assert recipe["steps"][0] == {"tool": "desktop.open_app", "arguments": {"app": "notepad"}}
    assert recipe["steps"][1]["arguments"]["text"] == "Standup notes"
    assert "apps" not in data


def test_save_writes_a_disabled_draft_and_never_overwrites(tmp_path: Path) -> None:
    steps, _ = build_steps(DEMO)
    apps = {"timesheet.exe": ("Timesheet", "timesheet.exe")}
    folder = save_taught_skill(tmp_path, "log-hours", "Log hours", steps, apps)
    assert (folder / "skill.toml").is_file()
    with pytest.raises(TeachError, match="already exists"):
        save_taught_skill(tmp_path, "log-hours", "Log hours", steps, apps)
    with pytest.raises(TeachError, match="lowercase"):
        save_taught_skill(tmp_path, "Log Hours!", "Log hours", steps, apps)


def test_recipes_may_hold_fixed_key_lists_but_not_placeholders_in_them(tmp_path: Path) -> None:
    from navya.skillpacks import SkillError

    folder = tmp_path / "keys"
    folder.mkdir()
    base = ('name = "keys"\ndescription = "d"\ntriggers = ["keys"]\nplaybook = "p"\n'
            '[[recipes]]\nname = "go"\ndescription = "d"\nparameters = ["k"]\n')
    (folder / "skill.toml").write_text(
        base + 'steps = [{ tool = "desktop.press_keys", arguments = { window_title = "W", '
               'keys = ["{k}"] } }]\n', encoding="utf-8")
    with pytest.raises(SkillError, match="fixed lists"):
        load_pack(folder, set(TEACH_TOOLS))


def test_a_taught_skill_replays_with_new_values_through_the_gates(tmp_path: Path) -> None:
    import json

    from navya.agent import Agent
    from navya.evals.runner import build

    writer = Target("Untitled - Writer", "writer.exe", "Document", "Edit")
    dialog = "Save As"
    demo = [
        Typed(writer, "Status: on track"),
        Pressed(writer, ("Ctrl+S",)),
        Typed(Target(dialog, "writer.exe", "File name", "Edit"), "status-week-51"),
        Clicked(Target(dialog, "writer.exe", "Save", "Button")),
    ]
    steps, skipped = build_steps(demo)
    assert skipped == []
    folder = save_taught_skill(tmp_path / "skills", "status-update", "Write and save a status update",
                               steps, {"writer.exe": ("Writer", "writer.exe")})
    controller, infos, env = build(tmp_path / "rt")
    pack = load_pack(folder, set(controller.registry.names()))
    env.desktop_service.add_app(pack.apps[0])
    controller.skill_packs = [pack]

    class Model:
        def __init__(self) -> None:
            self.turns = [
                {"done": False, "answer": "", "steps": [{
                    "name": "recipe.status-update.replay", "expected_outcome": "saved",
                    "arguments": {"document": "Status: blocked on review", "file_name": "status-week-52"}}]},
                {"done": True, "answer": "Saved.", "steps": []},
            ]

        def complete(self, system: str, user: str, schema: dict | None = None) -> str:
            return json.dumps(self.turns.pop(0) if len(self.turns) > 1 else self.turns[0])

    goal = "Status update: write Status: blocked on review and save it as status-week-52"
    outcome = Agent(Model(), controller, infos).run(goal)
    assert env.desktop.writer_text == "Status: blocked on review"
    assert env.desktop.keys_pressed == [(500, ["Ctrl+S"])]
    assert env.desktop.saved_as == ["status-week-52"]
    assert outcome.state.value == "completed"
    assert "desktop.type_text" in env.approvals  # replayed steps still ask, one by one or batched


def test_a_click_into_a_left_out_password_field_is_dropped_too() -> None:
    pin = sheet("PIN", "Edit", password=True)
    steps, skipped = build_steps([Clicked(pin), Typed(pin, ""), Clicked(sheet("Save"))])
    assert [s.control_name for s in steps] == ["Save"]
    assert "password field" in skipped[0]


def test_launches_and_open_first_defaults() -> None:
    from navya.teach import default_open_first, launches_for

    steps, _ = build_steps(DEMO + [Typed(Target("Untitled - Notepad", "notepad.exe", "Text editor", "Document"), "x")])
    seen: list[str] = []
    apps = launches_for(steps, lambda title: seen.append(title) or ("Timesheet", "shell:AppsFolder\\T!App"))
    assert apps == {"timesheet.exe": ("Timesheet", "shell:AppsFolder\\T!App")}  # notepad is built in
    assert seen == ["Timesheet"]
    assert launches_for(steps, lambda _t: None)["timesheet.exe"] == ("timesheet", "timesheet.exe")
    assert default_open_first(steps, {"timesheet.exe"}) is False
    assert default_open_first(steps, set()) is True


def test_unnamed_click_with_ocr_text_becomes_click_text_and_replays(tmp_path: Path) -> None:
    import json

    from navya.agent import Agent
    from navya.evals.runner import build

    target = Target("Untitled - Writer", "writer.exe", "", "Pane", ocr_text="Preview")
    steps, skipped = build_steps([Clicked(target), Clicked(target)])
    assert skipped == []
    assert [(s.kind, s.control_name) for s in steps] == [("click_text", "Preview")]
    assert "click text 'Preview'" in steps[0].describe()

    folder = save_taught_skill(
        tmp_path / "skills",
        "preview-doc",
        "Click Preview in Writer",
        steps,
        {"writer.exe": ("Writer", "writer.exe")},
    )
    data = tomllib.loads((folder / "skill.toml").read_text(encoding="utf-8"))
    assert data["expect"] == []  # OCR text is not a UIA control name for smoke checks
    assert data["recipes"][0]["steps"] == [
        {"tool": "desktop.click_text", "arguments": {"window_title": "Writer", "text": "Preview"}}
    ]

    controller, infos, env = build(tmp_path / "rt")
    pack = load_pack(folder, set(controller.registry.names()))
    env.desktop_service.add_app(pack.apps[0])
    controller.skill_packs = [pack]

    class Model:
        def __init__(self) -> None:
            self.turns = [
                {"done": False, "answer": "", "steps": [
                    {"name": "recipe.preview-doc.replay", "arguments": {}, "expected_outcome": "ok"}
                ]},
                {"done": True, "answer": "Done.", "steps": []},
            ]

        def complete(self, system: str, user: str, schema: dict | None = None) -> str:
            return json.dumps(self.turns.pop(0) if len(self.turns) > 1 else self.turns[0])

    outcome = Agent(Model(), controller, infos).run("Preview doc")
    assert outcome.state.value == "completed"
    assert env.desktop.published is True
