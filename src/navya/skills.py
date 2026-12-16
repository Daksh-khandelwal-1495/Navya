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
        ("workspace.list_files", "workspace.read_text_file", "workspace.create_text_file"),
        "The workspace files are already listed in the observations. To answer about a file, "
        "read it with workspace.read_text_file, then answer from its content. Create a file "
        "only when the user asks you to.",
    ),
    "web": Skill(
        "web",
        ("browser.read_page",),
        "Read the exact URL from the goal with browser.read_page, then answer from the page.",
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
        "4) The harness shows the window again; answer with the value on its display.",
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
_FILE = re.compile(r"\b[\w\-]+\.(txt|md)\b|\b(file|files|workspace|folder)\b", re.IGNORECASE)
_SCREEN = re.compile(r"\bscreen\b", re.IGNORECASE)
_TIME = re.compile(r"\b(time|date|today|clock)\b", re.IGNORECASE)


class KeywordRouter:
    """Deterministic routing by recognisable words."""

    def route(self, goal: str) -> Skill:
        if _URL.search(goal):
            return SKILLS["web"]
        if any(app in goal.casefold() for app in DEFAULT_APP_ALLOWLIST):
            return SKILLS["app"]
        if _FILE.search(goal):
            return SKILLS["files"]
        if _SCREEN.search(goal):
            return SKILLS["screen"]
        if _TIME.search(goal):
            return SKILLS["info"]
        return SKILLS["general"]
