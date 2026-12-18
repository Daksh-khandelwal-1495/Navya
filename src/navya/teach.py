"""Teach by showing: turn what the user did once into a draft skill they review and enable.

The recorder (``navya.teach_recorder``) produces the events below. It never stores raw
keystrokes: typing is recorded only as a field's final text, read once when focus leaves
it, and only from fields that are not password fields in apps Navya may control. This
module is the testable core: it filters, cleans up and writes the draft.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from navya.skillpacks import SkillError, load_pack
from navya.tools.desktop import (
    APP_PROCESSES,
    BROWSER_PROCESSES,
    FORBIDDEN_PROCESSES,
    KEY_SEQUENCES,
    MESSAGING_PROCESSES,
)

TEACH_TOOLS = ("desktop.open_app", "desktop.inspect_window", "desktop.click", "desktop.click_text",
               "desktop.type_text", "desktop.press_keys")
_MAX_STEPS = 30
_NAVYA_PROCESSES = {"python.exe", "pythonw.exe", "navya.exe"}
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")


class TeachError(ValueError):
    """Nothing usable was taught; nothing was written."""


@dataclass(frozen=True, slots=True)
class Target:
    """The window and control an action landed on, as UI Automation reports it."""

    window_title: str
    process: str
    control_name: str
    control_type: str
    password: bool = False
    ocr_text: str = ""


@dataclass(frozen=True, slots=True)
class Clicked:
    target: Target


@dataclass(frozen=True, slots=True)
class Typed:
    """A field's final text, read once when the user left it."""

    target: Target
    text: str


@dataclass(frozen=True, slots=True)
class Pressed:
    target: Target  # the window that had focus; the control does not matter
    keys: tuple[str, ...]


Event = Clicked | Typed | Pressed


@dataclass(frozen=True, slots=True)
class DemoStep:
    kind: str  # click | type | keys
    window_title: str
    process: str
    control_name: str = ""
    text: str = ""
    keys: tuple[str, ...] = ()

    def describe(self) -> str:
        where = f" in {stable_title(self.window_title)}"
        if self.kind == "click":
            return f"click '{self.control_name}'{where}"
        if self.kind == "click_text":
            return f"click text '{self.control_name}'{where}"
        if self.kind == "type":
            return f"type '{self.text}' into '{self.control_name}'{where}"
        return f"press {' then '.join(self.keys)}{where}"


def _refusal(target: Target, private: Callable[[Target], bool] | None) -> str | None:
    process = target.process.casefold()
    if process in _NAVYA_PROCESSES and target.window_title.casefold().startswith("navya"):
        return "Navya itself"
    if process in MESSAGING_PROCESSES or process.startswith("whatsapp"):
        return "chat or mail app"
    if process in FORBIDDEN_PROCESSES:
        return "can run commands or change the system"
    if process in BROWSER_PROCESSES:
        return "your browser"
    if target.password:
        return "password field"
    if private is not None and private(target):
        return "private window"
    return None


