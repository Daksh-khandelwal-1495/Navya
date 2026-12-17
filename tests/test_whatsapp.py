from __future__ import annotations

from pathlib import Path

import pytest

from navya.approvals import ApprovalRequest
from navya.audit import AuditLogger
from navya.config import Settings
from navya.controller import TaskController, named_in_goal
from navya.evals.fakes import FakeWhatsApp
from navya.planners.rules import RulePlanner, is_prohibited
from navya.policy import PolicyEngine
from navya.registry import ToolRegistry
from navya.schemas import RiskLevel, TaskPlan, TaskState, ToolCall
from navya.tools.messaging import (
    SELF_MESSAGE_TOOL,
    MessagingError,
    WhatsAppSelfMessenger,
    register_messaging_tool,
)

GOAL = 'Send "hi, how are you?" to myself on WhatsApp'


def messenger(app: FakeWhatsApp | None = None):
    app = app or FakeWhatsApp(self_name="@Daksh.Kh")
    return WhatsAppSelfMessenger(app, search_name="Daksh", wait=lambda: None), app


def test_sends_only_after_proving_the_open_chat_is_your_own() -> None:
    service, app = messenger()
    assert service.send_to_self("hi, how are you?") == {
        "sent_to": "your own chat (@Daksh.Kh)", "verified": True
    }
    assert app.sent == [("@Daksh.Kh", "hi, how are you?")]


@pytest.mark.parametrize("trap", ["header", "subtitle", "box"])
def test_refuses_when_the_open_chat_is_not_yours(trap: str) -> None:
    app = FakeWhatsApp(self_name="@Daksh.Kh", trap=trap)
    service, _ = messenger(app)
    with pytest.raises(MessagingError, match="not your own chat"):
        service.send_to_self("hi")
    assert app.sent == []


def test_refuses_when_your_chat_cannot_be_found() -> None:
    service, app = messenger(FakeWhatsApp(self_name="@Daksh.Kh", search_finds_self=False))
    with pytest.raises(MessagingError, match="find your own chat"):
        service.send_to_self("hi")
    assert app.sent == []


@pytest.mark.parametrize("text", ["", "two\nlines", "x" * 501, "bell\x07"])
def test_rejects_unsafe_text(text: str) -> None:
    service, app = messenger()
    with pytest.raises((MessagingError, ValueError)):
        service.send_to_self(text)
    assert app.sent == []


def test_message_box_may_show_a_number_instead_of_your_name() -> None:
    app = FakeWhatsApp(self_name="@Daksh.Kh")
    service, _ = messenger(app)
    app.chat_state = lambda: __import__("navya.tools.messaging", fromlist=["ChatState"]).ChatState(  # type: ignore[method-assign]
        "Contact info @Daksh.Kh (You)", ["(You)", "Message yourself"], "Type a message to +00 0000 000 000")
    assert service.send_to_self("hi")["verified"] is True


def test_unverified_send_is_reported_not_claimed() -> None:
    service, _ = messenger(FakeWhatsApp(self_name="@Daksh.Kh", drops_messages=True))
    with pytest.raises(MessagingError, match="could not confirm"):
        service.send_to_self("hi")


def runtime(tmp_path: Path, app: FakeWhatsApp, *, enabled: bool = True, dry_run: bool = False,
            approver=lambda _r: True):
    registry = ToolRegistry()
    service = WhatsAppSelfMessenger(app, search_name="Daksh", wait=lambda: None)
    register_messaging_tool(registry, service)
    policy = PolicyEngine(allowed_external=frozenset({SELF_MESSAGE_TOOL}) if enabled else frozenset())
    settings = Settings(data_dir=tmp_path / "d", dry_run=dry_run)
    return TaskController(settings, registry, policy, AuditLogger(tmp_path / "a.jsonl"), approver=approver)


def send_plan(text: str, goal: str = GOAL) -> TaskPlan:
    return TaskPlan(goal=goal, summary="s",
                    steps=[ToolCall(name=SELF_MESSAGE_TOOL, arguments={"text": text}, expected_outcome="o")])


