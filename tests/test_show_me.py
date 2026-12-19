"""Show me how: Navya points at a control on screen without clicking it."""

from __future__ import annotations

import pytest

from navya.evals.fakes import FakeDesktop
from navya.registry import ToolRegistry
from navya.schemas import RiskLevel
from navya.spotlight import Frame, Spotlight
from navya.tools.desktop import (
    DesktopAccessError,
    DesktopService,
    register_desktop_tools,
)


def desk(clicks: list[bool] | None = None):
    backend = FakeDesktop(extra_apps=True)
    pointed: list[tuple[tuple[int, int, int, int], str]] = []
    waits: list[tuple[int, int, int, int]] = []

    def user_click(rect, _timeout):
        waits.append(rect)
        return clicks.pop(0) if clicks else False

    service = DesktopService(backend, is_admin=lambda: False, wait_seconds=0)
    service.user_click = user_click
    service.on_point = lambda rect, caption: pointed.append((rect, caption))
    return service, backend, pointed, waits


def test_points_at_a_named_control_without_clicking_it() -> None:
    service, backend, pointed, _ = desk()
    data = service.point_at("Untitled - Writer", "save")
    assert data["pointed_at"] == "Save" and data["window_title"] == "Untitled - Writer"
    assert pointed and pointed[0][1] == "Click here: Save"
    assert backend.clicks == [] and not backend.published  # nothing was clicked


def test_falls_back_to_visible_text() -> None:
    service, _, pointed, _ = desk()
    assert service.point_at("Untitled - Writer", "Preview")["pointed_at"] == "Preview"
    assert pointed[0][0] == (300, 400, 360, 420)


def test_works_in_any_non_private_window_without_a_grant() -> None:
    service, _, pointed, _ = desk()
    assert service.point_at("Command Prompt", "Command line")["pointed_at"] == "Command line"
    with pytest.raises(DesktopAccessError, match="private"):
        service.point_at("1Password", "Master password")
    assert len(pointed) == 1


def test_says_so_when_the_control_is_not_there() -> None:
    service, _, pointed, _ = desk()
    with pytest.raises(DesktopAccessError, match="couldn't find"):
        service.point_at("Untitled - Writer", "Launch rockets")
    assert pointed == []


def test_brings_the_window_forward_so_you_can_see_it() -> None:
    service, backend, _, _ = desk()
    backend.focus(700)
    service.point_at("Untitled - Writer", "Bold")
    assert backend.front.handle == 500


def test_a_walkthrough_step_waits_for_your_click() -> None:
    service, _, pointed, waits = desk(clicks=[True])
    data = service.point_at("Untitled - Writer", "Bold", note="Step 1 of 2: make it bold",
                            wait_for_click=True)
    assert data["you_clicked"] is True
    assert pointed[0][1] == "Step 1 of 2: make it bold" and waits == [pointed[0][0]]


def test_waiting_gives_up_politely() -> None:
    service, _, _, _ = desk(clicks=[False])
    data = service.point_at("Untitled - Writer", "Bold", wait_for_click=True)
    assert data["you_clicked"] is False


def test_show_me_is_read_only() -> None:
    service, _, _, _ = desk()
    registry = ToolRegistry()
    register_desktop_tools(registry, service)
    assert registry.get("desktop.point_at").risk is RiskLevel.READ_ONLY


class View:
    def __init__(self) -> None:
        self.shown: list[tuple[Frame, str, str]] = []
        self.hidden = 0
        self.later: list[float] = []

    def show(self, frame: Frame, caption: str, tone: str) -> None:
        self.shown.append((frame, caption, tone))

    def hide(self) -> None:
        self.hidden += 1

    def hide_after(self, seconds: float) -> None:
        self.later.append(seconds)


def test_the_pointer_stays_on_screen_after_the_task_ends() -> None:
    view = View()
    light = Spotlight(view, screen=lambda: (0, 0, 1920, 1080), sleep=lambda _s: None,
                      enabled=False)  # even with step-by-step Spotlight off
    light.point((100, 100, 200, 140), "Click here: Save")
    frame, caption, tone = view.shown[0]
    assert tone == "guide" and caption == "Click here: Save" and frame.ring is not None
    assert frame.cutout is None  # no dimming: you need to see and click the app
    light.finish()
    assert view.hidden == 0 and view.later and view.later[0] > 3