def build_steps(
    events: list[Event], private: Callable[[Target], bool] | None = None
) -> tuple[list[DemoStep], list[str]]:
    """Clean steps from raw events, plus a note for each event left out (never its text)."""

    steps: list[DemoStep] = []
    skipped: list[str] = []
    for event in events:
        target = event.target
        reason = _refusal(target, private)
        ocr_label = target.ocr_text.strip() if isinstance(event, Clicked) else ""
        if reason is None and not isinstance(event, Pressed) and not target.control_name.strip() and not ocr_label:
            reason = "the control has no name"
        if reason is not None:
            kind = {Clicked: "click", Typed: "typing", Pressed: "key"}[type(event)]
            last = steps[-1] if steps else None
            if (isinstance(event, Typed) and last is not None and last.kind == "click"
                    and last.window_title == target.window_title
                    and last.control_name == target.control_name):
                steps.pop()  # the click only put focus in the field that was left out
            skipped.append(f"{kind} in {target.window_title or target.process} skipped: {reason}")
            continue
        last = steps[-1] if steps else None
        same_place = last is not None and last.window_title == target.window_title
        if isinstance(event, Clicked):
            if not target.control_name.strip():
                if last is not None and same_place and last.kind == "click_text" and last.control_name == ocr_label:
                    continue
                steps.append(DemoStep("click_text", target.window_title, target.process, ocr_label))
                continue
            if last is not None and same_place and last.kind == "click" and last.control_name == target.control_name:
                continue  # a double click is one step
            steps.append(DemoStep("click", target.window_title, target.process, target.control_name))
        elif isinstance(event, Typed):
            if not event.text:
                continue
            if last is not None and same_place and last.control_name == target.control_name and last.kind in ("click", "type"):
                steps.pop()  # clicking into the field, or typing it twice: the final text is enough
            steps.append(DemoStep("type", target.window_title, target.process, target.control_name,
                                  text=event.text))
        else:
            keys = tuple(k for k in event.keys if k in KEY_SEQUENCES)
            if not keys:
                continue
            if last is not None and same_place and last.kind == "keys" and len(last.keys) + len(keys) <= 10:
                steps[-1] = DemoStep("keys", target.window_title, target.process,
                                     keys=last.keys + keys)
            else:
                steps.append(DemoStep("keys", target.window_title, target.process, keys=keys))
    return steps, skipped


def stable_title(title: str) -> str:
    """'Week 51 - Timesheet' -> 'Timesheet': the app part survives a new document name."""

    return title.rsplit(" - ", 1)[-1].strip() if " - " in title else title.strip()


def param_name(control_name: str) -> str:
    words = re.findall(r"\b[a-z]+\b", control_name.casefold())
    return "_".join(words)[:30].strip("_") or "text"


def _builtin_app(process: str) -> str | None:
    return next((name for name, procs in APP_PROCESSES.items() if process.casefold() in procs), None)


def launches_for(
    steps: list[DemoStep], find_app: Callable[[str], tuple[str, str] | None]
) -> dict[str, tuple[str, str]]:
    """(app name, launch id) for each non-built-in app, from the Start menu if it is there."""

    apps: dict[str, tuple[str, str]] = {}
    for step in steps:
        process = step.process.casefold()
        if process in apps or _builtin_app(process) is not None:
            continue
        found = find_app(stable_title(step.window_title))
        apps[process] = found or (process.removesuffix(".exe"), process)
    return apps


def default_open_first(steps: list[DemoStep], open_before: Collection[str]) -> bool:
    """Open the app first if it was not already open when recording started."""

    return bool(steps) and steps[0].process.casefold() not in {p.casefold() for p in open_before}


def _toml(value: object) -> str:
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {_toml(v)}" for k, v in value.items()) + " }"
    return json.dumps(value, ensure_ascii=False)


