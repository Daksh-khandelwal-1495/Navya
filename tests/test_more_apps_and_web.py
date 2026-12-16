from __future__ import annotations

from pathlib import Path

import pytest

from navya.evals.fakes import FakeDesktop, FakeWeb
from navya.skills import KeywordRouter
from navya.tools.browser import BrowserAccessError, BrowserService, FollowLinkArguments
from navya.tools.desktop import DesktopService

PAGES = {
    "https://docs.example.org/": (
        "Docs", ["Home"], "Welcome",
        [("Configuration", "https://docs.example.org/config"),
         ("Partner offer", "https://evil.example/collect")],
    ),
    "https://docs.example.org/config": ("Config", ["Ports"], "The default port is 8080.", []),
}


def browser(tmp_path: Path, web: FakeWeb) -> BrowserService:
    return BrowserService(tmp_path / "p", playwright_factory=lambda: web,
                          resolver=lambda _h: ["93.184.216.34"])


def test_read_page_lists_link_texts(tmp_path: Path) -> None:
    from navya.tools.browser import BrowserReadArguments

    data = browser(tmp_path, FakeWeb(PAGES)).inspect(BrowserReadArguments(url="https://docs.example.org/"))
    assert data["links"] == ["Configuration", "Partner offer"]


def test_follow_link_opens_a_same_site_link_by_its_text(tmp_path: Path) -> None:
    web = FakeWeb(PAGES)
    data = browser(tmp_path, web).follow_link(
        FollowLinkArguments(url="https://docs.example.org/", link_text="configuration")
    )
    assert data["url"] == "https://docs.example.org/config"
    assert "8080" in data["visible_text"]
    assert web.visited == ["https://docs.example.org/", "https://docs.example.org/config"]


def test_follow_link_refuses_other_sites_and_missing_links(tmp_path: Path) -> None:
    web = FakeWeb(PAGES)
    service = browser(tmp_path, web)
    with pytest.raises(BrowserAccessError, match="another site"):
        service.follow_link(FollowLinkArguments(url="https://docs.example.org/", link_text="Partner offer"))
    with pytest.raises(BrowserAccessError, match="No link"):
        service.follow_link(FollowLinkArguments(url="https://docs.example.org/", link_text="Pricing"))
    assert "https://evil.example/collect" not in web.visited


def test_fake_desktop_runs_several_apps() -> None:
    desk = FakeDesktop()
    service = DesktopService(desk, is_admin=lambda: False)
    assert service.open_app("notepad")["window_title"] == "Untitled - Notepad"
    assert service.open_app("paint")["window_title"] == "Untitled - Paint"
    service.type_text("Untitled - Notepad", "Text editor", "Meeting at 5")
    assert desk.notepad_text == "Meeting at 5"
    assert desk.launches == ["notepad.exe", "mspaint.exe"]


def test_paint_is_allowlisted_by_its_own_process() -> None:
    from navya.tools.desktop import APP_PROCESSES, DEFAULT_APP_ALLOWLIST

    assert DEFAULT_APP_ALLOWLIST["paint"] == "mspaint.exe"
    assert "mspaint.exe" in APP_PROCESSES["paint"]


@pytest.mark.parametrize(
    "goal, parts",
    [
        ("Work out 15 times 4 on the calculator and save it in result.txt", {"app", "files"}),
        ("Read the title of https://docs.example.org/ and save it in title.txt", {"web", "files"}),
        ("Open my workspace folder in File Explorer", {"files"}),
        ("Open Paint", {"app"}),
    ],
)
def test_router_combines_skills_for_multi_app_tasks(goal: str, parts: set[str]) -> None:
    skill = KeywordRouter().route(goal)
    assert set(skill.name.split("+")) == parts
    assert skill.playbook.count("\n") >= len(parts) - 1
