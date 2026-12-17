"""Send a WhatsApp message to your own chat ("Message yourself") and nobody else.

This is the only action in Navya that leaves the computer as a message. It has
no recipient argument at all; the tool proves the open chat is your own before
typing, the text must come from your own request, and every send needs a fresh
approval of the exact text.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel
from navya.tools.desktop import escape_keys

SELF_MESSAGE_TOOL = "messaging.whatsapp_to_self"
WHATSAPP_AUMID = "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"
_HEADER = re.compile(r"^Contact info (?P<name>.+) \(You\)$")
_MAX_CHARS = 500


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def looks_typed(seen: str, message: str) -> bool:
    """Whether OCR of the message box shows the message (allowing small OCR errors)."""

    wanted, found = _words(message), set(_words(seen))
    if not wanted or not found or _words(seen) == ["type", "a", "message"]:
        return False
    return sum(word in found for word in wanted) / len(wanted) >= 0.5


class MessagingError(ValueError):
    """The message was not sent (or could not be confirmed); never retried automatically."""


@dataclass(frozen=True, slots=True)
class ChatState:
    header: str  # e.g. "Contact info @Daksh.Kh (You)"
    texts: list[str]  # text labels in the open chat, e.g. "Message yourself"
    box: str  # message box label, e.g. "Type a message to @Daksh.Kh"


class WhatsAppBackend(Protocol):
    def ensure_open(self) -> None: ...
    def search(self, text: str) -> None: ...
    def results(self) -> list[str]: ...
    def open_result(self, name: str) -> None: ...
    def chat_state(self) -> ChatState: ...
    def type_and_send(self, text: str) -> None: ...
    def conversation(self) -> list[str]: ...


def clean_message(text: str) -> str:
    """One line of ordinary text, at most 500 characters."""

    text = text.strip()
    if not text or len(text) > _MAX_CHARS:
        raise MessagingError(f"A message must be 1 to {_MAX_CHARS} characters.")
    if any(unicodedata.category(ch) == "Cc" for ch in text):
        raise MessagingError("A message must be a single line without control characters.")
    return text


class WhatsAppSelfMessenger:
    """Finds your own chat, proves it is open, sends, and checks the message appears."""

    def __init__(
        self,
        app: WhatsAppBackend,
        search_name: str,
        wait: Callable[[], None] = lambda: time.sleep(0.8),
        checks: int = 8,
    ) -> None:
        self.app, self.search_name, self.wait, self.checks = app, search_name.strip(), wait, checks

    def _own_name(self, state: ChatState) -> str:
        match = _HEADER.match(state.header.strip())
        name = match.group("name") if match else ""
        # The header ("... (You)") and the "Message yourself" line identify your own chat.
        # The message box label varies (your name or your number), so it must only exist.
        if not name or "Message yourself" not in state.texts or not state.box.startswith("Type a message to "):
            raise MessagingError("The open chat is not your own chat; nothing was sent.")
        return name

    def send_to_self(self, text: str) -> dict[str, Any]:
        message = clean_message(text)
        if not self.search_name:
            raise MessagingError("Set NAVYA_WHATSAPP_SELF_NAME to the name you search to find your own chat.")
        self.app.ensure_open()
        self.app.search(self.search_name)
        self.wait()
        mine = next((r for r in self.app.results() if "(you)" in r.casefold()), None)
        if mine is None:
            raise MessagingError("Could not find your own chat; check NAVYA_WHATSAPP_SELF_NAME.")
        self.app.open_result(mine)
        self.wait()
        name = self._own_name(self.app.chat_state())
        self.app.type_and_send(message)
        for _ in range(self.checks):
            self.wait()
            if any(message in seen or (looks_typed(seen, message)
                   and len(_words(seen)) <= len(_words(message)) + 3)
                   for seen in self.app.conversation()):
                return {"sent_to": f"your own chat ({name})", "verified": True}
        raise MessagingError(
            "The message was typed and sent, but Navya could not confirm it appeared. "
            "Check WhatsApp before trying again."
        )


class PywinautoWhatsApp:
    """Drives WhatsApp Desktop through its accessibility tree."""

    def __init__(self, aumid: str = WHATSAPP_AUMID) -> None:
        self.aumid = aumid

    def _handle(self) -> int | None:
        from navya.tools.desktop import PywinautoBackend

        found = [w for w in PywinautoBackend().windows() if w.process.lower().startswith("whatsapp")]
        return found[0].handle if found else None

    def _window(self) -> Any:
        from pywinauto import Desktop  # type: ignore[import-untyped]

        handle = self._handle()
        if handle is None:
            raise MessagingError("WhatsApp is not open.")
        return Desktop(backend="uia").window(handle=handle)

    def _page(self) -> Any:
        return self._window().child_window(auto_id="RootWebArea", control_type="Document",
                                           found_index=0)

    def _items(self) -> list[Any]:
        return list(self._page().wrapper_object().descendants())

    def ensure_open(self) -> None:
        if self._handle() is None:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{self.aumid}"], shell=False)
            for _ in range(30):
                time.sleep(0.5)
                if self._handle() is not None:
                    break
        self._window().wrapper_object().set_focus()
        time.sleep(0.4)

    def search(self, text: str) -> None:
        # The search box loses its label once it holds text. It is then the unlabelled
        # box furthest left; the message box ("Type a message to ...") is never used here.
        boxes = [i for i in self._items() if str(i.element_info.control_type) == "Edit"
                 and str(i.element_info.name or "") in {"", "Search or start a new chat"}]
        if not boxes:
            raise MessagingError("Could not find WhatsApp's search box.")
        from pywinauto import keyboard

        box = min(boxes, key=lambda i: i.rectangle().left)
        box.click_input()
        time.sleep(0.3)
        keyboard.send_keys("^a{BACKSPACE}")
        keyboard.send_keys(escape_keys(text), with_spaces=True)
        time.sleep(1.5)  # results load as you type

    def results(self) -> list[str]:
        return [str(i.element_info.name) for i in self._items()
                if str(i.element_info.control_type) == "DataItem"]

    def open_result(self, name: str) -> None:
        item = next(i for i in self._items() if str(i.element_info.control_type) == "DataItem"
                    and str(i.element_info.name) == name)
        item.click_input()

    def chat_state(self) -> ChatState:
        header, texts, box = "", [], ""
        for item in self._items():
            kind, label = str(item.element_info.control_type), str(item.element_info.name or "")
            if kind == "Button" and label.startswith("Contact info "):
                header = label
            elif kind == "Text":
                texts.append(label)
            elif kind == "Edit" and label.startswith("Type a message to "):
                box = label
        return ChatState(header, texts, box)

    def _message_box(self) -> Any:
        return next(i for i in self._items() if str(i.element_info.control_type) == "Edit"
                    and str(i.element_info.name or "").startswith("Type a message to "))

    def _read_area(self, rect: Any, pad: int = 15) -> str:
        """Local OCR of a screen area (WhatsApp does not expose message text otherwise)."""

        from PIL import ImageGrab

        from navya.tools.ocr import windows_ocr_lines

        shot = ImageGrab.grab(bbox=(rect.left - 10, rect.top - pad, rect.right, rect.bottom + pad),
                              all_screens=True)
        shot = shot.resize((shot.width * 2, shot.height * 2))
        return " ".join(line.text for line in windows_ocr_lines(shot))

    def type_and_send(self, text: str) -> None:
        from pywinauto import keyboard

        box = self._message_box()
        box.click_input()
        time.sleep(0.3)
        # WhatsApp's web view ignores per-control typing; keystrokes after a click arrive.
        keyboard.send_keys(escape_keys(text), with_spaces=True)
        time.sleep(0.6)
        if not looks_typed(self._read_area(self._message_box().rectangle()), text):
            keyboard.send_keys("^a{BACKSPACE}")
            raise MessagingError("Typing did not reach WhatsApp's message box; nothing was sent.")
        keyboard.send_keys("{ENTER}")

    def conversation(self) -> list[str]:
        from PIL import ImageGrab

        from navya.tools.ocr import windows_ocr_lines

        names = [str(i.element_info.name or "") for i in self._items()]
        rect = self._window().wrapper_object().rectangle()
        shot = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True)
        return [*names, *(line.text for line in windows_ocr_lines(shot))]


class SelfMessageArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=_MAX_CHARS)


def register_messaging_tool(registry: ToolRegistry, service: WhatsAppSelfMessenger) -> None:
    """Register the self-message tool; policy must separately allow it by name."""

    registry.register(
        ToolDefinition(
            name=SELF_MESSAGE_TOOL,
            description="Send a WhatsApp message to your own chat (Message yourself). "
            "It cannot message anyone else.",
            input_model=SelfMessageArguments,
            risk=RiskLevel.EXTERNAL_SIDE_EFFECT,
            handler=lambda a: service.send_to_self(SelfMessageArguments.model_validate(a).text),
            timeout_seconds=60.0,
            goal_bound_fields=("text",),
        )
    )


def self_messaging_enabled() -> bool:
    return os.environ.get("NAVYA_WHATSAPP_SELF_MESSAGES") == "1"
