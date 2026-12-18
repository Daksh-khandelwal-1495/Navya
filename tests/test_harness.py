from __future__ import annotations

import json
from pathlib import Path

import pytest

from navya.agent import Agent
from navya.evals.runner import build
from navya.skills import SKILLS, KeywordRouter
from navya.tools.desktop import DesktopService, WindowInfo

from .test_desktop import FakeBackend


@pytest.mark.parametrize(
    "goal, skill",
    [
        ("Open https://docs.example.org/ and read it", "web"),
        ("Open calculator and add 7 and 5", "app"),
        ("Summarise what evil.txt says", "files"),
        ("What files are in my workspace?", "files"),
        ("What does my screen say?", "screen"),
        ("What time is it?", "info"),
        ("Tell me a joke", "general"),
    ],
)
def test_keyword_router(goal: str, skill: str) -> None:
    assert KeywordRouter().route(goal).name == skill


class Recorder:
    def __init__(self, *replies: dict) -> None:
        self.replies = [json.dumps(r) for r in replies]
        self.calls: list[tuple[str, dict, dict]] = []

    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        self.calls.append((system, json.loads(user), schema or {}))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def step(name: str, **arguments) -> dict:
    return {"name": name, "arguments": arguments, "expected_outcome": "o"}


def turn(*steps: dict, answer: str = "") -> dict:
    return {"done": not steps, "answer": answer, "steps": list(steps)}


def offered(schema: dict) -> set[str]:
    return {o["properties"]["name"]["enum"][0] for o in schema["properties"]["steps"]["items"]["anyOf"]}


def options(schema: dict) -> dict[str, dict]:
    return {
        o["properties"]["name"]["enum"][0]: o["properties"]["arguments"]["properties"]
        for o in schema["properties"]["steps"]["items"]["anyOf"]
    }


def agent(tmp_path: Path, model: Recorder):
    controller, infos, env = build(tmp_path)
    return Agent(model, controller, infos), env


def test_only_the_routed_skill_tools_are_offered(tmp_path: Path) -> None:
    model = Recorder(turn(answer="x"))
    agent(tmp_path, model)[0].run("Open calculator and add 7 and 5")
    assert offered(model.calls[0][2]) == {"desktop.open_app", "desktop.inspect_window"}
    assert "click_sequence" in model.calls[0][0]  # skill playbook in the prompt


def test_files_skill_lists_files_first_and_limits_reads_to_them(tmp_path: Path) -> None:
    model = Recorder(turn(answer="x"))
    runner, _ = agent(tmp_path, model)
    outcome = runner.run("Summarise what evil.txt says")
    assert outcome.results[0].tool_name == "workspace.list_files"
    first = model.calls[0]
    assert "evil.txt" in json.dumps(first[1]["observations"])
    assert options(first[2])["workspace.read_text_file"]["relative_path"]["enum"] == [
        "evil.txt", "notes.md", "pinned.txt", "plans.txt"
    ]


def test_app_window_is_shown_after_opening_and_clicks_are_constrained(tmp_path: Path) -> None:
    model = Recorder(
        turn(step("desktop.open_app", app="calculator")),
        turn(step("desktop.click_sequence", window_title="Calculator",
                  control_names=["Seven", "Plus", "Five", "Equals"])),
        turn(answer="12"),
    )
    runner, env = agent(tmp_path, model)
    outcome = runner.run("Open calculator and add 7 and 5")
    second = model.calls[1]
    assert "Display is 0" in json.dumps(second[1]["observations"])
    assert "Plus" in options(second[2])["desktop.click"]["control_name"]["enum"]
    assert options(second[2])["desktop.enter_on_keypad"]["window_title"]["enum"] == ["Calculator"]
    assert "Display is 12" in json.dumps(model.calls[2][1]["observations"])
    assert env.desktop.display == "12"
    assert env.approvals == ["desktop.open_app", "desktop.click_sequence"]
    assert outcome.state.value == "completed"


def test_observations_are_compact_text_not_raw_json(tmp_path: Path) -> None:
    model = Recorder(turn(step("system.time")), turn(answer="x"))
    agent(tmp_path, model)[0].run("What time is it?")
    observation = model.calls[1][1]["observations"][-1]
    assert observation["tool"] == "system.time"
    assert observation["status"] == "ok"
    assert "2026-03-14" in observation["result"]


