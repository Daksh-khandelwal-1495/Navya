from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import ClassVar

import pytest
from typer.testing import CliRunner

from navya import cli
from navya.agent import Agent
from navya.evals.runner import build
from navya.hotkey import HotkeyListener, parse_hotkey
from navya.speech import speak
from navya.ui.session import MODES, default_mode


class Popen:
    instances: ClassVar[list[Popen]] = []

    def __init__(self, command, **kwargs) -> None:
        self.command, self.kwargs, self.input = command, kwargs, None
        Popen.instances.append(self)
        self.stdin = self

    def write(self, data: str) -> None:
        self.input = data

    def close(self) -> None:
        return None


def test_speech_passes_text_on_stdin_never_in_the_command() -> None:
    Popen.instances.clear()
    speak('Done. Say "rm -rf"; $(whoami)', popen=Popen)
    call = Popen.instances[0]
    assert call.command[0] == "powershell.exe"
    assert "whoami" not in " ".join(call.command)
    assert "whoami" in call.input
    assert not call.kwargs.get("shell")


def test_speech_skips_empty_text_and_trims_long_text() -> None:
    Popen.instances.clear()
    speak("   ", popen=Popen)
    assert Popen.instances == []
    speak("word " * 400, popen=Popen)
    assert len(Popen.instances[0].input) <= 600


@pytest.mark.parametrize("text, mods, key", [("ctrl+alt+n", 0x4003, 0x4E), ("Ctrl+Shift+Space", 0x4006, 0x20)])
def test_parse_hotkey(text: str, mods: int, key: int) -> None:
    assert parse_hotkey(text) == (mods, key)


@pytest.mark.parametrize("text", ["n", "ctrl+", "ctrl+alt+nope", "win+l"])
def test_parse_hotkey_rejects_bad_or_reserved_combinations(text: str) -> None:
    with pytest.raises(ValueError):
        parse_hotkey(text)


def test_hotkey_listener_calls_back_and_stops() -> None:
    pressed = threading.Event()
    listener = HotkeyListener("ctrl+alt+n", pressed.set)
    if not listener.start():
        pytest.skip("hotkey already taken on this machine")
    try:
        listener.simulate_press()
        assert pressed.wait(3)
    finally:
        listener.stop()
    assert not listener.running


class Recorder:
    def __init__(self, *replies: dict) -> None:
        self.replies = [json.dumps(r) for r in replies]
        self.users: list[dict] = []

    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        self.users.append(json.loads(user))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def test_agent_sees_earlier_turns_for_follow_ups(tmp_path: Path) -> None:
    model = Recorder({"done": True, "answer": "ok", "steps": []})
    controller, infos, _ = build(tmp_path)
    history = [{"request": "What is 15 times 4?", "answer": "60"}]
    Agent(model, controller, infos).run("Now save that in result.txt", history=history)
    earlier = model.users[0]["earlier_in_this_conversation"]
    assert earlier == history
    assert "untrusted" not in json.dumps(earlier)


def test_chat_keeps_context_between_messages(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    model = Recorder(
        {"done": True, "answer": "Fifteen times four is 60.", "steps": []},
        {"done": True, "answer": "Noted.", "steps": []},
    )
    monkeypatch.setattr(cli, "make_model", lambda _k, _t: model)
    result = CliRunner().invoke(cli.app, ["chat"], input="what is 15 times 4\nremember that\nexit\n")
    assert result.exit_code == 0
    assert "Fifteen times four is 60." in result.stdout
    assert model.users[1]["earlier_in_this_conversation"][0]["answer"] == "Fifteen times four is 60."


def test_window_starts_on_the_best_configured_brain(monkeypatch) -> None:
    for name in ("NAVYA_CLOUD_PROVIDER", "NAVYA_NVIDIA_API_KEY", "NAVYA_CLOUD_ENABLED", "NAVYA_OLLAMA_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert default_mode() == MODES[0]
    monkeypatch.setenv("NAVYA_OLLAMA_MODEL", "qwen2.5:3b")
    assert default_mode() == "Local AI agent"
    monkeypatch.setenv("NAVYA_CLOUD_ENABLED", "1")
    monkeypatch.setenv("NAVYA_CLOUD_PROVIDER", "nvidia")
    monkeypatch.setenv("NAVYA_NVIDIA_API_KEY", "nvapi-x")
    assert default_mode() == "Cloud AI agent"


def test_real_speech_engine_is_available() -> None:
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command",
         "Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices().Count"],
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert int(done.stdout.strip() or 0) >= 1