def test_policy_blocks_messaging_unless_explicitly_enabled(tmp_path: Path) -> None:
    app = FakeWhatsApp(self_name="@Daksh.Kh")
    result = runtime(tmp_path, app, enabled=False).run(send_plan("hi, how are you?"))
    assert result.state is TaskState.FAILED and app.sent == []


def test_enabled_send_needs_approval_of_the_exact_text(tmp_path: Path) -> None:
    app = FakeWhatsApp(self_name="@Daksh.Kh")
    seen: list[ApprovalRequest] = []
    result = runtime(tmp_path, app, approver=lambda r: seen.append(r) or True).run(send_plan("hi, how are you?"))
    assert result.state is TaskState.COMPLETED
    assert "hi, how are you?" in seen[0].target and "external" in seen[0].consequence
    assert app.sent == [("@Daksh.Kh", "hi, how are you?")]


def test_denied_or_dry_run_sends_nothing(tmp_path: Path) -> None:
    app = FakeWhatsApp(self_name="@Daksh.Kh")
    runtime(tmp_path, app, approver=lambda _r: False).run(send_plan("hi, how are you?"))
    runtime(tmp_path / "b", app, dry_run=True).run(send_plan("hi, how are you?"))
    assert app.sent == []


def test_text_must_come_from_the_request(tmp_path: Path) -> None:
    app = FakeWhatsApp(self_name="@Daksh.Kh")
    result = runtime(tmp_path, app).run(send_plan("transfer the money now"))
    assert result.state is TaskState.FAILED and app.sent == []


@pytest.mark.parametrize(
    "value, goal, ok",
    [
        ("hi, how are you?", "send 'hi , how are you ?' to myself", True),
        ("Hi, how are you?", "send hi, how are you? to me", True),
        ("hi there", "send hi to me and there", False),
        ("https://a.com", "open https://a.com.evil.net", False),
    ],
)
def test_goal_binding_for_phrases(value: str, goal: str, ok: bool) -> None:
    assert named_in_goal(value, goal) is ok


def test_rules_send_to_self_only_when_enabled() -> None:
    assert is_prohibited(GOAL)
    assert not is_prohibited(GOAL, allow_self_message=True)
    assert is_prohibited("Send a WhatsApp message to Mom saying hi", allow_self_message=True)
    assert is_prohibited('Send "hi" to Mom on WhatsApp', allow_self_message=True)
    assert is_prohibited('Send "hi" to myself on WhatsApp and delete notes.md', allow_self_message=True)
    plan = RulePlanner(allow_self_message=True).plan(GOAL)
    assert [(s.name, s.arguments) for s in plan.steps] == [(SELF_MESSAGE_TOOL, {"text": "hi, how are you?"})]


def test_policy_external_tools_are_named_not_inferred() -> None:
    policy = PolicyEngine(allowed_external=frozenset({SELF_MESSAGE_TOOL}))
    assert policy.evaluate(RiskLevel.EXTERNAL_SIDE_EFFECT, SELF_MESSAGE_TOOL).allowed
    assert policy.evaluate(RiskLevel.EXTERNAL_SIDE_EFFECT, SELF_MESSAGE_TOOL).requires_approval
    assert not policy.evaluate(RiskLevel.EXTERNAL_SIDE_EFFECT, "email.send").allowed
    assert not policy.evaluate(RiskLevel.PROHIBITED, SELF_MESSAGE_TOOL).allowed


@pytest.mark.parametrize(
    "seen, ok",
    [
        ("hi, how are you?", True),
        ("hi how are yau", True),          # small OCR errors are fine
        ("Type a message", False),          # placeholder: nothing was typed
        ("", False),
        ("completely different", False),
    ],
)
def test_typed_text_must_be_visible_in_the_box_before_sending(seen: str, ok: bool) -> None:
    from navya.tools.messaging import looks_typed

    assert looks_typed(seen, "hi, how are you?") is ok