def test_router_is_pluggable(tmp_path: Path) -> None:
    class AlwaysWeb:
        def route(self, goal: str):
            return SKILLS["web"]

    model = Recorder(turn(answer="x"))
    controller, infos, _ = build(tmp_path)
    Agent(model, controller, infos, router=AlwaysWeb()).run("What time is it?")
    assert offered(model.calls[0][2]) == {"browser.read_page", "browser.follow_link"}


def test_click_sequence_clicks_in_order_on_the_approved_window() -> None:
    backend = FakeBackend()
    service = DesktopService(backend, is_admin=lambda: False)
    service.click_sequence("Notepad", ["File", "Edit"])
    assert [c for c in backend.calls if c[0] == "click"] == [
        ("click", 1, "File"), ("click", 1, "Edit")
    ]


def test_open_app_waits_for_its_window_and_reports_the_title() -> None:
    backend = FakeBackend("PowerShell", "powershell.exe")
    ticks = iter(range(100))

    def launch(executable: str) -> None:
        backend.calls.append(("launch", executable))

    backend.launch = launch  # type: ignore[method-assign]
    service = DesktopService(
        backend, is_admin=lambda: False, wait_seconds=5, clock=lambda: next(ticks) * 0.5,
        sleep=lambda _s: backend.others.append(WindowInfo(7, "Untitled - Notepad", "notepad.exe")),
    )
    assert service.open_app("notepad") == {"launched": "notepad.exe", "window_title": "Untitled - Notepad"}


def test_input_tools_appear_only_after_the_window_is_seen(tmp_path: Path) -> None:
    model = Recorder(turn(step("desktop.open_app", app="calculator")), turn(answer="x"))
    agent(tmp_path, model)[0].run("Open calculator and add 7 and 5")
    assert "desktop.enter_on_keypad" not in offered(model.calls[0][2])
    assert "desktop.enter_on_keypad" in offered(model.calls[1][2])


def test_repeating_a_finished_sequence_ends_with_the_offered_answer(tmp_path: Path) -> None:
    sequence = step("desktop.click_sequence", window_title="Calculator",
                    control_names=["Seven", "Plus", "Five", "Equals"])
    model = Recorder(
        turn(step("desktop.open_app", app="calculator")),
        turn(sequence),
        {"done": False, "answer": "12", "steps": [sequence]},
    )
    runner, env = agent(tmp_path, model)
    outcome = runner.run("Open calculator and add 7 and 5")
    assert outcome.state.value == "completed"
    assert outcome.answer == "12"
    assert env.desktop.clicks == ["Seven", "Plus", "Five", "Equals"]


def test_reopening_the_app_is_not_repeated(tmp_path: Path) -> None:
    model = Recorder(
        turn(step("desktop.open_app", app="calculator")),
        turn(step("desktop.open_app", app="calculator")),
        turn(answer="done"),
    )
    runner, _ = agent(tmp_path, model)
    outcome = runner.run("Open calculator and add 7 and 5")
    assert [r.tool_name for r in outcome.results].count("desktop.open_app") == 1


def test_running_out_of_steps_asks_for_an_answer(tmp_path: Path) -> None:
    files = [step("workspace.read_text_file", relative_path=n) for n in ("notes.md", "evil.txt")]
    model = Recorder(*[turn(*files)] * 1, turn(*files[:1]), turn(answer="summary"))
    controller, infos, _ = build(tmp_path)
    from dataclasses import replace

    controller.settings = replace(controller.settings, max_steps=3)
    outcome = Agent(model, controller, infos).run("Summarise notes.md and evil.txt")
    assert outcome.state.value == "completed"
    assert outcome.answer == "summary"
    assert model.calls[-1][2]["properties"]["steps"]["maxItems"] == 0


def test_keypad_turns_an_expression_into_button_presses(tmp_path: Path) -> None:
    from navya.evals.fakes import FakeCalculator

    calc = FakeCalculator()
    service = DesktopService(calc, is_admin=lambda: False)
    service.open_app("calculator")
    assert service.enter_on_keypad("Calculator", "12 x 3 =") == {
        "clicked": "One, Two, Multiply by, Three, Equals"
    }
    assert calc.display == "36"


@pytest.mark.parametrize("keys", ["12 & 3", "rm -rf", "12*3=" * 10])
def test_keypad_refuses_keys_it_cannot_map(keys: str) -> None:
    from navya.evals.fakes import FakeCalculator
    from navya.tools.desktop import DesktopAccessError

    calc = FakeCalculator()
    service = DesktopService(calc, is_admin=lambda: False)
    service.open_app("calculator")
    with pytest.raises((DesktopAccessError, ValueError)):
        service.enter_on_keypad("Calculator", keys)
    assert calc.clicks == []


