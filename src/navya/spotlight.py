"""Spotlight: show on screen what Navya is about to do.

Before each step a caption says it in plain words ("Typing “3” into Hours"); when the
step acts on a control, the screen dims except that control, which gets a glowing ring,
and Navya pauses for a short beat so you (and a camera) can follow. Sends and private
reads get their own colour. The view is replaceable (Tk on screen, a fake in tests) and a
failing view never affects the task.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

Rect = tuple[int, int, int, int]  # left, top, right, bottom

_PAD = 8
_GAP = 30  # room for the ring's glow
_MARGIN = 16
_MAX_VALUE = 40


@dataclass(frozen=True, slots=True)
class Frame:
    ring: Rect | None  # the glowing outline around the target
    cutout: Rect | None  # the part of the screen left undimmed
    caption_at: tuple[int, int]  # top-left corner of the caption pill


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(value, high))


def frame_for(target: Rect | None, screen: Rect, caption_size: tuple[int, int] = (420, 52)) -> Frame:
    """Where the ring, the undimmed cutout and the caption go."""

    left, top, right, bottom = screen
    width, height = caption_size
    if target is None:
        x = left + ((right - left) - width) // 2
        return Frame(None, None, (x, top + 72))
    ring = (
        _clamp(target[0] - _PAD, left, right), _clamp(target[1] - _PAD, top, bottom),
        _clamp(target[2] + _PAD, left, right), _clamp(target[3] + _PAD, top, bottom),
    )
    centre = (ring[0] + ring[2]) // 2
    x = _clamp(centre - width // 2, left + _MARGIN, right - _MARGIN - width)
    below = ring[3] + _GAP
    y = below if below + height <= bottom - _MARGIN else max(top + _MARGIN, ring[1] - _GAP - height)
    return Frame(ring, ring, (x, y))


def _short(value: Any) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= _MAX_VALUE else text[: _MAX_VALUE - 1].rstrip() + "…"


def _app(window_title: str) -> str:
    """'Untitled - Notepad' -> 'Notepad'."""

    return window_title.rsplit(" - ", 1)[-1].strip() if window_title else ""


def caption_for(tool: str, arguments: dict[str, Any]) -> str:
    """One step in plain words, short enough for an on-screen caption."""

    a = {k: v for k, v in arguments.items()}
    where = _app(str(a.get("window_title", "")))
    in_app = f" in {where}" if where else ""
    keys = a.get("keys")
    captions: dict[str, Callable[[], str]] = {
        "desktop.click": lambda: f"Clicking “{_short(a.get('control_name'))}”{in_app}",
        "desktop.click_text": lambda: f"Clicking “{_short(a.get('text'))}”{in_app}",
        "desktop.click_icon": lambda: f"Clicking the {_short(a.get('target'))} icon{in_app}",
        "desktop.click_sequence": lambda: f"Clicking {_short(', '.join(a.get('control_names', [])))}",
        "desktop.enter_on_keypad": lambda: f"Entering {_short(a.get('keys'))}{in_app}",
        "desktop.type_text": lambda: f"Typing “{_short(a.get('text'))}” into {_short(a.get('control_name'))}",
        "desktop.press_keys": lambda: "Pressing " + _short(", ".join(keys if isinstance(keys, list) else [str(keys)])),
        "desktop.scroll": lambda: f"Scrolling {a.get('direction', '')}{in_app}",
        "desktop.open_app": lambda: f"Opening {str(a.get('app', '')).title()}",
        "desktop.read_window": lambda: f"Reading {where or 'the window'}",
        "desktop.grant_app": lambda: f"Asking to use {where or 'this window'}",
        "desktop.annotate": lambda: "Labelling what's on screen",
        "desktop.point_at": lambda: str(a.get("note") or f"Click here: {_short(a.get('target'))}"),
        "apps.ask_claude": lambda: f"Asking Claude: “{_short(a.get('prompt'))}”",
        "messaging.whatsapp_send": lambda: f"Sending “{_short(a.get('text'))}” to {_short(a.get('contact'))} on WhatsApp",
        "messaging.whatsapp_send_file": lambda: f"Sending {_short(a.get('relative_path'))} to {_short(a.get('contact'))} on WhatsApp",
        "messaging.whatsapp_to_self": lambda: f"Sending “{_short(a.get('text'))}” to your own WhatsApp",
        "messaging.whatsapp_read_chat": lambda: f"Reading your WhatsApp chat with {_short(a.get('contact'))}",
        "workspace.create_text_file": lambda: f"Writing {_short(a.get('relative_path'))}",
        "workspace.read_text_file": lambda: f"Reading {_short(a.get('relative_path'))}",
        "workspace.list_files": lambda: "Looking through your files",
        "workspace.search_text": lambda: f"Searching your files for “{_short(a.get('query'))}”",
        "browser.read_page": lambda: f"Reading {urlparse(str(a.get('url', ''))).hostname or 'the page'}",
        "screen.read_text": lambda: "Reading the screen, on this PC",
        "screen.describe": lambda: "Asking the cloud to look at the screen",
        "schedule.add_reminder": lambda: f"Setting a reminder: {_short(a.get('message'))}, {_short(a.get('when'))}",
        "schedule.add_routine": lambda: f"Scheduling: {_short(a.get('goal'))}, {_short(a.get('when'))}",
        "memory.remember": lambda: f"Remembering: {_short(a.get('fact'))}",
    }
    if tool in captions:
        return captions[tool]()
    verb = tool.split(".")[-1].replace("_", " ").capitalize()
    values = [_short(v) for k, v in a.items() if k != "window_title" and isinstance(v, str | int)]
    return " ".join([verb, *values[:2]])


def tone_for(tool: str) -> str:
    """act (blue), send (amber: leaves the PC) or private (violet: other people's words)."""

    if tool.startswith("messaging.whatsapp_send") or tool in {
            "messaging.whatsapp_to_self", "screen.describe", "desktop.find_icon",
            "apps.ask_claude"}:
        return "send"
    if tool == "messaging.whatsapp_read_chat":
        return "private"
    return "act"


class SpotlightView(Protocol):
    def show(self, frame: Frame, caption: str, tone: str) -> None: ...
    def hide(self) -> None: ...


def spotlight_enabled() -> bool:
    return os.environ.get("NAVYA_SPOTLIGHT", "1") != "0"


class Spotlight:
    """Turns task events into what the view shows; called from the worker thread."""

    def __init__(
        self,
        view: SpotlightView,
        screen: Callable[[], Rect],
        sleep: Callable[[float], None] = time.sleep,
        beat: float | None = None,
        enabled: bool = True,
    ) -> None:
        self.view, self.screen, self.sleep, self.enabled = view, screen, sleep, enabled
        self.beat = float(os.environ.get("NAVYA_SPOTLIGHT_BEAT", "0.6")) if beat is None else beat
        self.caption, self.tone = "", "act"
        self._targeted = ""  # caption of the step whose target was last shown
        self._clock = time.monotonic
        self._linger_until = 0.0  # a Show-me-how pointer stays this long after the task

    def _show(self, target: Rect | None) -> None:
        with contextlib.suppress(Exception):  # display/overlay only: never fails the task
            self.view.show(frame_for(target, self.screen()), self.caption, self.tone)

    def step(self, tool: str, arguments: dict[str, Any]) -> None:
        """A step is about to run: caption only, until it names a target."""

        self._linger_until = 0.0
        if not self.enabled or tool in {"desktop.point_at", "desktop.annotate"}:
            return
        self.caption, self.tone = caption_for(tool, arguments), tone_for(tool)
        self._targeted = ""
        self._show(None)

    def target(self, rect: Rect | None) -> None:
        """The step is about to act on ``rect``: dim around it, ring it, pause a beat."""

        if not self.enabled or rect is None:
            return
        self._show(rect)
        # Several targets in one step (keypad presses) get a quick beat each.
        beat = self.beat if self._targeted != self.caption else self.beat / 4
        self._targeted = self.caption
        if beat > 0:
            self.sleep(beat)

    def point(self, rect: Rect, caption: str, linger: float = 8.0) -> None:
        """Show me how: a pointer on ``rect`` with a caption, no dimming, shown even when the
        step-by-step Spotlight is off; it stays a few seconds after the task ends."""

        self.caption, self.tone = caption, "guide"
        ring = frame_for(rect, self.screen())
        with contextlib.suppress(Exception):  # display only
            self.view.show(Frame(ring.ring, None, ring.caption_at), caption, "guide")
        self._linger_until = self._clock() + linger

    def annotate(self, marks: list[tuple[Rect, str]], caption: str, linger: float = 12.0) -> None:
        """Explain this screen: numbered marks on several controls, with a legend."""

        self.caption, self.tone = caption, "guide"
        with contextlib.suppress(Exception):  # display only
            show_marks = getattr(self.view, "annotate", None)
            if show_marks is not None:
                show_marks(marks, caption)
            elif marks:
                ring = frame_for(marks[0][0], self.screen())
                self.view.show(Frame(ring.ring, None, ring.caption_at), caption, "guide")
        self._linger_until = self._clock() + linger

    def finish(self) -> None:
        left = self._linger_until - self._clock()
        self._linger_until = 0.0
        if left > 0:
            later = getattr(self.view, "hide_after", None)
            with contextlib.suppress(Exception):
                if later is not None:
                    later(left)
                else:
                    self.view.hide()
            return
        if not self.enabled:
            return
        with contextlib.suppress(Exception):  # display/overlay only: never fails the task
            self.view.hide()