def test_a_new_step_replaces_the_pointer() -> None:
    view = View()
    light = Spotlight(view, screen=lambda: (0, 0, 1920, 1080), sleep=lambda _s: None)
    light.point((100, 100, 200, 140), "Click here: Save")
    light.step("desktop.click", {"window_title": "Notepad", "control_name": "File"})
    light.finish()
    assert view.hidden == 1 and not view.later


@pytest.mark.parametrize("goal, window, target", [
    ("Show me where Save is in Untitled - Writer", "Untitled - Writer", "Save"),
    ("show me where the Bold button is in Writer", "Writer", "Bold"),
    ("Where is Preview in Untitled - Writer?", "Untitled - Writer", "Preview"),
])
def test_simple_mode_understands_show_me(goal: str, window: str, target: str) -> None:
    from navya.planners.rules import RulePlanner

    plan = RulePlanner().plan(goal)
    assert [(s.name, s.arguments) for s in plan.steps] == [
        ("desktop.point_at", {"window_title": window, "target": target})]


def test_show_me_requests_route_to_the_guide() -> None:
    from navya.skills import KeywordRouter, requirements

    for goal in ("Walk me through making text bold in Writer", "Show me how to save in Paint",
                 "Where is the brush size in Paint?"):
        skill = KeywordRouter().route(goal)
        assert "desktop.point_at" in skill.tools, goal
        assert any("desktop.point_at" in r.tools for r in requirements(goal, skill)), goal


def annotated_desk():
    service, backend, _pointed, _ = desk()
    marks: list = []
    service.on_annotate = lambda items, caption: marks.append((items, caption))
    return service, backend, marks


def test_explain_puts_numbered_callouts_on_several_controls() -> None:
    service, backend, marks = annotated_desk()
    data = service.annotate("Untitled - Writer", ["Bold", "Save", "Launch rockets"])
    assert data["marked"] == [{"number": 1, "control": "Bold"}, {"number": 2, "control": "Save"}]
    assert data["not_found"] == ["Launch rockets"]
    items, caption = marks[0]
    assert [n for _rect, n in items] == ["1", "2"] and "1 Bold" in caption and "2 Save" in caption
    assert backend.clicks == []  # nothing is clicked


def test_explain_picks_the_buttons_itself_when_none_are_named() -> None:
    service, _, _marks = annotated_desk()
    data = service.annotate("Untitled - Writer", [])
    assert [m["control"] for m in data["marked"]] == ["Bold", "Save"]  # its buttons, in order


def test_explain_refuses_private_windows_and_empty_results() -> None:
    service, _, marks = annotated_desk()
    with pytest.raises(DesktopAccessError, match="private"):
        service.annotate("1Password", [])
    with pytest.raises(DesktopAccessError, match="couldn't find"):
        service.annotate("Untitled - Writer", ["Nope"])
    assert marks == []


def test_spotlight_shows_all_marks_and_keeps_them_up() -> None:
    class MarksView(View):
        def __init__(self) -> None:
            super().__init__()
            self.marked = []

        def annotate(self, items, caption) -> None:
            self.marked.append((items, caption))

    view = MarksView()
    light = Spotlight(view, screen=lambda: (0, 0, 1920, 1080), sleep=lambda _s: None, enabled=False)
    light.annotate([((10, 10, 50, 30), "1"), ((60, 10, 90, 30), "2")], "1 Bold · 2 Save")
    assert view.marked and view.marked[0][1] == "1 Bold · 2 Save"
    light.finish()
    assert view.later and view.hidden == 0


def test_simple_mode_can_label_a_window() -> None:
    from navya.planners.rules import RulePlanner

    for goal in ("Label the buttons in Calculator", "Explain the buttons in Calculator"):
        plan = RulePlanner().plan(goal)
        assert [(s.name, s.arguments) for s in plan.steps] == [
            ("desktop.annotate", {"window_title": "Calculator", "targets": []})], goal


def test_what_do_these_buttons_do_routes_to_the_guide() -> None:
    from navya.skills import KeywordRouter

    skill = KeywordRouter().route("What do these buttons do in Paint?")
    assert "desktop.annotate" in skill.tools