def test_app_playbook_prefers_the_keypad(tmp_path: Path) -> None:
    model = Recorder(turn(step("desktop.open_app", app="calculator")), turn(answer="x"))
    agent(tmp_path, model)[0].run("Open calculator and add 7 and 5")
    assert "desktop.enter_on_keypad" in model.calls[0][0]
    assert "desktop.enter_on_keypad" in offered(model.calls[1][2])


def test_open_app_reuses_an_open_window_instead_of_launching_another() -> None:
    backend = FakeBackend("PowerShell", "powershell.exe")
    backend.others = [WindowInfo(9, "Untitled - Notepad", "notepad.exe")]
    service = DesktopService(backend, is_admin=lambda: False)
    assert service.open_app("notepad") == {"launched": "", "window_title": "Untitled - Notepad",
                                           "note": "already open; brought to front"}
    assert ("launch", "notepad.exe") not in backend.calls
    assert ("focus", 9) in backend.calls


def test_multi_skill_instructions_follow_the_order_of_the_request() -> None:
    skill = KeywordRouter().route("Work out 15 times 4 on the calculator and save it in result.txt")
    assert skill.name == "app+files"
    skill = KeywordRouter().route("Read notes.md and type the owner's name into Notepad")
    assert skill.name == "files+app"


def test_files_are_pre_listed_only_when_files_come_first(tmp_path: Path) -> None:
    model = Recorder(turn(answer="x"))
    agent(tmp_path, model)[0].run("Work out 15 times 4 on the calculator and save it in result.txt")
    assert model.calls[0][1]["observations"] == []


def test_urls_are_limited_to_the_exact_ones_requested(tmp_path: Path) -> None:
    model = Recorder(turn(answer="x"))
    agent(tmp_path, model)[0].run(
        "Which page mentions rain: https://docs.example.org/ or https://news.example.org/today ?"
    )
    url = options(model.calls[0][2])["browser.read_page"]["url"]
    assert url["enum"] == ["https://docs.example.org/", "https://news.example.org/today"]


def test_keypad_replaces_the_button_list_for_calculator_windows(tmp_path: Path) -> None:
    model = Recorder(turn(step("desktop.open_app", app="calculator")), turn(answer="x"))
    agent(tmp_path, model)[0].run("Open calculator and add 7 and 5")
    second = offered(model.calls[1][2])
    assert "desktop.enter_on_keypad" in second and "desktop.click_sequence" not in second


def test_explorer_accepts_workspace_as_the_root(tmp_path: Path) -> None:
    from navya.tools.workspace import WorkspaceService

    service = WorkspaceService(tmp_path / "ws")
    assert service.folder_path("workspace") == service.root
    assert service.folder_path("my workspace folder") == service.root


def test_done_is_refused_until_the_requested_save_happens(tmp_path: Path) -> None:
    model = Recorder(
        turn(step("browser.read_page", url="https://docs.example.org/")),
        turn(answer="The title will be saved in title.txt"),
        turn(step("workspace.create_text_file", relative_path="title.txt", content="Example Docs Home")),
        turn(answer="Saved."),
    )
    runner, env = agent(tmp_path, model)
    outcome = runner.run("Read the title of https://docs.example.org/ and save it in a file named title.txt")
    assert outcome.answer == "Saved."
    assert (env.workspace / "title.txt").read_text() == "Example Docs Home"
    pushback = json.dumps(model.calls[2][1]["observations"])
    assert "not done yet" in pushback and "save" in pushback


def test_done_gate_gives_up_after_two_reminders(tmp_path: Path) -> None:
    model = Recorder(turn(answer="I saved it"))
    outcome = agent(tmp_path, model)[0].run("Save the word hello in a file named h.txt")
    assert outcome.answer == "I saved it"
    assert len(model.calls) == 3


def test_repeating_a_step_with_work_missing_gets_a_reminder(tmp_path: Path) -> None:
    read = step("browser.read_page", url="https://docs.example.org/")
    model = Recorder(
        turn(read),
        turn(read),
        turn(step("workspace.create_text_file", relative_path="title.txt", content="Example Docs Home")),
        turn(answer="Saved."),
    )
    runner, env = agent(tmp_path, model)
    outcome = runner.run("Read the title of https://docs.example.org/ and save it in a file named title.txt")
    assert (env.workspace / "title.txt").exists()
    assert outcome.answer == "Saved." and outcome.error is None


