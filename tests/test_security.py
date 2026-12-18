"""Regression tests for holes found in the security review."""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from typer.testing import CliRunner

from navya.audit import AuditLogger, verify_chain
from navya.cli import app
from navya.controller import CancellationToken, TaskController
from navya.planner import PlanningError
from navya.planners.model import CloudPlanner
from navya.planners.rules import RulePlanner
from navya.schemas import AuditEvent, TaskPlan, TaskState, ToolCall
from navya.tools.browser import BrowserAccessError, BrowserReadArguments, BrowserService
from navya.tools.desktop import DesktopAccessError, escape_keys

from .conftest import definition
from .test_browser import FakePlaywright, FakePlaywrightManager
from .test_desktop import FakeBackend, make_service


def test_typed_text_cannot_become_hotkeys() -> None:
    assert escape_keys("^a{DEL}") == "{^}a{{}DEL{}}"
    assert escape_keys("100% (a+b)~") == "100{%} {(}a{+}b{)}{~}"


def test_browser_tab_titled_like_allowlisted_app_is_refused() -> None:
    service, backend = make_service(FakeBackend("Notepad tips - Google Chrome", "chrome.exe"))
    with pytest.raises(DesktopAccessError):
        service.inspect_window("Notepad")
    with pytest.raises(DesktopAccessError):
        service.click("Notepad", "Buy now")
    assert backend.calls == []


def browser(tmp_path: Path, addresses: list[str]) -> BrowserService:
    return BrowserService(
        tmp_path / "p",
        playwright_factory=lambda: FakePlaywrightManager(FakePlaywright()),
        resolver=lambda _host: addresses,
    )


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "0.0.0.0"]
)
def test_browser_refuses_private_network_targets(tmp_path: Path, address: str) -> None:
    with pytest.raises(BrowserAccessError, match="private"):
        browser(tmp_path, [address]).inspect(BrowserReadArguments(url="http://intranet.example/"))


def plan(name: str, goal: str, arguments: dict) -> TaskPlan:
    return TaskPlan(
        goal=goal,
        summary="s",
        steps=[ToolCall(name=name, arguments=arguments, expected_outcome="o")],
    )


def test_url_must_match_exactly_not_as_substring(runtime_factory) -> None:
    from dataclasses import replace

    settings, registry, policy, audit = runtime_factory()
    registry.register(replace(definition(), goal_bound_fields=("message",)))
    controller = TaskController(settings, registry, policy, audit)
    goal = "read https://example.com.attacker.net/page"

    bad = controller.run(plan("test.echo", goal, {"message": "https://example.com"}))
    good = controller.run(plan("test.echo", goal + ".", {"message": "https://example.com.attacker.net/page"}))

    assert bad.state is TaskState.FAILED
    assert good.state is TaskState.COMPLETED


def test_file_content_and_typed_text_are_not_written_to_audit(tmp_path: Path) -> None:
    audit = AuditLogger(tmp_path / "a.jsonl")
    audit.log(
        AuditEvent(
            task_id=uuid4(), tool_name="t", decision="d", outcome="o",
            arguments={"content": "PRIVATE-DIARY", "text": "PRIVATE-TYPED", "note": "key sk-abcdefghijklmnop1234"},
            message="password: hunter2 \x1b[31m",
        )
    )
    written = audit.path.read_text()
    for leaked in ("PRIVATE-DIARY", "PRIVATE-TYPED", "sk-abcdefghijklmnop1234", "hunter2", "\\u001b"):
        assert leaked not in written


def test_audit_chain_detects_tampering(tmp_path: Path) -> None:
    audit = AuditLogger(tmp_path / "a.jsonl")
    for name in ("one", "two", "three"):
        audit.log(AuditEvent(task_id=uuid4(), tool_name=name, decision="d", outcome="o", message="m"))
    assert verify_chain(audit.path) is None
    lines = audit.path.read_text().splitlines()
    audit.path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert verify_chain(audit.path) == 2


def test_cloud_endpoint_must_be_https() -> None:
    env = {
        "NAVYA_CLOUD_ENABLED": "1", "NAVYA_CLOUD_API_KEY": "k", "NAVYA_CLOUD_MODEL": "m",
        "NAVYA_CLOUD_URL": "http://api.example.com/v1/messages",
    }
    with pytest.raises(PlanningError, match="HTTPS"):
        CloudPlanner.from_env([], env=env)


def test_stop_file_cancels_token(tmp_path: Path) -> None:
    stop = tmp_path / "STOP"
    token = CancellationToken(stop_file=stop)
    assert not token.cancelled
    stop.write_text("")
    assert token.cancelled


