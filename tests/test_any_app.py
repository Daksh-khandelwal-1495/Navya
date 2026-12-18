"""Phase 2: this/that, read any app, one-approval control of an app, click by visible text."""

from __future__ import annotations

import pytest

from navya.evals.fakes import FakeDesktop
from navya.registry import ToolRegistry
from navya.schemas import RiskLevel
from navya.tools.desktop import (
    DesktopAccessError,
    DesktopService,
    register_desktop_tools,
)


def desk() -> tuple[DesktopService, FakeDesktop]:
    backend = FakeDesktop(extra_apps=True)
    return DesktopService(backend, is_admin=lambda: False, wait_seconds=0), backend


def test_list_windows_hides_private_ones() -> None:
    service, _ = desk()
    titles = [w["title"] for w in service.list_windows()]
    assert "Untitled - Writer" in titles and "Command Prompt" in titles
    assert not any("1Password" in t for t in titles)


def test_read_any_window_but_never_a_private_one() -> None:
    service, _ = desk()
    data = service.read_window("")
    assert data["window_title"] == "Untitled - Writer"
    assert any("Friday" in c["name"] for c in data["controls"])
    assert service.read_window("Command Prompt")["process"] == "cmd.exe"
    with pytest.raises(DesktopAccessError, match="private"):
        service.read_window("1Password")


def test_pointer_context_explains_this_and_that() -> None:
    service, backend = desk()
    assert service.pointer_context() == {
        "under_pointer": {"name": "Bold", "control_type": "Button", "window_title": "Untitled - Writer"},
        "front_window": "Untitled - Writer",
    }
    backend.pointer = (600, "Master password")
    assert service.pointer_context()["under_pointer"] == {"private": True}


def test_apps_outside_the_allowlist_need_a_grant_first() -> None:
    service, backend = desk()
    with pytest.raises(DesktopAccessError):
        service.type_text("Untitled - Writer", "Document", "hello")
    assert service.grant_app("Untitled - Writer") == {"granted": "writer", "window_title": "Untitled - Writer"}
    service.type_text("Untitled - Writer", "Document", "hello")
    assert backend.writer_text == "hello"
    service.clear_grants()
    with pytest.raises(DesktopAccessError):
        service.type_text("Untitled - Writer", "Document", "again")


@pytest.mark.parametrize("title", ["Command Prompt", "Vault - 1Password", "Google Chrome", "Navya"])
def test_shells_private_windows_browsers_and_navya_itself_cannot_be_granted(title: str) -> None:
    service, _ = desk()
    with pytest.raises(DesktopAccessError):
        service.grant_app(title)


def test_store_apps_are_granted_by_their_exact_title() -> None:
    service, backend = desk()
    backend.add_window(900, "Sticky Notes", "ApplicationFrameHost.exe", [("Add note", "Button")])
    assert service.grant_app("Sticky Notes")["granted"] == "sticky notes"
    backend.focus(900)
    service.click("Sticky Notes", "Add note")


def test_click_by_visible_text_highlights_then_clicks() -> None:
    service, backend = desk()
    service.grant_app("Untitled - Writer")
    assert service.click_text("Untitled - Writer", "preview") == {"clicked_text": "Preview"}
    assert backend.highlighted and backend.published
    with pytest.raises(DesktopAccessError, match="No visible text"):
        service.click_text("Untitled - Writer", "Delete everything")


def test_click_text_needs_input_permission() -> None:
    service, backend = desk()
    with pytest.raises(DesktopAccessError):
        service.click_text("Untitled - Writer", "Preview")
    assert not backend.published


def test_new_tools_and_risks() -> None:
    service, _ = desk()
    registry = ToolRegistry()
    register_desktop_tools(registry, service)
    risks = {n: registry.get(n).risk for n in registry.names()}
    assert risks["desktop.list_windows"] is RiskLevel.READ_ONLY
    assert risks["desktop.read_window"] is RiskLevel.READ_ONLY
    assert risks["screen.pointer_context"] is RiskLevel.READ_ONLY
    assert risks["desktop.allow_app_for_task"] is RiskLevel.INTERACTIVE
    assert risks["desktop.click_text"] is RiskLevel.INTERACTIVE