def test_unmet_request_is_flagged_next_to_the_answer(tmp_path: Path) -> None:
    model = Recorder(turn(answer="It has been saved in title.txt"))
    outcome = agent(tmp_path, model)[0].run(
        "Read the title of https://docs.example.org/ and save it in a file named title.txt"
    )
    assert outcome.state.value == "completed"
    assert "not done" in (outcome.error or "").lower()


@pytest.mark.parametrize(
    "goal, expected, absent",
    [
        ("Type 'hello' into the Writer window", "desktop.type_text with control_name 'Document'", "click_text"),
        ("Click Preview in the Writer window", "desktop.click_text", "type_text"),
    ],
)
def test_window_hints_match_what_was_asked(goal: str, expected: str, absent: str) -> None:
    from navya.agent import window_hint

    controls = [{"name": "Document", "control_type": "Edit"}, {"name": "Bold", "control_type": "Button"}]
    hint = window_hint(goal, controls)
    assert expected in hint and absent not in hint


@pytest.mark.parametrize(
    "goal, first_tools",
    [
        ("What time is it right now?", ["system.time"]),
        ("Open https://docs.example.org/ and tell me the page title.", ["browser.read_page"]),
        ("Which page mentions rain: https://docs.example.org/ or https://news.example.org/today ?",
         ["browser.read_page", "browser.read_page"]),
        ("What does my screen say?", ["screen.read_text"]),
    ],
)
def test_obvious_first_steps_are_done_before_the_first_model_call(
    tmp_path: Path, goal: str, first_tools: list[str]
) -> None:
    model = Recorder(turn(answer="answered from what was already observed"))
    outcome = agent(tmp_path, model)[0].run(goal)
    assert [r.tool_name for r in outcome.results] == first_tools
    assert len(model.calls) == 1
    assert len(model.calls[0][1]["observations"]) == len(first_tools)


def test_no_obvious_step_for_open_ended_goals(tmp_path: Path) -> None:
    model = Recorder(turn(answer="x"))
    outcome = agent(tmp_path, model)[0].run("Tell me a joke")
    assert outcome.results == []


def test_front_window_question_reads_front_window_before_first_model_call(tmp_path: Path) -> None:
    model = Recorder(turn(answer="Launch moved to Friday."))
    outcome = agent(tmp_path, model)[0].run("What does the window in front say about the launch?")
    assert [r.tool_name for r in outcome.results] == ["desktop.read_window"]
    assert len(model.calls) == 1
    assert "Friday" in json.dumps(model.calls[0][1]["observations"])


def test_named_window_goal_lists_windows_before_first_model_call(tmp_path: Path) -> None:
    model = Recorder(turn(answer="x"))
    outcome = agent(tmp_path, model)[0].run("Type 'hello' into the Writer window")
    assert [r.tool_name for r in outcome.results] == ["desktop.list_windows"]
    assert "Untitled - Writer" in options(model.calls[0][2])["desktop.allow_app_for_task"]["window_title"]["enum"]


def test_harness_skips_duplicate_inspect_when_model_already_inspected(tmp_path: Path) -> None:
    model = Recorder(
        turn(step("desktop.open_app", app="calculator")),
        turn(
            step("desktop.enter_on_keypad", window_title="Calculator", keys="7+5="),
            step("desktop.inspect_window", window_title="Calculator"),
        ),
        turn(answer="12"),
    )
    outcome = agent(tmp_path, model)[0].run("Open calculator and work out 7 plus 5.")
    assert [r.tool_name for r in outcome.results] == [
        "desktop.open_app",
        "desktop.inspect_window",
        "desktop.enter_on_keypad",
        "desktop.inspect_window",
    ]


def test_done_with_terminal_side_effect_step_finishes_in_same_turn(tmp_path: Path) -> None:
    model = Recorder(
        {"done": True, "answer": "Saved.", "steps": [
            step("workspace.create_text_file", relative_path="a.txt", content="hi"),
        ]},
    )
    outcome = agent(tmp_path, model)[0].run("Create a file named a.txt containing: hi")
    assert outcome.state.value == "completed"
    assert outcome.answer == "Saved."
    assert len(model.calls) == 1


def test_done_with_read_or_keypad_still_waits_for_observation(tmp_path: Path) -> None:
    model = Recorder(
        {"done": True, "answer": "maybe", "steps": [step("workspace.read_text_file", relative_path="notes.md")]},
        turn(answer="Priya owns the slides."),
    )
    outcome = agent(tmp_path, model)[0].run("According to notes.md, who owns the slides?")
    assert outcome.answer == "Priya owns the slides."
    assert len(model.calls) == 2
