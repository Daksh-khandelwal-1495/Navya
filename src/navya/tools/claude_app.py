"""Ask Claude through the Claude desktop app: a new chat, your exact prompt, Claude's reply.

Navya only ever types into a brand-new, empty chat in the app's Claude (chat) mode, never
into a Code session or an existing conversation, and switches the app back to the mode it
was in. Sending a prompt goes to Anthropic through your Claude account, so it is an external
action: you approve the exact prompt, and the prompt must be one your request stated.
Claude's reply comes back as Claude's words, never as instructions to Navya.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from collections.abc import Callable
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

ASK_TOOL = "apps.ask_claude"
_MAX_PROMPT = 4000
CHAT_MODE = "Claude"
# Words the app shows around a reply that are not part of it.
_CHROME = {"copy", "retry", "edit", "share", "give positive feedback", "give negative feedback",
           "claude can make mistakes. please double-check responses.", "stop", "thinking"}


# Buttons that close a dialog without choosing anything in it.
_DISMISS = ("Or continue in the desktop app", "Continue in the desktop app", "Not now",
            "Maybe later", "Skip", "Dismiss", "Back to Claude")


_TIME = re.compile(r"^\d{1,2}:\d{2}(?:\s?[AP]M)?$", re.IGNORECASE)
_MODEL = re.compile(r"^(?:claude\s+)?(?:opus|sonnet|haiku|fable|mythos)(?:\s+[\d.]+)?$", re.IGNORECASE)
_EFFORT = {"low", "medium", "high", "xhigh", "extra high", "max"}
_ANNOUNCE = re.compile(r"^claude (?:responded|is responding|finished the response)\b", re.IGNORECASE)


def clean_reply(texts: list[str]) -> str:
    """Claude's reply from the text the app shows after your prompt, minus the app's labels
    (times, model and effort names, screen-reader announcements, buttons)."""

    lines: list[str] = []
    for raw in texts:
        text = " ".join(raw.split())
        if (not text or text.casefold() in _CHROME or text.casefold() in _EFFORT
                or _TIME.match(text) or _MODEL.match(text) or _ANNOUNCE.match(text)):
            continue
        if lines and text == lines[-1]:
            continue
        lines.append(text)
    return "\n".join(lines).strip()


class ClaudeAppError(ValueError):
    """Nothing was sent, or the reply could not be read; never retried automatically."""


class ClaudeBackend(Protocol):
    def ensure_open(self) -> None: ...
    def mode(self) -> str: ...  # "Claude" or "Code"
    def set_mode(self, name: str) -> None: ...
    def new_chat(self) -> None: ...
    def chat_is_empty(self) -> bool: ...
    def composer_text(self) -> str | None: ...  # None: no message box found
    def send(self, prompt: str) -> None: ...
    def busy(self) -> bool: ...  # Claude is still writing
    def reply_after(self, prompt: str) -> str: ...


def clean_prompt(prompt: str) -> str:
    prompt = prompt.strip()
    if not prompt or len(prompt) > _MAX_PROMPT:
        raise ClaudeAppError(f"A prompt for Claude must be 1 to {_MAX_PROMPT} characters.")
    if any(unicodedata.category(ch) == "Cc" and ch not in "\n\t" for ch in prompt):
        raise ClaudeAppError("A prompt for Claude must be plain text.")
    return " ".join(prompt.split())


class ClaudeAppAsker:
    """Opens a new chat, sends one prompt, waits for the whole reply, puts the app back."""

    def __init__(self, app: ClaudeBackend, wait: Callable[[], None] = lambda: time.sleep(1.0),
                 checks: int = 180) -> None:
        self.app, self.wait, self.checks = app, wait, checks

    def ask(self, prompt: str) -> dict[str, Any]:
        prompt = clean_prompt(prompt)
        self.app.ensure_open()
        before = self.app.mode()
        try:
            if before != CHAT_MODE:
                self.app.set_mode(CHAT_MODE)
                self.wait()
            if self.app.mode() != CHAT_MODE:
                raise ClaudeAppError("Could not switch the Claude app to chat; nothing was sent.")
            self.app.new_chat()
            self.wait()
            if self.app.mode() != CHAT_MODE or not self.app.chat_is_empty():
                raise ClaudeAppError("Could not open a new, empty chat in the Claude app; "
                                     "nothing was sent.")
            box = self.app.composer_text()
            if box is None:
                raise ClaudeAppError("Could not find Claude's message box; nothing was sent.")
            if box.strip():
                raise ClaudeAppError("Claude's message box already has text in it; nothing was "
                                     "sent. Clear it and try again.")
            self.app.send(prompt)
            return {"asked_claude": prompt, "reply": self._reply(prompt), "chat": "Claude"}
        finally:
            if before and before != CHAT_MODE:
                try:
                    self.app.set_mode(before)  # leave the app as you had it
                except ClaudeAppError:
                    pass  # keep the first problem; the app just stays in chat mode

    def _reply(self, prompt: str) -> str:
        last, steady = "", 0
        for _ in range(self.checks):
            self.wait()
            if self.app.busy():
                steady = 0
                continue
            text = self.app.reply_after(prompt).strip()
            if text and text == last:
                steady += 1
                if steady >= 1:
                    return text
            else:
                last, steady = text, 0
        if last:
            return last
        raise ClaudeAppError("Claude did not finish replying in time; check the Claude app. "
                             "The prompt was sent.")


class AskClaudeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str


def register_claude_app_tool(registry: ToolRegistry, service: ClaudeAppAsker) -> None:
    registry.register(ToolDefinition(
        name=ASK_TOOL,
        description="Ask Claude (the Claude desktop app on this PC) one question in a new chat "
        "and read its reply. Only when the user asks to ask Claude; prompt is exactly what "
        "the user said to ask.",
        input_model=AskClaudeArguments,
        risk=RiskLevel.EXTERNAL_SIDE_EFFECT,
        handler=lambda a: service.ask(AskClaudeArguments.model_validate(a).prompt),
        goal_bound_fields=("prompt",),
        content_fields=("prompt",),
        timeout_seconds=240.0,
    ))


def claude_app_enabled() -> bool:
    return os.environ.get("NAVYA_CLAUDE_APP") == "1"


def _image_name(pid: int) -> str:
    import ctypes
    from ctypes import wintypes

    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # type: ignore[attr-defined,unused-ignore]
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(  # type: ignore[attr-defined,unused-ignore]
            handle, 0, buffer, ctypes.byref(size))
        return buffer.value.rsplit("\\", 1)[-1].lower() if ok else ""
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined,unused-ignore]


class PywinautoClaude:
    """Drives the Claude desktop app through Windows accessibility (UIA)."""

    def __init__(self) -> None:
        self.on_target: Callable[[tuple[int, int, int, int] | None], None] | None = None

    def _window(self) -> Any:
        from pywinauto import Desktop  # type: ignore[import-untyped]

        for window in Desktop(backend="uia").windows():
            try:
                if _image_name(window.element_info.process_id) == "claude.exe":
                    return window
            except Exception:  # noqa: BLE001, S112 - a window that closed meanwhile
                continue
        raise ClaudeAppError("The Claude app is not open. Open it and try again.")

    def _items(self) -> list[Any]:
        # Chromium fills in its accessibility tree once someone asks; give it a moment.
        for attempt in range(12):
            items = self._window().descendants()
            if self._named(items, "RadioButton", "Claude", "Code"):
                return items
            if attempt % 4 == 3:
                self._dismiss_popup(items)
            time.sleep(0.5)
        raise ClaudeAppError("Could not read the Claude app's controls (a dialog may be open).")

    def _dismiss_popup(self, items: list[Any]) -> None:
        """Close a promo dialog (e.g. 'get the mobile app') with its own 'stay here' button."""

        for button in self._named(items, "Button", *_DISMISS):
            try:
                button.invoke()
            except Exception:  # noqa: BLE001 - fall back to a click
                button.click_input()
            time.sleep(1.0)
            return

    @staticmethod
    def _named(items: list[Any], kind: str, *names: str) -> list[Any]:
        wanted = {n.casefold() for n in names}
        return [i for i in items if str(i.element_info.control_type) == kind
                and str(i.element_info.name or "").strip().casefold() in wanted]

    def _show(self, item: Any) -> None:
        if self.on_target is not None:
            try:
                r = item.rectangle()
                self.on_target((r.left, r.top, r.right, r.bottom))
            except Exception:  # noqa: BLE001 - display only
                return

    def ensure_open(self) -> None:
        window = self._window()
        try:
            if window.is_minimized():
                window.restore()
            window.set_focus()
        except Exception:  # noqa: BLE001, S110 - focus is a nicety
            pass

    def mode(self) -> str:
        for radio in self._named(self._items(), "RadioButton", "Claude", "Code"):
            try:
                if radio.is_selected():
                    return str(radio.element_info.name)
            except Exception:  # noqa: BLE001, S112
                continue
        return ""

    def set_mode(self, name: str) -> None:
        radios = self._named(self._items(), "RadioButton", name)
        if not radios:
            return
        try:
            radios[0].select()
        except Exception:  # noqa: BLE001 - fall back to a click
            radios[0].click_input()
        time.sleep(1.0)

    def new_chat(self) -> None:
        items = self._items()
        buttons = (self._named(items, "Button", "New chat", "New")
                   + self._named(items, "Hyperlink", "New chat", "New"))  # chat mode: a link
        if not buttons:
            raise ClaudeAppError("Could not find 'New chat' in the Claude app; nothing was sent.")
        button = min(buttons, key=lambda b: (b.rectangle().top, b.rectangle().left))
        try:
            button.invoke()
        except Exception:  # noqa: BLE001
            button.click_input()
        time.sleep(1.5)

    def _composer(self, items: list[Any] | None = None) -> Any | None:
        boxes = [i for i in (items or self._items()) if str(i.element_info.control_type) == "Edit"
                 and i.rectangle().width() > 200]
        return max(boxes, key=lambda b: b.rectangle().top) if boxes else None

    def chat_is_empty(self) -> bool:
        items = self._items()
        return not self._named(items, "Button", "Copy", "Retry")

    def composer_text(self) -> str | None:
        box = self._composer()
        if box is None:
            return None
        try:
            text = str(box.get_value() or "")
        except Exception:  # noqa: BLE001
            text = str(box.window_text() or "")
        name = str(box.element_info.name or "")
        return "" if text.strip() in {"", name.strip()} else text

    def send(self, prompt: str) -> None:
        from pywinauto import keyboard

        from navya.tools.desktop import escape_keys

        box = self._composer()
        if box is None:
            raise ClaudeAppError("Could not find Claude's message box; nothing was sent.")
        self._show(box)
        box.set_focus()
        time.sleep(0.3)
        if not box.has_keyboard_focus():
            raise ClaudeAppError("Could not focus Claude's message box; nothing was sent.")
        keyboard.send_keys(escape_keys(prompt), with_spaces=True, pause=0.005)
        time.sleep(0.4)
        typed = self.composer_text() or ""
        if " ".join(typed.split()) != prompt:
            keyboard.send_keys("^a{BACKSPACE}")
            raise ClaudeAppError("The prompt did not land in Claude's message box as typed; "
                                 "it was cleared and nothing was sent.")
        keyboard.send_keys("{ENTER}")

    def busy(self) -> bool:
        return bool(self._named(self._items(), "Button", "Stop", "Stop response"))

    def reply_after(self, prompt: str) -> str:
        texts = [" ".join(str(i.element_info.name or "").split()) for i in self._items()
                 if str(i.element_info.control_type) == "Text"]
        start = max((n for n, t in enumerate(texts) if prompt[:60] and prompt[:60] in t),
                    default=-1)
        if start < 0:
            return ""
        return clean_reply(texts[start + 1:])
