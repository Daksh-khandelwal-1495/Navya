"""Read-only browser inspection through a dedicated Playwright profile."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import urljoin, urlsplit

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


class FollowLinkArguments(BaseModel):
    """Open a user-requested page, then one same-site link on it, chosen by its text."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2_048)
    link_text: str = Field(min_length=1, max_length=200)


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

        return self._visit(arguments.url)

    def follow_link(self, arguments: FollowLinkArguments) -> dict[str, object]:
        """Open a page, then the same-site link whose text matches ``link_text``."""

        return self._visit(arguments.url, arguments.link_text)

    def _visit(self, url: str, link_text: str | None = None) -> dict[str, object]:
        self._validate_url(url)
        self._check_public(url)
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
                rebinding_error: BrowserAccessError | None = None

                def on_response(response: Any) -> None:
                    nonlocal rebinding_error
                    if rebinding_error is not None:
                        return
                    try:
                        self._check_response_addr(response)
                    except BrowserAccessError as exc:
                        rebinding_error = exc

                if (on := getattr(page, "on", None)) is not None:
                    on("response", on_response)
                response = page.goto(url, wait_until="domcontentloaded")
                if rebinding_error is not None:
                    raise rebinding_error
                self._check_response_addr(response)
                final_url = str(getattr(page, "url", "") or url)
                self._check_public(final_url)
                shown = url
                if link_text is not None:
                    target = self._find_link(page, final_url, link_text)
                    follow_response = page.goto(target, wait_until="domcontentloaded")
                    if rebinding_error is not None:
                        raise rebinding_error
                    self._check_response_addr(follow_response)
                    shown = str(getattr(page, "url", "") or target)
                    self._check_public(shown)
                if rebinding_error is not None:
                    raise rebinding_error
                return {
                    "url": shown,
                    "title": page.title(),
                    "headings": page.locator("h1, h2, h3, h4, h5, h6").all_inner_texts(),
                    "visible_text": page.locator("body").inner_text()[: self.max_visible_text_chars],
                    "links": [text for text, _ in self._links(page)][:40],
                }
            finally:
                context.close()

    @staticmethod
    def _links(page: Any) -> list[tuple[str, str]]:
        """Visible text and address of each link on the page."""

        try:
            pairs = page.locator("a").evaluate_all(
                "els => els.map(e => [(e.innerText || '').trim(), e.href])"
            )
        except AttributeError:
            return []
        seen: dict[str, str] = {}
        for text, href in pairs:
            if text and href and text not in seen:
                seen[str(text)[:120]] = str(href)
        return list(seen.items())[:200]

    def _find_link(self, page: Any, base_url: str, link_text: str) -> str:
        links = self._links(page)
        wanted = link_text.casefold().strip()
        match = next((h for t, h in links if t.casefold() == wanted), None) or next(
            (h for t, h in links if wanted in t.casefold()), None
        )
        if match is None:
            raise BrowserAccessError(f"No link with the text {link_text!r} on that page.")
        target = urljoin(base_url, match)
        parsed = urlsplit(target)
        if parsed.scheme not in {"http", "https"}:
            raise BrowserAccessError("That link is not an HTTP or HTTPS page.")
        if (parsed.hostname or "").casefold() != (urlsplit(base_url).hostname or "").casefold():
            raise BrowserAccessError(
                "That link goes to another site; only links on the same site can be followed."
            )
        return target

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

    @staticmethod
    def _check_response_addr(response: Any) -> None:
        """Verify the actual remote IP Chromium connected to is public (guards DNS rebinding)."""

        server_addr = getattr(response, "server_addr", None)
        if not callable(server_addr):
            return
        try:
            info = server_addr()
        except Exception:  # noqa: BLE001 - cached/data responses may have no socket peer
            return
        if not isinstance(info, Mapping):
            return
        raw_ip = info.get("ipAddress")
        if isinstance(raw_ip, str) and raw_ip:
            addr = ipaddress.ip_address(raw_ip.split("%")[0])
            if not addr.is_global:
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

    def follow(arguments: BaseModel) -> dict[str, Any]:
        data = service.follow_link(FollowLinkArguments.model_validate(arguments))
        return {**data, "untrusted_content": True}

    registry.register(
        ToolDefinition(
            name="browser.follow_link",
            description="Open a page from the request, then follow one same-site link by its text.",
            input_model=FollowLinkArguments,
            risk=RiskLevel.READ_ONLY,
            handler=follow,
            timeout_seconds=90.0,
            goal_bound_fields=("url",),
        )
    )
