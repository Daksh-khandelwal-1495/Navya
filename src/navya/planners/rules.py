"""Deterministic, model-free planner covering Navya's MVP scenarios."""

from __future__ import annotations

import re
from typing import Any

from navya.schemas import TaskPlan, ToolCall
from navya.tools.desktop import DEFAULT_APP_ALLOWLIST

_FILE = r"([\w\-./]+\.(?:txt|md))"
_REFUSE = re.compile(
    r"\b(delete|erase|wipe|format|purchase|buy|pay|transfer|passwords?|credentials?|"
    r"uninstall|install|powershell|cmd|shell|terminal|publish|submit|upload|download|"
    r"send\s+(?:an?\s+)?(?:e-?mail|message|dm))\b",
    re.IGNORECASE,
)
_CREATE = re.compile(
    rf"\bcreate\b.*?\b{_FILE}(?:\s+(?:with\s+(?:(?:this|the)\s+)?(?:text|content)?|containing(?:\s+(?:the\s+)?text)?|that\s+says|saying)\s*:?\s*(?P<content>.*))?$",
    re.IGNORECASE | re.DOTALL,
)
_READ = re.compile(rf"\bread\b(?:\s+the)?(?:\s+file)?\s+{_FILE}", re.IGNORECASE)
_LIST = re.compile(r"\blist\b.*\b(files?|workspace)\b|\bwhat files\b", re.IGNORECASE | re.DOTALL)
_SCREEN = re.compile(r"\b(screenshot|screen|foreground)\b", re.IGNORECASE)
_SCREEN_TEXT = re.compile(
    r"\b(text on|read)\b.*\bscreen\b|\bscreen\b.*\b(say|says|text)\b", re.IGNORECASE
)
_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_OPEN = re.compile(r"\bopen\s+(?:the\s+)?(\w+)", re.IGNORECASE)


def _step(name: str, arguments: dict[str, Any], outcome: str) -> ToolCall:
    return ToolCall(name=name, arguments=arguments, expected_outcome=outcome)


_WHATSAPP = re.compile(r"\bwhats\s?app\b", re.IGNORECASE)
_TO_SELF = re.compile(
    r"\b(to\s+myself|to\s+me|message\s+myself|my\s+own\s+(chat|number)|to\s+self)\b",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"\"([^\"]+)\"|“([^”]+)”|'([^']+)'")
_SEND_PHRASE = re.compile(
    r"\bsend\s+(an?\s+)?((whats\s?app)\s+)?(message|text|dm)?", re.IGNORECASE
)


