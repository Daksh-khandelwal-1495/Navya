"""User-installed skills: declarative packs of triggers, instructions, apps and recipes.

A skill is a folder ``skills/<name>/`` holding ``skill.toml`` (and optionally
``playbook.md``). It contains no code. It can only point at tools Navya already
has, add apps under the same window-ownership rules as built-in apps, and define
recipes: fixed sequences of existing tool steps. Every step still goes through
policy, approval and audit. A skill does nothing until the user enables it, and
editing it afterwards disables it until it is enabled again.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from navya.planners.model import ToolInfo
from navya.schemas import ToolCall
from navya.tools.desktop import DEFAULT_APP_ALLOWLIST, FORBIDDEN_PROCESSES

_NAME = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
_APP_NAME = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_RECIPE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
_PARAM = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_EXE = re.compile(r"^[A-Za-z0-9][\w\-. ]{0,60}\.exe$")
# Start-menu app ids: Store apps (Package!App) and desktop programs ({folder-guid}\path\app.exe).
_AUMID = re.compile(r"^shell:AppsFolder\\(\{[0-9A-Fa-f\-]{36}\}|[\w.\-]+)(\\[\w .\-]+)*(![\w.\-]+)?$")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_FORBIDDEN = FORBIDDEN_PROCESSES
_MAX_PLAYBOOK = 4_000
_MAX_STEPS = 10


class SkillError(ValueError):
    """A skill folder is invalid; it is not loaded."""


@dataclass(frozen=True, slots=True)
class SkillApp:
    name: str
    launch: str  # a bare program name like spotify.exe, or shell:AppsFolder\<app id>
    processes: frozenset[str]  # executables allowed to own its windows (lower case)
    allow_input: bool


@dataclass(frozen=True, slots=True)
class RecipeStep:
    tool: str
    arguments: dict[str, str | list[str]]  # lists (e.g. keys) are fixed, never filled in


@dataclass(frozen=True, slots=True)
class Recipe:
    name: str
    description: str
    parameters: tuple[str, ...]
    steps: tuple[RecipeStep, ...]


@dataclass(frozen=True, slots=True)
class SkillPack:
    name: str
    description: str
    triggers: tuple[str, ...]
    tools: tuple[str, ...]
    playbook: str
    apps: tuple[SkillApp, ...] = ()
    recipes: tuple[Recipe, ...] = ()
    digest: str = ""
    path: Path = field(default_factory=Path)
    expect: tuple[str, ...] = ()  # control names a smoke test expects to find

    def recipe_tools(self) -> list[ToolInfo]:
        """Recipes as tools the model can choose, named recipe.<skill>.<recipe>."""

        return [
            ToolInfo(f"recipe.{self.name}.{r.name}", r.description, dict.fromkeys(r.parameters, "string"))
            for r in self.recipes
        ]


def _text(data: dict[str, Any], key: str, limit: int, required: bool = True) -> str:
    value = data.get(key, "")
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise SkillError(f"'{key}' must be text of at most {limit} characters.")
    return value.strip()


def _strings(value: Any, key: str, most: int) -> list[str]:
    if not isinstance(value, list) or len(value) > most or not all(isinstance(v, str) for v in value):
        raise SkillError(f"'{key}' must be a list of at most {most} text items.")
    return [v.strip() for v in value]


def _app(raw: Any) -> SkillApp:
    if not isinstance(raw, dict):
        raise SkillError("Each [[apps]] entry must be a table.")
    name = _text(raw, "name", 31)
    if not _APP_NAME.match(name):
        raise SkillError(f"App name {name!r} must be lowercase letters, digits or dashes.")
    if name in DEFAULT_APP_ALLOWLIST:
        raise SkillError(f"App {name!r} is built-in and cannot be redefined by a skill.")
    launch = _text(raw, "launch", 200)
    if not (_EXE.match(launch) or _AUMID.match(launch)):
        raise SkillError(f"App launch {launch!r} must be a program name like app.exe or a "
                         "shell:AppsFolder app id.")
    parts = launch.split("\\")
    if any(part.strip() in {".", ".."} for part in parts):
        raise SkillError("App launch ids cannot contain '..'.")
    if parts[-1].lower() in _FORBIDDEN or launch.lower() in _FORBIDDEN:
        raise SkillError(f"{parts[-1]} can run commands or change the system; it cannot be a skill app.")
    processes = frozenset(p.lower() for p in _strings(raw.get("processes"), "processes", 5))
    if not processes or not all(_EXE.match(p) for p in processes):
        raise SkillError("Apps must list the program names (.exe) that own their windows.")
    if processes & _FORBIDDEN:
        raise SkillError(f"{sorted(processes & _FORBIDDEN)} cannot be skill apps.")
    allow_input = raw.get("allow_input", False)
    if not isinstance(allow_input, bool):
        raise SkillError("'allow_input' must be true or false.")
    return SkillApp(name, launch, processes, allow_input)


def _fixed_list(value: Any) -> bool:
    """A short list of text with no {placeholders}, like the keys of desktop.press_keys."""

    return (isinstance(value, list) and 1 <= len(value) <= 10
            and all(isinstance(v, str) and 0 < len(v) <= 40 and not _PLACEHOLDER.search(v)
                    for v in value))


def _recipe(raw: Any, known_tools: set[str]) -> Recipe:
    if not isinstance(raw, dict):
        raise SkillError("Each [[recipes]] entry must be a table.")
    name = _text(raw, "name", 31)
    if not _RECIPE.match(name):
        raise SkillError(f"Recipe name {name!r} must be lowercase letters, digits or underscores.")
    params = _strings(raw.get("parameters", []), "parameters", 5)
    if not all(_PARAM.match(p) for p in params):
        raise SkillError("Recipe parameter names must be lowercase words.")
    raw_steps = raw.get("steps")
    if not isinstance(raw_steps, list) or not 1 <= len(raw_steps) <= _MAX_STEPS:
        raise SkillError(f"A recipe needs 1 to {_MAX_STEPS} steps.")
    steps = []
    for item in raw_steps:
        tool = item.get("tool") if isinstance(item, dict) else None
        if not isinstance(tool, str) or tool not in known_tools:
            raise SkillError(f"Recipe {name!r} uses an unknown tool: {tool!r}.")
        if tool.startswith("policy."):
            raise SkillError("Skills cannot use policy tools.")
        arguments = item.get("arguments", {})
        if not isinstance(arguments, dict) or not all(
            isinstance(k, str) and (isinstance(v, str) or _fixed_list(v))
            for k, v in arguments.items()
        ):
            raise SkillError(f"Recipe {name!r} step arguments must be text or fixed lists of text.")
        for value in arguments.values():
            if isinstance(value, list):
                continue
            for used in _PLACEHOLDER.findall(value):
                if used not in params:
                    raise SkillError(f"Recipe {name!r} uses an undeclared parameter {{{used}}}.")
        steps.append(RecipeStep(tool, dict(arguments)))
    return Recipe(name, _text(raw, "description", 200), tuple(params), tuple(steps))


def load_pack(folder: Path, known_tools: set[str]) -> SkillPack:
    """Read and validate one skill folder."""

    manifest = folder / "skill.toml"
    playbook_file = folder / "playbook.md"
    try:
        raw_bytes = manifest.read_bytes()
        data = tomllib.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise SkillError(f"{folder.name}: cannot read skill.toml ({exc}).") from exc
    name = _text(data, "name", 40)
    if not _NAME.match(name):
        raise SkillError(f"Skill name {name!r} must be lowercase letters, digits or dashes.")
    if name != folder.name:
        raise SkillError(f"Skill {name!r} must live in a folder named {name!r}.")
    playbook_bytes = playbook_file.read_bytes() if playbook_file.is_file() else b""
    playbook = playbook_bytes.decode("utf-8").strip() or _text(data, "playbook", _MAX_PLAYBOOK, False)
    if len(playbook) > _MAX_PLAYBOOK:
        raise SkillError(f"The playbook must be at most {_MAX_PLAYBOOK} characters.")
    triggers = tuple(t.lower() for t in _strings(data.get("triggers"), "triggers", 20))
    if not triggers or not all(2 <= len(t) <= 60 for t in triggers):
        raise SkillError("'triggers' needs 1 to 20 phrases of 2 to 60 characters.")
    tools = _strings(data.get("tools", []), "tools", 20)
    for tool in tools:
        if tool.startswith("policy."):
            raise SkillError("Skills cannot use policy tools.")
        if tool not in known_tools:
            raise SkillError(f"Skill {name!r} lists an unknown tool: {tool!r}.")
    apps = tuple(_app(a) for a in data.get("apps", []))
    recipes = tuple(_recipe(r, known_tools) for r in data.get("recipes", []))
    expect = tuple(_strings(data.get("expect", []), "expect", 10))
    digest = hashlib.sha256(raw_bytes + b"\0" + playbook_bytes).hexdigest()
    return SkillPack(name, _text(data, "description", 300), triggers, tuple(tools), playbook,
                     apps, recipes, digest, folder, expect)


def discover(root: Path, known_tools: set[str]) -> tuple[list[SkillPack], list[str]]:
    """Load every skill folder; invalid ones are reported, not loaded."""

    packs: list[SkillPack] = []
    problems: list[str] = []
    if not root.is_dir():
        return packs, problems
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        try:
            packs.append(load_pack(folder, known_tools))
        except SkillError as exc:
            problems.append(f"{folder.name}: {exc}")
    return packs, problems


def expand(pack: SkillPack, recipe_name: str, arguments: dict[str, Any]) -> list[ToolCall]:
    """The recipe's steps with parameters filled in."""

    recipe = next((r for r in pack.recipes if r.name == recipe_name), None)
    if recipe is None:
        raise SkillError(f"Skill {pack.name!r} has no recipe {recipe_name!r}.")
    if set(arguments) != set(recipe.parameters):
        raise SkillError(f"Recipe {recipe_name!r} needs exactly: {', '.join(recipe.parameters) or 'nothing'}.")
    values = {k: str(v) for k, v in arguments.items()}
    if any(len(v) > 1_000 for v in values.values()):
        raise SkillError("Recipe values must be at most 1000 characters.")
    return [
        ToolCall(
            name=step.tool,
            arguments={k: list(v) if isinstance(v, list)
                       else _PLACEHOLDER.sub(lambda m: values[m.group(1)], v)
                       for k, v in step.arguments.items()},
            expected_outcome=f"Step of recipe {pack.name}.{recipe.name}.",
            fixed_fields=tuple(k for k, v in step.arguments.items()
                               if isinstance(v, list) or not _PLACEHOLDER.search(v)),
        )
        for step in recipe.steps
    ]


class SkillTrust:
    """Which skills the user enabled, pinned to the exact files they enabled."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _load(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            enabled = data.get("enabled", {})
            return {str(k): str(v) for k, v in enabled.items()} if isinstance(enabled, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, enabled: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"enabled": enabled}, indent=2), encoding="utf-8")

    def status(self, pack: SkillPack) -> str:
        pinned = self._load().get(pack.name)
        if pinned is None:
            return "disabled"
        return "enabled" if pinned == pack.digest else "changed"

    def enable(self, pack: SkillPack) -> None:
        self._save({**self._load(), pack.name: pack.digest})

    def disable(self, name: str) -> None:
        enabled = self._load()
        enabled.pop(name, None)
        self._save(enabled)
