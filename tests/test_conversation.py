from __future__ import annotations

from uuid import uuid4

import pytest

from navya.approvals import ApprovalRequest
from navya.conversation import Conversation, is_echo, spoken_summary, voice_approver
from navya.voice import VoiceError


class Speaker:
    def __init__(self, active_for: int = 0) -> None:
        self.polls_left = active_for
        self.stopped = False

    @property
    def active(self) -> bool:
        if self.stopped:
            return False
        self.polls_left -= 1
        return self.polls_left >= 0

    def stop(self) -> None:
        self.stopped = True


def scripted(*heard):
    items = list(heard)

    def listen() -> str:
        if not items:
            raise VoiceError("Nothing was heard.")
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return listen


def test_conversation_listens_answers_and_listens_again() -> None:
    said: list[str] = []
    convo = Conversation(scripted("what time is it", "and the date", "stop listening"),
                        speak=lambda t: said.append(t) or Speaker(),
                        respond=lambda heard: f"answer to {heard}")
    transcript = convo.run()
    assert transcript == [("what time is it", "answer to what time is it"),
                          ("and the date", "answer to and the date")]
    assert said[-1].lower().startswith("okay")


def test_two_silences_end_the_conversation() -> None:
    convo = Conversation(scripted(VoiceError("x"), VoiceError("x"), "never reached"),
                        speak=lambda t: Speaker(), respond=lambda h: h)
    assert convo.run() == []


def test_speaking_over_navya_interrupts_it() -> None:
    speakers: list[Speaker] = []

    def speak(text: str) -> Speaker:
        speakers.append(Speaker(active_for=5))
        return speakers[-1]

    convo = Conversation(scripted("tell me a long story", "actually stop that", "goodbye"),
                        speak=speak, respond=lambda h: "once upon a time there was a very long story")
    transcript = convo.run()
    assert speakers[0].stopped
    assert [h for h, _ in transcript] == ["tell me a long story", "actually stop that"]


def test_navyas_own_voice_is_not_mistaken_for_the_user() -> None:
    speakers: list[Speaker] = []

    def speak(text: str) -> Speaker:  # still talking for exactly one check
        speakers.append(Speaker(active_for=1))
        return speakers[-1]

    reply = "the current time is ten past four"
    convo = Conversation(scripted("what time is it", "current time is ten past", "goodbye"),
                        speak=speak, respond=lambda h: reply)
    transcript = convo.run()
    assert not speakers[0].stopped
    assert len(transcript) == 1


@pytest.mark.parametrize(
    "heard, said, echo",
    [
        ("current time is ten past", "The current time is ten past four.", True),
        ("open the calculator please", "The current time is ten past four.", False),
        ("", "anything", True),
    ],
)
def test_is_echo(heard: str, said: str, echo: bool) -> None:
    assert is_echo(heard, said) is echo


def request(tool: str, target: str, risk: str, steps: tuple[str, ...] = ()) -> ApprovalRequest:
    return ApprovalRequest(uuid4(), tool, target, tool, f"Does it (risk: {risk})", 0.0, "n", steps)


@pytest.mark.parametrize(
    "heard, risk, approved",
    [
        ("yes", "interactive", True),
        ("yeah go ahead", "interactive", True),
        ("no", "interactive", False),
        ("maybe later", "interactive", False),
        ("yes", "external_side_effect", False),      # sending needs the exact phrase
        ("send it", "external_side_effect", True),
        ("yes send it", "external_side_effect", True),
        ("don't send it", "external_side_effect", False),
    ],
)
def test_voice_approvals_default_to_no(heard: str, risk: str, approved: bool) -> None:
    said: list[str] = []
    approve = voice_approver(listen=lambda: heard, speak=lambda t: said.append(t) or Speaker())
    assert approve(request("messaging.whatsapp_to_self", '{"text": "hi"}', risk)) is approved
    assert said and ("send it" in said[0].lower()) == (risk == "external_side_effect")


def test_voice_approval_hears_nothing_means_no() -> None:
    approve = voice_approver(listen=scripted(VoiceError("x")), speak=lambda t: Speaker())
    assert approve(request("desktop.click", "{}", "interactive")) is False


def test_voice_approval_accepts_short_yes_on_first_listen() -> None:
    calls = 0

    def listen() -> str:
        nonlocal calls
        calls += 1
        return "yes" if calls == 1 else "never reached"

    approve = voice_approver(listen=listen, speak=lambda t: Speaker())
    assert approve(request("desktop.click", "{}", "interactive")) is True
    assert calls == 1