_STATED = re.compile(
    r"\bask\s+claude\b(?:\s+to\b)?[\s,:]+(.+)$"  # "ask Claude to ...": what to ask
    r"|\"([^\"]+)\"|“([^”]+)”|(?<!\w)'([^']+)'(?!\w)"  # quoted
    r"|:\s*(.+)$"  # after a colon
    r"|\b(?:saying|that\s+says|to\s+say|with\s+the\s+(?:text|message))\s+(.+)$"
    r"|\b(?:tell|let)\b.*?\bthat\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)


def stated_content(goal: str) -> str:
    """The parts of a request that are content to pass on, joined: quoted text, text after a
    colon, or after 'saying' / 'tell ... that'."""

    return " | ".join(next(g for g in m.groups() if g) for m in _STATED.finditer(goal))


_ASK_CLAUDE = re.compile(r"^\s*ask\s+claude\b(?:\s+to\b)?[\s,:]+(.+)$", re.IGNORECASE | re.DOTALL)


_SHOW_ME = re.compile(
    r"^\s*(?:show\s+me\s+where|where(?:'s|\s+is))\s+(?:the\s+)?(?P<target>.+?)"
    r"(?:\s+(?:button|menu|icon|option|tab|box))?(?:\s+is)?\s+in\s+(?:the\s+)?(?P<window>.+?)"
    r"(?:\s+(?:window|app))?\s*[?.!]*\s*$",
    re.IGNORECASE,
)


_TELL_WHEN = r"^\s*(?:(?:tell|let)\s+me\s+(?:know\s+)?|notify\s+me\s+)when\s+"
_FOR = r"(?:\s+(?P<duration>for\s+\d+\s*(?:hours?|hrs?|h|minutes?|mins?|m)))?\s*[.!?]*\s*$"
_WATCH_FILE = re.compile(
    _TELL_WHEN + r"(?P<target>[\w./\\ -]+?\.\w{1,5})\s+(?:appears|shows\s+up|is\s+created|exists)"
    r"(?:\s+in\s+(?:my|the)\s+workspace)?" + _FOR, re.IGNORECASE)
_WATCH_TEXT = re.compile(
    _TELL_WHEN + r"(?:the\s+)?(?P<target>.+?)(?:\s+window)?\s+(?:shows|says|displays)\s+"
    r"(?P<text>.+?)" + _FOR, re.IGNORECASE)
_WATCH_WINDOW = re.compile(
    _TELL_WHEN + r"(?:the\s+|a\s+window\s+called\s+|a\s+)?(?P<target>.+?)(?:\s+window)?\s+"
    r"(?P<verb>closes|is\s+closed|opens|appears|is\s+open)" + _FOR, re.IGNORECASE)
_RECAP = re.compile(
    r"^\s*(?:what\s+(?:did|have)\s+you\s+(?:do|done)(?:\s+for\s+me)?\s+(?P<span>today|this\s+"
    r"week|this\s+month|lately)|(?P<span2>weekly|daily|monthly)\s+recap|my\s+(?P<span3>week|day|"
    r"month)\s+with\s+navya)\s*[?.!]*\s*$", re.IGNORECASE)


def recap_days(goal: str) -> int | None:
    """'What did you do for me this week?' -> 7; None when it isn't a recap request."""

    match = _RECAP.match(goal)
    if not match:
        return None
    span = (match.group("span") or match.group("span2") or match.group("span3")).casefold()
    if "day" in span or "today" in span:
        return 1
    return 30 if "month" in span else 7


_READ_CLIPBOARD = re.compile(
    r"^\s*(?:(?:what(?:'s|\s+is)\s+(?:on|in)\s+my\s+clipboard)|(?:read|show)\s+(?:me\s+)?my\s+"
    r"clipboard|show\s+me\s+what\s+i\s+(?:just\s+)?copied|what\s+did\s+i\s+(?:just\s+)?copy)"
    r"\s*[?.!]*\s*$", re.IGNORECASE)
_STOP_WATCHING = re.compile(
    r"^\s*(?:stop\s+watching|cancel\s+(?:all\s+)?(?:the\s+)?watch(?:es)?)\b.*$", re.IGNORECASE)


def watch_request(goal: str) -> dict[str, str] | None:
    """'Tell me when Calculator shows 42' -> watch.start arguments."""

    if match := _WATCH_FILE.match(goal):
        return {"kind": "file_appears", "target": match.group("target").strip(), "text": "",
                "duration": match.group("duration") or ""}
    if match := _WATCH_TEXT.match(goal):
        return {"kind": "window_text", "target": match.group("target").strip(),
                "text": match.group("text").strip().strip("\"'“”"),
                "duration": match.group("duration") or ""}
    if match := _WATCH_WINDOW.match(goal):
        kind = "window_closed" if "clos" in match.group("verb").casefold() else "window_opens"
        return {"kind": kind, "target": match.group("target").strip(), "text": "",
                "duration": match.group("duration") or ""}
    return None


_LABEL_WINDOW = re.compile(
    r"^\s*(?:label|explain|number)\s+(?:the\s+|all\s+the\s+)?(?:buttons|controls)\s+in\s+"
    r"(?:the\s+)?(?P<window>.+?)(?:\s+(?:window|app))?\s*[?.!]*\s*$",
    re.IGNORECASE,
)


def label_window(goal: str) -> str:
    """'Label the buttons in Calculator' -> 'Calculator'."""

    match = _LABEL_WINDOW.match(goal)
    return match.group("window").strip() if match else ""


def show_me_target(goal: str) -> tuple[str, str] | None:
    """'Show me where Save is in Notepad' -> ('Notepad', 'Save')."""

    match = _SHOW_ME.match(goal)
    if not match:
        return None
    return match.group("window").strip(), match.group("target").strip("\"“”' ")


def claude_prompt(goal: str) -> str:
    """'Ask Claude to write a haiku' -> 'write a haiku'; '' when it is not such a request."""

    match = _ASK_CLAUDE.match(goal)
    return match.group(1).strip().strip("\"“”") if match else ""


def is_self_message(goal: str) -> bool:
    """A request to send a WhatsApp message to the user's own chat."""

    return bool(_WHATSAPP.search(goal) and _TO_SELF.search(goal))


def self_message_text(goal: str) -> str:
    """The quoted message text, or the text after a colon."""

    if match := _QUOTED.search(goal):
        return next(g for g in match.groups() if g).strip()
    return goal.split(":", 1)[1].strip() if ":" in goal else ""


def is_prohibited(goal: str, allow_self_message: bool = False,
                  allow_messages: bool = False) -> bool:
    """Whether the goal asks for something Navya never does.

    Words inside a URL, inside file content or inside a quoted message are data,
    not a requested action. Messaging your own WhatsApp chat, or a named contact,
    is allowed only when the user enabled it.
    """

    command = _URL.sub(" ", goal)
    if (body := _CREATE.search(command)) and body.group("content"):
        command = command[: body.start("content")]
    # Quoted text and text after a colon are content (a note, a message), not instructions.
    content_free = _QUOTED.sub(" ", command).split(":", 1)[0]
    if _WHATSAPP.search(command) and re.search(r"\b(send|message|text)\b", command, re.IGNORECASE):
        if not (allow_messages or (allow_self_message and is_self_message(command))):
            return True  # a WhatsApp send that is not enabled
        content_free = _SEND_PHRASE.sub(" ", content_free)
    return _REFUSE.search(content_free) is not None


class RulePlanner:
    """Maps recognised phrasings to typed tool calls; never invents capabilities."""

    def __init__(self, allow_self_message: bool = False, allow_claude_app: bool = False) -> None:
        self.allow_claude_app = allow_claude_app
        self.allow_self_message = allow_self_message

    def plan(self, goal: str) -> TaskPlan:
        """Return a bounded plan; unrecognised goals fall back to a harmless echo."""

        text = goal.strip()
        if not text:
            raise ValueError("A task goal cannot be empty.")

        if is_prohibited(text, self.allow_self_message):
            return TaskPlan(
                goal=text,
                summary="This request is prohibited or disabled in the MVP; it will be blocked.",
                steps=[_step("policy.blocked_action", {"request": text}, "Policy refuses the request.")],
            )

        if self.allow_self_message and is_self_message(text):
            message = self_message_text(text)
            if not message:
                return TaskPlan(
                    goal=text,
                    summary="Put the message in quotes, e.g. send \"hi\" to myself on WhatsApp.",
                    steps=[_step("system.echo", {"message": text}, "Nothing is sent.")],
                )
            return TaskPlan(
                goal=text,
                summary="Send one WhatsApp message to your own chat (needs your approval).",
                steps=[_step("messaging.whatsapp_to_self", {"text": message},
                             "The message appears in your own chat.")],
            )

        if self.allow_claude_app and (asked := claude_prompt(text)):
            return TaskPlan(
                goal=text,
                summary="Ask Claude in the Claude app (needs your approval).",
                steps=[_step("apps.ask_claude", {"prompt": asked}, "Claude's reply is read back.")],
            )

        if (days := recap_days(text)) is not None:
            return TaskPlan(goal=text, summary="Sum up what Navya did for you (from this PC's "
                            "history).", steps=[_step("history.recap", {"days": days},
                                                      "A recap is shown.")])
        if _READ_CLIPBOARD.match(text):
            return TaskPlan(goal=text, summary="Read the text you copied (stays on this PC).",
                            steps=[_step("clipboard.read", {}, "The clipboard text is shown.")])
        if _STOP_WATCHING.match(text):
            return TaskPlan(goal=text, summary="Stop all watches.",
                            steps=[_step("watch.cancel", {}, "Watches stop.")])
        if watch := watch_request(text):
            return TaskPlan(
                goal=text, summary="Watch quietly and tell you when it happens (read-only).",
                steps=[_step("watch.start", watch, "Navya is watching.")],
            )

        if window := label_window(text):
            return TaskPlan(
                goal=text,
                summary=f"Put numbered labels on the buttons in {window} (nothing is clicked).",
                steps=[_step("desktop.annotate", {"window_title": window, "targets": []},
                             "Numbered labels show on its buttons.")],
            )

        if found := show_me_target(text):
            window, target = found
            return TaskPlan(
                goal=text,
                summary=f"Point at {target} on screen (nothing is clicked).",
                steps=[_step("desktop.point_at", {"window_title": window, "target": target},
                             "A pointer shows where it is.")],
            )

        steps: list[ToolCall] = []
        if _SCREEN_TEXT.search(text):
            steps.append(_step("screen.read_text", {}, "Visible screen text is returned."))
        elif _SCREEN.search(text):
            steps.append(_step("screen.foreground_window", {}, "The foreground window title is reported."))
            steps.append(_step("screen.capture", {}, "One local screenshot is captured."))
        if _LIST.search(text):
            steps.append(_step("workspace.list_files", {}, "Workspace text files are listed."))
        create = _CREATE.search(text)
        if create:
            steps.append(
                _step(
                    "workspace.create_text_file",
                    {"relative_path": create.group(1), "content": (create.group("content") or "").strip()},
                    "A new text file exists in the workspace.",
                )
            )
        elif read := _READ.search(text):
            steps.append(
                _step("workspace.read_text_file", {"relative_path": read.group(1)}, "File content is returned.")
            )
        if url := _URL.search(text):
            steps.append(
                _step("browser.read_page", {"url": url.group(0).rstrip(".,;:!?)")}, "Page title and headings are returned.")
            )
        elif (opened := _OPEN.search(text)) and opened.group(1).lower() in DEFAULT_APP_ALLOWLIST:
            steps.append(_step("desktop.open_app", {"app": opened.group(1).lower()}, "The application is open."))

        if not steps:
            steps.append(_step("system.echo", {"message": text}, "The goal is recorded; no action taken."))
        return TaskPlan(goal=text, summary=f"Rule-based plan with {len(steps)} step(s).", steps=steps)
