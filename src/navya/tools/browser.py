"""Read-only browser inspection through a dedicated Playwright profile."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel


class BrowserAccessError(ValueError):
    """Raised when a requested browser operation is outside the MVP contract."""


def system_resolver(host: str) -> list[str]:
    """Resolve a hostname to its addresses with the OS resolver."""

    return [str(info[4][0]) for info in socket.getaddrinfo(host, None)]


class BrowserReadArguments(BaseModel):
    """Typed input for inspecting a user-requested HTTP(S) page."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2_048)


class BrowserLocator(Protocol):
    """Subset of Playwright's locator interface used for inspection."""

    def inner_text(self) -> str:
        """Return visible text for one locator."""

    def all_inner_texts(self) -> list[str]:
        """Return visible text for all matched locators."""


class BrowserPage(Protocol):
    """Subset of a browser page required by the read-only adapter."""

    def goto(self, url: str, wait_until: str) -> Any:
        """Navigate to one user-requested page."""

    def title(self) -> str:
        """Return the page title."""

    def locator(self, selector: str) -> BrowserLocator:
        """Return a DOM locator for read-only text extraction."""


class BrowserContext(Protocol):
    """Subset of a Playwright browser context required by Navya."""

    def new_page(self) -> BrowserPage:
        """Create a page in the dedicated context."""

    def close(self) -> None:
        """Close the context after the requested inspection."""


class Chromium(Protocol):
    """Subset of Playwright's Chromium browser launcher."""

    def launch_persistent_context(self, **kwargs: object) -> BrowserContext:
        """Launch an isolated persistent context."""


class PlaywrightSession(Protocol):
    """Subset of a Playwright session required by this adapter."""

    chromium: Chromium


def create_sync_playwright() -> AbstractContextManager[PlaywrightSession]:
    """Import Playwright lazily so tests and non-browser commands stay lightweight."""

    try:
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Browser support requires the Playwright package and Chromium installation."
        ) from exc
    return cast(AbstractContextManager[PlaywrightSession], sync_playwright())


class BrowserService:
    """Inspects user-requested pages without click, submit, upload, or download tools."""

    def __init__(
        self,
        profile_dir: Path,
        playwright_factory: Callable[[], AbstractContextManager[PlaywrightSession]] = create_sync_playwright,
        max_visible_text_chars: int = 20_000,
        resolver: Callable[[str], list[str]] | None = None,
    ) -> None:
        if max_visible_text_chars < 1:
            raise ValueError("max_visible_text_chars must be at least 1")
        self.profile_dir = profile_dir.resolve()
        self._playwright_factory = playwright_factory
        self.max_visible_text_chars = max_visible_text_chars
        self._resolver = resolver

    def inspect(self, arguments: BrowserReadArguments) -> dict[str, object]:
        """Open one HTTP(S) URL and extract only read-only visible page metadata."""

        self._validate_url(arguments.url)
        self._check_public(arguments.url)
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        with self._playwright_factory() as playwright:
            context = playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                accept_downloads=False,
                headless=False,
            )
            try:
                route = getattr(context, "route", None)
                if route is not None:
                    route("**/*", self._filter_request)
                page = context.new_page()
                page.goto(arguments.url, wait_until="domcontentloaded")
                final_url = str(getattr(page, "url", "") or arguments.url)
                self._check_public(final_url)
                return {
                    "url": arguments.url,
                    "title": page.title(),
                    "headings": page.locator("h1, h2, h3, h4, h5, h6").all_inner_texts(),
                    "visible_text": page.locator("body").inner_text()[: self.max_visible_text_chars],
                }
            finally:
                context.close()

    def _check_public(self, url: str) -> None:
        """Refuse hosts that resolve to loopback, private or link-local addresses."""

        host = urlsplit(url).hostname or ""
        try:
            addresses = [str(ipaddress.ip_address(host))]
        except ValueError:
            try:
                addresses = (self._resolver or system_resolver)(host)
            except OSError as exc:
                raise BrowserAccessError(f"Could not resolve host: {host}") from exc
        if not addresses or not all(
            ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses
        ):
            raise BrowserAccessError("Refusing to open a private or local network address.")

    def _filter_request(self, route: Any) -> None:
        """Apply the same rule to redirects and page subresources."""

        url = str(route.request.url)
        if urlsplit(url).scheme in {"http", "https"}:
            try:
                self._check_public(url)
            except BrowserAccessError:
                route.abort()
                return
        route.continue_()

    @staticmethod
    def _validate_url(url: str) -> None:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise BrowserAccessError("Only HTTP or HTTPS URLs may be inspected.")
        if parsed.username or parsed.password or "@" in parsed.netloc:
            raise BrowserAccessError("URLs with embedded credentials are not allowed.")
        if not parsed.hostname or any(ch.isspace() for ch in url):
            raise BrowserAccessError("Malformed URL; a valid HTTP or HTTPS host is required.")


def register_browser_tool(registry: ToolRegistry, service: BrowserService) -> None:
    """Register read-only page inspection; page content is flagged untrusted data."""

    def read_page(arguments: BaseModel) -> dict[str, Any]:
        data = service.inspect(BrowserReadArguments.model_validate(arguments))
        return {**data, "untrusted_content": True}

    registry.register(
        ToolDefinition(
            name="browser.read_page",
            description="Open one HTTP(S) page read-only and return title, headings and visible text.",
            input_model=BrowserReadArguments,
            risk=RiskLevel.READ_ONLY,
            handler=read_page,
            timeout_seconds=60.0,
            goal_bound_fields=("url",),
        )
    )