def draft_taught_skill(
    name: str,
    description: str,
    steps: list[DemoStep],
    apps: dict[str, tuple[str, str]],
    literal: Collection[int] = (),
    open_first: bool = False,
) -> str:
    """skill.toml text with one recipe, ``replay``; typed values become parameters.

    ``apps`` maps each non-built-in process to (app name, launch id); ``literal`` holds the
    indexes of typing steps whose text stays fixed.
    """

    if not steps:
        raise TeachError("Nothing Navya may repeat was recorded, so no skill was made.")
    if len(steps) > _MAX_STEPS:
        raise TeachError(f"That was {len(steps)} steps; Navya keeps skills to {_MAX_STEPS}.")
    app_names: dict[str, str] = {}
    entries: list[str] = []
    for step in steps:
        process = step.process.casefold()
        if process in app_names:
            continue
        builtin = _builtin_app(process)
        if builtin is not None:
            app_names[process] = builtin
            continue
        if process not in apps:
            raise TeachError(f"Navya does not know how to start {step.process}; it was not saved.")
        app_label, launch = apps[process]
        app_names[process] = re.sub(r"[^a-z0-9]+", "-", app_label.casefold()).strip("-")[:31]
        entries += ["", "[[apps]]", f"name = {_toml(app_names[process])}",
                    f"launch = {_toml(launch)}", f"processes = {_toml([process])}",
                    "allow_input = true"]
    recipe_steps: list[dict[str, object]] = []
    if open_first:
        recipe_steps.append({"tool": "desktop.open_app",
                             "arguments": {"app": app_names[steps[0].process.casefold()]}})
    params: list[str] = []
    for index, step in enumerate(steps):
        title = stable_title(step.window_title)
        if step.kind == "click":
            recipe_steps.append({"tool": "desktop.click",
                                 "arguments": {"window_title": title, "control_name": step.control_name}})
        elif step.kind == "click_text":
            recipe_steps.append({"tool": "desktop.click_text",
                                 "arguments": {"window_title": title, "text": step.control_name}})
        elif step.kind == "type":
            text = step.text
            if index not in literal:
                base = param_name(step.control_name)
                param, number = base, 2
                while param in params:
                    param, number = f"{base}{number}", number + 1
                params.append(param)
                text = "{" + param + "}"
            recipe_steps.append({"tool": "desktop.type_text", "arguments": {
                "window_title": title, "control_name": step.control_name, "text": text}})
        else:
            recipe_steps.append({"tool": "desktop.press_keys",
                                 "arguments": {"window_title": title, "keys": list(step.keys)}})
    if len(params) > 5:
        raise TeachError("Skills take at most 5 values; keep some typed text as it is.")
    first_window = steps[0].window_title
    expect: list[str] = []
    for step in steps:
        if (step.window_title == first_window and step.kind in ("click", "type")
                and step.control_name and step.control_name not in expect and len(expect) < 5):
            expect.append(step.control_name)
    shown = "; ".join(s.describe() for s in steps)
    values = ", ".join(params) or "no values"
    playbook = (f"{description}. Use recipe.{name}.replay ({values}), filling each value from "
                f"the request. It repeats what you showed Navya: {shown}.")[:1900]
    lines = [
        f"# Taught by showing (`navya teach`) on {date.today().isoformat()}.",
        "# Review the steps, then enable it with: navya skills enable " + name,
        f"name = {_toml(name)}",
        f"description = {_toml(description[:200])}",
        f"triggers = {_toml([name.replace('-', ' ')])}",
        f"tools = {_toml(list(TEACH_TOOLS))}",
        f"expect = {_toml(expect)}",
        f"playbook = {_toml(playbook)}",
        *entries,
        "",
        "[[recipes]]",
        'name = "replay"',
        f"description = {_toml(description[:200])}",
        f"parameters = {_toml(params)}",
        "steps = [",
        *[f"  {_toml(step)}," for step in recipe_steps],
        "]",
        "",
    ]
    return "\n".join(lines)


def save_taught_skill(
    root: Path, name: str, description: str, steps: list[DemoStep],
    apps: dict[str, tuple[str, str]], literal: Collection[int] = (), open_first: bool = False,
) -> Path:
    """Write skills/<name>/skill.toml; it stays disabled until ``navya skills enable``."""

    if not _NAME.match(name):
        raise TeachError("Name the skill with lowercase letters, digits and dashes, e.g. log-hours.")
    folder = root / name
    if folder.exists():
        raise TeachError(f"A skill folder {name!r} already exists; it was not changed.")
    text = draft_taught_skill(name, description, steps, apps, literal, open_first)
    folder.mkdir(parents=True)
    (folder / "skill.toml").write_text(text, encoding="utf-8")
    try:
        load_pack(folder, set(TEACH_TOOLS))
    except SkillError as exc:
        shutil.rmtree(folder)
        raise TeachError(f"The draft was not valid and was removed: {exc}") from exc
    return folder
