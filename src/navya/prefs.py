"""Your saved choices for the desktop window: theme, custom instructions, auto-resume,
pointer speed, the brain you picked and whether you've seen the welcome. Kept in data/ui.json; a missing or broken file just means the defaults."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

THEMES = ("dark", "light")
POINTER_SPEEDS = {"instant": 0.0, "normal": 0.25, "slow": 0.7}  # seconds per glide
TEXT_SIZES = ("small", "normal", "large", "x-large")
BRAINS = ("Simple commands (no AI)", "Local AI agent", "Cloud AI agent")
_MAX_INSTRUCTIONS = 2000
_MAX_PRIVATE = 50


class Preferences:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.theme, self.instructions = "dark", ""
        self.auto_resume, self.pointer_speed = False, "normal"
        self.welcomed, self.mode = False, ""
        self.notifications = True
        self.private_apps: list[str] = []
        self.text_size = "normal"
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        if isinstance(saved, dict):
            self._apply(saved)

    def _apply(self, values: dict[str, Any]) -> None:
        if values.get("theme") in THEMES:
            self.theme = values["theme"]
        if isinstance(values.get("instructions"), str):
            self.instructions = values["instructions"].strip()[:_MAX_INSTRUCTIONS]
        if isinstance(values.get("auto_resume"), bool):
            self.auto_resume = values["auto_resume"]
        if values.get("pointer_speed") in POINTER_SPEEDS:
            self.pointer_speed = values["pointer_speed"]
        if isinstance(values.get("welcomed"), bool):
            self.welcomed = values["welcomed"]
        if isinstance(values.get("private_apps"), list):
            kept: list[str] = []
            for item in values["private_apps"][:_MAX_PRIVATE]:
                word = " ".join(str(item).split())[:120]
                if word and word.casefold() not in {k.casefold() for k in kept}:
                    kept.append(word)
            self.private_apps = kept
        if values.get("text_size") in TEXT_SIZES:
            self.text_size = values["text_size"]
        if isinstance(values.get("notifications"), bool):
            self.notifications = values["notifications"]
        if values.get("mode") in BRAINS:
            self.mode = values["mode"]

    def update(self, **values: Any) -> None:
        self._apply(values)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({
                "theme": self.theme, "instructions": self.instructions,
                "auto_resume": self.auto_resume, "pointer_speed": self.pointer_speed,
                "welcomed": self.welcomed, "mode": self.mode,
                "notifications": self.notifications, "private_apps": self.private_apps,
                "text_size": self.text_size,
            }, indent=2), encoding="utf-8")
        except OSError:
            pass  # a read-only data folder only loses the preference
