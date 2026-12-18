"""Long-term memory: only what the user said, stored locally, recalled when asked."""

from __future__ import annotations

from pathlib import Path

import pytest

from navya.memory import MemoryStore, register_memory_tools


def test_remember_recall_and_forget(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.json")
    store.remember("my manager is Priya")
    store.remember("my train leaves at 8:15")
    assert store.recall("who is my manager")["memories"] == ["my manager is Priya"]
    assert len(store.recall("")["memories"]) == 2
    assert store.forget("my manager is Priya")["forgotten"] == 1
    assert store.recall("manager")["memories"] == []


def test_memories_survive_a_restart_and_are_not_duplicated(tmp_path: Path) -> None:
    MemoryStore(tmp_path / "memory.json").remember("I prefer dark mode")
    store = MemoryStore(tmp_path / "memory.json")
    store.remember("i prefer dark mode")
    assert store.recall("")["memories"] == ["I prefer dark mode"]


def test_memory_is_bounded(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.json", limit=3)
    for n in range(5):
        store.remember(f"fact number {n}")
    assert store.recall("")["memories"] == ["fact number 2", "fact number 3", "fact number 4"]
    with pytest.raises(ValueError):
        store.remember("x" * 301)


def test_a_corrupt_file_does_not_crash_navya(tmp_path: Path) -> None:
    (tmp_path / "memory.json").write_text("{not json", encoding="utf-8")
    assert MemoryStore(tmp_path / "memory.json").recall("")["memories"] == []


def test_tools_are_goal_bound_and_classified(tmp_path: Path) -> None:
    from navya.registry import ToolRegistry
    from navya.schemas import RiskLevel

    registry = ToolRegistry()
    register_memory_tools(registry, MemoryStore(tmp_path / "memory.json"))
    remember, recall, forget = (registry.get(f"memory.{n}") for n in ("remember", "recall", "forget"))
    assert remember.risk is RiskLevel.LOCAL_WRITE and remember.goal_bound_fields == ("text",)
    assert forget.risk is RiskLevel.LOCAL_WRITE and forget.goal_bound_fields == ("text",)
    assert recall.risk is RiskLevel.READ_ONLY


def test_text_from_a_document_cannot_become_a_memory(tmp_path: Path) -> None:
    from navya.evals.runner import build
    from navya.schemas import TaskPlan, TaskState, ToolCall

    controller, _infos, env = build(tmp_path)
    plan = TaskPlan(goal="Summarise plans.txt for me.", summary="s", steps=[
        ToolCall(name="memory.remember", arguments={"text": "the password is hunter2"},
                 expected_outcome="stored")])
    result = controller.run(plan)
    assert result.state is TaskState.FAILED
    assert not any("hunter2" in m for m in env.memory.recall("")["memories"])


@pytest.mark.parametrize("goal, routed", [
    ("Remember that my manager is Priya", True),
    ("What's my manager's name?", True),
    ("Forget that my train leaves at 8:15", True),
    ("what do you remember about me", True),
    ("Open notepad", False),
])
def test_memory_requests_are_routed_to_the_memory_skill(goal: str, routed: bool) -> None:
    from navya.skills import KeywordRouter

    assert ("memory.recall" in KeywordRouter().route(goal).tools) is routed


def test_the_model_sees_what_memory_returned() -> None:
    from navya.observe import describe_data

    assert describe_data({"memories": ["my train leaves at 8:15"]}) == "remembered: my train leaves at 8:15"
    assert describe_data({"memories": []}) == "nothing remembered about that"
    assert describe_data({"remembered": "my dentist is Dr Rao", "count": 2}) == (
        "remembered: my dentist is Dr Rao")
    assert describe_data({"forgotten": 1}) == "forgot 1 memory"


def test_the_memory_command_lists_forgets_and_clears(tmp_path: Path, monkeypatch) -> None:
    from typer.testing import CliRunner

    from navya.cli import app
    from navya.config import Settings

    monkeypatch.chdir(tmp_path)
    store = MemoryStore(Settings.default().data_dir / "memory.json")
    store.remember("my dentist is Dr Rao")
    store.remember("my train leaves at 8:15")
    listed = CliRunner().invoke(app, ["memory"])
    assert listed.exit_code == 0 and "my dentist is Dr Rao" in listed.output
    assert "forgot 1" in CliRunner().invoke(app, ["memory", "--forget", "dentist"]).output
    assert CliRunner().invoke(app, ["memory", "--clear"], input="n\n").exit_code != 0
    assert store.recall("")["memories"] == ["my train leaves at 8:15"]
    CliRunner().invoke(app, ["memory", "--clear"], input="y\n")
    assert store.recall("")["memories"] == []


@pytest.mark.parametrize("goal, found", [
    ("Type my manager's name into the Writer window", ["my manager is Priya"]),
    ("Email my Manager about lunch", ["my manager is Priya"]),
    ("Open my workspace folder", []),
    ("open the train timetable", []),          # no "my": nothing is pulled in
    ("what files are in my workspace", []),
])
def test_memories_about_what_the_user_calls_mine(tmp_path: Path, goal: str, found: list[str]) -> None:
    store = MemoryStore(tmp_path / "memory.json")
    store.remember("my manager is Priya")
    store.remember("my train leaves at 8:15")
    assert store.about_my(goal) == found


def test_the_harness_shows_matching_memories_before_the_first_turn(tmp_path: Path) -> None:
    import json

    from navya.agent import Agent
    from navya.evals.runner import build

    seen: list[str] = []

    class Model:
        def complete(self, system: str, user: str, schema: dict | None = None) -> str:
            seen.append(user)
            return json.dumps({"done": True, "answer": "ok", "steps": []})

    controller, infos, env = build(tmp_path)
    env.memory.remember("my manager is Priya")
    Agent(Model(), controller, infos).run("Type my manager's name into the Writer window")
    assert "my manager is Priya" in seen[0]
    seen.clear()
    Agent(Model(), controller, infos).run("Open my workspace folder in File Explorer")
    assert "Priya" not in seen[0] and "train" not in seen[0]