def test_spoken_summary_is_short_and_readable() -> None:
    batch = request("3 steps", '[{"tool": "desktop.open_app", "arguments": {"app": "clock"}}, '
                    '{"tool": "desktop.click", "arguments": {"control_name": "Start"}}]',
                    "interactive", ("desktop.open_app", "desktop.click"))
    text = spoken_summary(batch)
    assert "open app clock" in text.lower() and "click start" in text.lower()
    assert "{" not in text


def test_speak_returns_a_handle_that_can_stop() -> None:
    import subprocess

    from navya.speech import speak

    class Proc:
        def __init__(self, *a, **k) -> None:
            self.stdin = self
            self.killed = False

        def write(self, _t: str) -> None: ...
        def close(self) -> None: ...
        def poll(self):
            return None if not self.killed else 0

        def terminate(self) -> None:
            self.killed = True

    handle = speak("hello", popen=Proc)
    assert handle is not None and handle.active
    handle.stop()
    assert not handle.active
    assert speak("   ", popen=Proc) is None
    assert subprocess  # keep import used


def test_talk_command_holds_a_spoken_conversation(tmp_path, monkeypatch) -> None:
    import json as _json

    from typer.testing import CliRunner

    from navya import cli

    monkeypatch.chdir(tmp_path)
    said: list[str] = []
    monkeypatch.setattr("navya.voice.listen_once", scripted("what time is it", "goodbye"))
    monkeypatch.setattr("navya.speech.speak", lambda t, **_k: said.append(t) or Speaker())

    class Model:
        def complete(self, system, user, schema=None):
            return _json.dumps({"done": True, "answer": "It is noon.", "steps": []})

    monkeypatch.setattr(cli, "make_model", lambda _k, _t: Model())
    result = CliRunner().invoke(cli.app, ["talk"])
    assert result.exit_code == 0
    assert "You: what time is it" in result.stdout and "Navya: It is noon." in result.stdout
    assert said[0] == "It is noon." and said[-1].startswith("Okay")


def test_talk_live_asks_approvals_by_voice(tmp_path, monkeypatch) -> None:
    from typer.testing import CliRunner

    from navya import cli

    monkeypatch.chdir(tmp_path)
    used: list[str] = []
    monkeypatch.setattr("navya.voice.listen_once", scripted("goodbye"))
    monkeypatch.setattr("navya.speech.speak", lambda t, **_k: Speaker())
    monkeypatch.setattr("navya.conversation.voice_approver",
                        lambda listen, speak: used.append("voice") or (lambda r: False))
    monkeypatch.setattr(cli, "make_model", lambda _k, _t: object())
    result = CliRunner().invoke(cli.app, ["talk", "--live"], input="LIVE\n")
    assert result.exit_code == 0 and used == ["voice"]


@pytest.mark.parametrize(
    "heard, approved",
    [
        (["say send it to confirm", "no"], False),           # Navya's own prompt echoed, then the user
        (["say send it to confirm", "send it"], True),
        (["this sends something outside your computer say send it to confirm"], False),
        (["send it"], True),
        (["yes send it"], True),
    ],
)
def test_navyas_own_prompt_can_never_approve_a_send(heard: list[str], approved: bool) -> None:
    approve = voice_approver(listen=scripted(*heard), speak=lambda t: Speaker())
    assert approve(request("messaging.whatsapp_to_self", '{"text": "hi"}', "external_side_effect")) is approved


def test_spoken_approvals_name_the_window_and_read_key_lists_naturally() -> None:
    target = '{"window_title": "Untitled - Writer", "keys": ["Ctrl+A", "Delete"]}'
    said = spoken_summary(request("desktop.press_keys", target, "interactive"))
    assert said == "Navya wants to press keys Ctrl+A then Delete in Untitled - Writer."


def test_spoken_batches_name_each_window() -> None:
    target = ('[{"tool": "desktop.click", "arguments": {"window_title": "Calculator", '
              '"control_name": "Equals"}}, {"tool": "desktop.scroll", "arguments": '
              '{"window_title": "Shop", "direction": "down", "amount": 3}}]')
    said = spoken_summary(request("batch", target, "interactive"))
    assert said == ("Navya wants to run 2 steps: click Equals in Calculator, "
                    "scroll down 3 in Shop.")


def test_describe_step_is_shared_by_voice_and_the_dialog() -> None:
    from navya.conversation import describe_step

    assert describe_step("desktop.scroll", {"window_title": "Shop", "direction": "down",
                                            "amount": 3}) == "scroll down 3 in Shop"