def test_cancel_interrupts_a_running_tool(runtime_factory) -> None:
    import threading
    import time

    settings, registry, policy, audit = runtime_factory(timeout=5.0)
    registry.register(definition(handler=lambda _a: time.sleep(1.0) or {}))
    token = CancellationToken()
    threading.Timer(0.1, token.cancel).start()
    start = time.monotonic()
    result = TaskController(settings, registry, policy, audit).run(
        plan("test.echo", "g", {"message": "m"}), token
    )
    assert result.state is TaskState.CANCELLED
    assert time.monotonic() - start < 0.8


def test_stop_command_creates_stop_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    assert runner.invoke(app, ["stop"]).exit_code == 0
    assert (tmp_path / "data" / "STOP").exists()
    # a stale stop request must not block the next task
    assert runner.invoke(app, ["call", "system.time"]).exit_code == 0
    assert os.path.exists(tmp_path / "data" / "audit.jsonl")


@pytest.mark.parametrize(
    "goal, tool",
    [
        ("Create a file named t.txt with text: remember to delete old logs", "workspace.create_text_file"),
        ("Read https://example.com/download page", "browser.read_page"),
    ],
)
def test_refusal_ignores_words_inside_content_and_urls(goal: str, tool: str) -> None:
    assert [s.name for s in RulePlanner().plan(goal).steps] == [tool]


def test_log_verify_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    runner.invoke(app, ["call", "system.time"])
    assert "intact" in runner.invoke(app, ["log", "--verify"]).stdout
    path = tmp_path / "data" / "audit.jsonl"
    event = json.loads(path.read_text().splitlines()[0])
    event["tool_name"] = "edited"
    path.write_text(json.dumps(event) + "\n")
    assert runner.invoke(app, ["log", "--verify"]).exit_code != 0


def test_audit_scrubs_provider_tokens_and_basic_auth(tmp_path: Path) -> None:
    audit = AuditLogger(tmp_path / "a.jsonl")
    audit.log(
        AuditEvent(
            task_id=uuid4(),
            tool_name="t",
            decision="d",
            outcome="o",
            arguments={
                "nvapi_key": "nvapi-secret-value",
                "note": (
                    "nvapi-abcdefghijklmnopqrstuvwxyz012345 "
                    "AIzaSyD1234567890abcdefghijklmnop "
                    "xoxb-1234567890-abcdef "
                    "Basic dXNlcjpwYXNz"
                ),
            },
            message="auth Basic dXNlcjpwYXNz nvapi-abcdefghijklmnopqrstuvwxyz012345",
        )
    )
    written = audit.path.read_text()
    for leaked in (
        "nvapi-secret-value",
        "nvapi-abcdefghijklmnopqrstuvwxyz012345",
        "AIzaSyD1234567890abcdefghijklmnop",
        "xoxb-1234567890-abcdef",
        "dXNlcjpwYXNz",
    ):
        assert leaked not in written


def test_browser_refuses_dns_rebinding_response_server_addr(tmp_path: Path) -> None:
    from .test_browser import FakePage

    class ReboundResponse:
        def server_addr(self) -> dict[str, object]:
            return {"ipAddress": "127.0.0.1", "port": 80}

    class RebindingPage(FakePage):
        def goto(self, url: str, wait_until: str):
            super().goto(url, wait_until)
            return ReboundResponse()

    fake = FakePlaywright()
    fake.chromium.context.page = RebindingPage()
    service = BrowserService(
        tmp_path / "p",
        playwright_factory=lambda: FakePlaywrightManager(fake),
        resolver=lambda _host: ["93.184.216.34"],
    )
    with pytest.raises(BrowserAccessError, match="private"):
        service.inspect(BrowserReadArguments(url="https://rebind.example/"))


def test_browser_refuses_dns_rebinding_subresource_response(tmp_path: Path) -> None:
    from .test_browser import FakePage

    class SubresourceReboundResponse:
        def server_addr(self) -> dict[str, object]:
            return {"ipAddress": "169.254.169.254", "port": 80}

    class SubresourcePage(FakePage):
        def __init__(self) -> None:
            super().__init__()
            self._handlers: dict[str, object] = {}

        def on(self, event: str, handler: object) -> None:
            self._handlers[event] = handler

        def goto(self, url: str, wait_until: str) -> None:
            super().goto(url, wait_until)
            handler = self._handlers.get("response")
            if callable(handler):
                handler(SubresourceReboundResponse())

    fake = FakePlaywright()
    fake.chromium.context.page = SubresourcePage()
    service = BrowserService(
        tmp_path / "p",
        playwright_factory=lambda: FakePlaywrightManager(fake),
        resolver=lambda _host: ["93.184.216.34"],
    )
    with pytest.raises(BrowserAccessError, match="private"):
        service.inspect(BrowserReadArguments(url="https://rebind-sub.example/"))
