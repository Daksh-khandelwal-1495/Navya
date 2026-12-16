"""Skills narrow what a model sees: one routed skill, its tools and a short playbook.

A router decides the skill. The default is keyword rules; a small decision model
(for example a classifier) can replace it by implementing ``Router``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from navya.tools.desktop import DEFAULT_APP_ALLOWLIST


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    tools: tuple[str, ...]  # empty means every tool
    playbook: str


SKILLS: dict[str, Skill] = {
    "files": Skill(
        "files",
        (
            "workspace.list_files",
            "workspace.read_text_file",
            "workspace.search_text",
            "workspace.create_text_file",
            "workspace.create_folder",
            "workspace.copy_file",
            "workspace.move_file",
            "workspace.open_in_explorer",
        ),
        "The workspace files and folders are already listed in the observations. Read a file "
        "with workspace.read_text_file; find text across files with workspace.search_text. "
        "Create files or folders, copy, move or rename only when the user asks. Paths are "
        "relative to the workspace, e.g. archive/notes.md. To show a folder to the user, use "
        "workspace.open_in_explorer.",
    ),
    "web": Skill(
        "web",
        ("browser.read_page", "browser.follow_link"),
        "Read the exact URL from the goal with browser.read_page. To open a link on that page, "
        "use browser.follow_link with the same URL and the link's text from the page's links. "
        "Answer only from page content.",
    ),
    "app": Skill(
        "app",
        (
            "desktop.open_app",
            "desktop.inspect_window",
            "desktop.click",
            "desktop.click_sequence",
            "desktop.enter_on_keypad",
            "desktop.type_text",
        ),
        "1) Open the app with desktop.open_app. 2) The harness then shows the window's display "
        "and control names. 3) For arithmetic, use ONE desktop.enter_on_keypad step with the "
        "whole expression ending in =, e.g. keys \"12*3=\". For other buttons, use "
        "desktop.click_sequence with exact control names. "
        "4) The harness shows the window again; answer with the value on its display. "
        "To write in Notepad, use desktop.type_text with the control named Text editor. "
        "Open each app you need with its own desktop.open_app step.",
    ),
    "screen": Skill(
        "screen",
        ("screen.read_text", "screen.foreground_window"),
        "Use screen.read_text once, then answer from the text it returns.",
    ),
    "info": Skill("info", ("system.time",), "Use system.time, then answer."),
    "general": Skill("general", (), "Use the fewest tools that answer the goal."),
}


class Router(Protocol):
    def route(self, goal: str) -> Skill:
        """Pick the one skill this goal needs."""


_URL = re.compile(r"https?://", re.IGNORECASE)
_FILE = re.compile(
    r"\b[\w\-]+\.(txt|md)\b|\b(file|files|workspace|folders?|explorer|rename|copy|move)\b",
    re.IGNORECASE,
)
_SCREEN = re.compile(r"\bscreen\b", re.IGNORECASE)
_TIME = re.compile(r"\b(time|date|today|clock)\b", re.IGNORECASE)


def combine(skills: list[Skill]) -> Skill:
    """One skill offering the tools and instructions of several."""

    if not skills:
        return SKILLS["general"]
    if len(skills) == 1:
        return skills[0]
    tools = tuple(dict.fromkeys(t for skill in skills for t in skill.tools))
    playbook = "\n".join(f"For the {s.name} part: {s.playbook}" for s in skills)
    return Skill("+".join(s.name for s in skills), tools, playbook)


class KeywordRouter:
    """Deterministic routing by recognisable words; several matches are combined."""

    def route(self, goal: str) -> Skill:
        matched = []
        if _URL.search(goal):
            matched.append(SKILLS["web"])
        if any(app in goal.casefold() for app in DEFAULT_APP_ALLOWLIST):
            matched.append(SKILLS["app"])
        if _FILE.search(goal):
            matched.append(SKILLS["files"])
        if _SCREEN.search(goal):
            matched.append(SKILLS["screen"])
        if _TIME.search(goal) and not matched:
            matched.append(SKILLS["info"])
        return combine(matched)
