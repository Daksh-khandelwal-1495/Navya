from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from navya.tools.browser import BrowserAccessError, BrowserReadArguments, BrowserService


@dataclass
class FakeLocator:
    text: str = ""
    texts: list[str] | None = None

    def inner_text(self) -> str:
        return self.text

    def all_inner_texts(self) -> list[str]:
        return self.texts or []


class FakePage:
    def __init__(self) -> None:
        self.goto_calls: list[tuple[str, str]] = []

    def goto(self, url: str, wait_until: str) -> None:
        self.goto_calls.append((url, wait_until))

    def title(self) -> str:
        return "Python Documentation"

    def locator(self, selector: str) -> FakeLocator:
        if selector == "body":
            return FakeLocator(text="Visible documentation text")
        if selector == "a":
            return FakeLocator()  # no evaluate_all: the page reports no links
        assert selector == "h1, h2, h3, h4, h5, h6"
        return FakeLocator(texts=["Python", "Tutorial"])


class FakeContext:
    def __init__(self) -> None:
        self.page = FakePage()
        self.closed = False

    def new_page(self) -> FakePage:
        return self.page

    def close(self) -> None:
        self.closed = True


class FakeChromium:
    def __init__(self) -> None:
        self.context = FakeContext()
        self.launch_arguments: dict[str, object] | None = None

    def launch_persistent_context(self, **kwargs: object) -> FakeContext:
        self.launch_arguments = kwargs
        return self.context


class FakePlaywright:
    def __init__(self) -> None:
        self.chromium = FakeChromium()


class FakePlaywrightManager:
    def __init__(self, playwright: FakePlaywright) -> None:
        self.playwright = playwright

    def __enter__(self) -> FakePlaywright:
        return self.playwright

    def __exit__(self, *_args: object) -> None:
        return None


def test_browser_inspection_uses_a_dedicated_profile_and_disables_downloads(tmp_path: Path) -> None:
    fake = FakePlaywright()
    service = BrowserService(
        profile_dir=tmp_path / "profile",
        playwright_factory=lambda: FakePlaywrightManager(fake),
    )

    result = service.inspect(BrowserReadArguments(url="https://docs.python.org/3/"))

    assert result == {
        "url": "https://docs.python.org/3/",
        "title": "Python Documentation",
        "headings": ["Python", "Tutorial"],
        "visible_text": "Visible documentation text",
        "links": [],
    }
    assert fake.chromium.launch_arguments == {
        "user_data_dir": str((tmp_path / "profile").resolve()),
        "accept_downloads": False,
        "headless": False,
    }
    assert fake.chromium.context.page.goto_calls == [
        ("https://docs.python.org/3/", "domcontentloaded")
    ]
    assert fake.chromium.context.closed is True


@pytest.mark.parametrize("url", ["file:///C:/private.txt", "javascript:alert(1)", "ftp://example.com"])
def test_browser_rejects_non_http_navigation_before_launch(tmp_path: Path, url: str) -> None:
    launched = False

    def factory() -> FakePlaywrightManager:
        nonlocal launched
        launched = True
        return FakePlaywrightManager(FakePlaywright())

    service = BrowserService(profile_dir=tmp_path / "profile", playwright_factory=factory)

    with pytest.raises(BrowserAccessError, match="HTTP or HTTPS"):
        service.inspect(BrowserReadArguments(url=url))

    assert launched is False


def test_browser_tool_marks_page_content_untrusted(tmp_path: Path) -> None:
    from navya.registry import ToolRegistry
    from navya.schemas import RiskLevel
    from navya.tools.browser import register_browser_tool

    service = BrowserService(
        profile_dir=tmp_path / "profile",
        playwright_factory=lambda: FakePlaywrightManager(FakePlaywright()),
    )
    registry = ToolRegistry()
    register_browser_tool(registry, service)
    tool = registry.get("browser.read_page")
    assert tool.risk is RiskLevel.READ_ONLY
    data = tool.handler(registry.validate_arguments("browser.read_page", {"url": "https://x.org"}))
    assert data["untrusted_content"] is True
    assert data["title"] == "Python Documentation"