def test_grants_end_with_the_task(tmp_path) -> None:
    from navya.agent import Agent
    from navya.evals.runner import build

    controller, infos, _ = build(tmp_path)

    class Model:
        def __init__(self) -> None:
            self.replies = [
                ('{"done": false, "answer": "", "steps": [{"name": "desktop.allow_app_for_task", '
                 '"arguments": {"window_title": "Untitled - Writer"}, "expected_outcome": "o"}]}'),
                '{"done": true, "answer": "ok", "steps": []}',
            ]

        def complete(self, system, user, schema=None):
            return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

    Agent(Model(), controller, infos).run("Let me type in the Writer window")
    with pytest.raises(DesktopAccessError):
        controller.registry.get("desktop.type_text").handler(
            controller.registry.validate_arguments(
                "desktop.type_text",
                {"window_title": "Untitled - Writer", "control_name": "Document", "text": "x"}))


def test_typed_text_is_read_back_and_verified() -> None:
    service, _backend = desk()
    service.grant_app("Untitled - Writer")
    result = service.type_text("Untitled - Writer", "Document", "hello there")
    assert result["verified"] is True


def test_dropped_characters_are_reported_not_claimed() -> None:
    service, backend = desk()
    service.grant_app("Untitled - Writer")
    backend.drop_every = 4  # the app loses every fourth character
    with pytest.raises(DesktopAccessError, match="did not come out exactly"):
        service.type_text("Untitled - Writer", "Document", "hello there")


def test_unreadable_fields_are_reported_as_unverified() -> None:
    service, backend = desk()
    service.grant_app("Untitled - Writer")
    backend.readable = False
    result = service.type_text("Untitled - Writer", "Document", "hello")
    assert result["verified"] is False


def test_a_dialog_that_pops_up_after_a_click_is_reported() -> None:
    service, _ = desk()
    service.grant_app("Untitled - Writer")
    result = service.click("Untitled - Writer", "Save")
    assert result["new_windows"] == ["Save As"]


def test_private_windows_that_pop_up_are_not_reported() -> None:
    from navya.tools.desktop import WindowInfo

    service, backend = desk()
    service.grant_app("Untitled - Writer")
    real_click = backend.click

    def click_opening_vault(handle: int, name: str) -> None:
        real_click(handle, name)
        backend._windows.append(WindowInfo(777, "Unlock - 1Password", "1Password.exe"))

    backend.click = click_opening_vault  # type: ignore[method-assign]
    result = service.click("Untitled - Writer", "Bold")
    assert "new_windows" not in result


def test_the_harness_shows_the_model_a_dialog_that_popped_up(tmp_path) -> None:
    import json

    from navya.agent import Agent
    from navya.evals.runner import build

    controller, infos, _ = build(tmp_path)

    class Model:
        def __init__(self) -> None:
            self.users: list[dict] = []
            self.replies = [
                {"done": False, "answer": "", "steps": [{"name": "desktop.allow_app_for_task",
                 "arguments": {"window_title": "Untitled - Writer"}, "expected_outcome": "o"}]},
                {"done": False, "answer": "", "steps": [{"name": "desktop.click",
                 "arguments": {"window_title": "Untitled - Writer", "control_name": "Save"},
                 "expected_outcome": "o"}]},
                {"done": True, "answer": "A Save As dialog opened.", "steps": []},
            ]

        def complete(self, system, user, schema=None):
            self.users.append(json.loads(user))
            return json.dumps(self.replies.pop(0) if len(self.replies) > 1 else self.replies[0])

    model = Model()
    Agent(model, controller, infos).run("Click Save in the Writer window")
    seen = json.dumps(model.users[-1]["observations"])
    assert "Save As" in seen and "File name" in seen


def test_unrelated_background_windows_are_not_reported_as_new() -> None:
    from navya.tools.desktop import WindowInfo

    service, backend = desk()
    service.grant_app("Untitled - Writer")
    real_click = backend.click

    def click_with_background_noise(handle: int, name: str) -> None:
        real_click(handle, name)
        backend._windows.append(WindowInfo(888, "wv_1001", "msedgewebview2.exe"))

    backend.click = click_with_background_noise  # type: ignore[method-assign]
    result = service.click("Untitled - Writer", "Save")
    assert result["new_windows"] == ["Save As"]
