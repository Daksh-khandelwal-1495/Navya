"""Tell me when...: quiet, read-only watches that tell you once and then stop.

"Tell me when Calculator shows 42", "Let me know when Notepad closes", "Tell me when report.txt
appears in my workspace". Each watch is a small check run every few seconds on a background
thread. It only reads (window text through the same private-window rules as everything else, or
whether a workspace file exists), never clicks or types, ends after its deadline, and at most
five run at once. The window that owns the watcher shows the notification.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

MAX_WATCHES = 5
DEFAULT_SECONDS = 30 * 60
MAX_SECONDS = 4 * 60 * 60
INTERVAL = 4.0

Check = Callable[[], tuple[bool, str]]
Notify = Callable[[str, str], None]


class WatchError(ValueError):
    pass


_DURATION = re.compile(r"for\s+(\d+)\s*(hours?|hrs?|h|minutes?|mins?|m)\b", re.IGNORECASE)


def parse_duration(words: str) -> float:
    """'for 2 hours' -> 7200 seconds; nothing -> 30 minutes; at most 4 hours."""

    match = _DURATION.search(words or "")
    if not match:
        return DEFAULT_SECONDS
    amount, unit = int(match.group(1)), match.group(2).casefold()
    seconds = amount * (3600 if unit.startswith("h") else 60)
    if not 60 <= seconds <= MAX_SECONDS:
        raise WatchError("Watch for between 1 minute and 4 hours.")
    return seconds


@dataclass
class Watch:
    description: str
    check: Check
    deadline: float
    id: int = field(default=0)


class Watcher:
    def __init__(self, notify: Notify | None = None,
                 clock: Callable[[], float] = time.monotonic, interval: float = INTERVAL) -> None:
        self.notify: Notify = notify or (lambda _title, _text: None)
        self.clock, self.interval = clock, interval
        self._watches: list[Watch] = []
        self._lock = threading.Lock()
        self._next_id = 1
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def add(self, watch: Watch) -> Watch:
        with self._lock:
            if len(self._watches) >= MAX_WATCHES:
                raise WatchError(f"Navya watches at most {MAX_WATCHES} things at once; say "
                                 "'stop watching' first.")
            watch.id, self._next_id = self._next_id, self._next_id + 1
            self._watches.append(watch)
        return watch

    def active(self) -> list[Watch]:
        with self._lock:
            return list(self._watches)

    def cancel_all(self) -> int:
        with self._lock:
            count, self._watches = len(self._watches), []
        return count

    def tick(self) -> None:
        """Run every check once; tell you about each watch that finished."""

        for watch in self.active():
            title = text = ""
            try:
                happened, _detail = watch.check()
                if happened:
                    title, text = "Happened", watch.description
                elif self.clock() >= watch.deadline:
                    title, text = "Stopped watching", (f"{watch.description}: it didn't happen "
                                                       "in time.")
            except Exception as exc:  # noqa: BLE001 - a broken check ends only its own watch
                title, text = "Stopped watching", f"{watch.description}: {exc}"
            if title:
                with self._lock:
                    if watch not in self._watches:
                        continue  # cancelled meanwhile
                    self._watches.remove(watch)
                try:
                    self.notify(title, text)
                except Exception:  # noqa: BLE001, S110 - the window may be closing
                    pass

    # ----- background thread ----------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="navya-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            if self.active():
                self.tick()


_SHARED: Watcher | None = None


def shared_watcher() -> Watcher:
    """The one watcher of this process (the desktop window sets where it notifies)."""

    global _SHARED
    if _SHARED is None:
        _SHARED = Watcher()
    return _SHARED


# ----- tools ----------------------------------------------------------------------
class StartWatchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["window_text", "window_closed", "window_opens", "file_appears"]
    target: str = Field(min_length=1, max_length=256)
    text: str = Field(default="", max_length=200)
    duration: str = Field(default="", max_length=40)


class _NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _texts(snapshot: dict[str, Any]) -> str:
    parts = [str(snapshot.get("window_title", ""))]
    for control in snapshot.get("controls", []):
        for key in ("name", "value", "text"):
            if control.get(key):
                parts.append(str(control[key]))
    return "\n".join(parts)


def _titles(desktop: Any) -> list[str]:
    return [str(w.get("title", "")) for w in desktop.list_windows()]


def make_watch(arguments: StartWatchArguments, desktop: Any, files: Any,
               clock: Callable[[], float]) -> Watch:
    target, deadline = arguments.target.strip(), clock() + parse_duration(arguments.duration)
    if arguments.kind == "window_text":
        wanted = arguments.text.strip()
        if not wanted:
            raise WatchError("Say what text to wait for, e.g. 'shows 42'.")
        desktop.read_window(target)  # refuses private or missing windows now, not later

        def shows() -> tuple[bool, str]:
            seen = _texts(desktop.read_window(target))
            return wanted.casefold() in seen.casefold(), ""

        return Watch(f"{target} shows “{wanted}”", shows, deadline)
    if arguments.kind == "window_closed":
        desktop.read_window(target)

        def closed() -> tuple[bool, str]:
            return not any(target.casefold() in t.casefold() for t in _titles(desktop)), ""

        return Watch(f"{target} closes", closed, deadline)
    if arguments.kind == "window_opens":
        def opened() -> tuple[bool, str]:
            return any(target.casefold() in t.casefold() for t in _titles(desktop)), ""

        return Watch(f"{target} opens", opened, deadline)
    path = files._resolve(target)
    shown = files._relative(path)

    def appears() -> tuple[bool, str]:
        return path.exists(), ""

    return Watch(f"{shown} appears in your workspace", appears, deadline)


def register_watch_tools(registry: ToolRegistry, watcher: Watcher, desktop: Any,
                         files: Any) -> None:
    def start(raw: Any) -> dict[str, Any]:
        arguments = StartWatchArguments.model_validate(raw)
        watch = watcher.add(make_watch(arguments, desktop, files, watcher.clock))
        watcher.start()
        minutes = round((watch.deadline - watcher.clock()) / 60)
        return {"watching": watch.description, "for_minutes": minutes,
                "note": "Navya tells you once it happens, while its window is open."}

    registry.register(ToolDefinition(
        name="watch.start",
        description="Tell the user when something happens: kind window_text (target window "
        "shows text), window_closed, window_opens, or file_appears (workspace path). Read-only; "
        "returns at once and notifies later. duration like 'for 2 hours' (default 30 min).",
        input_model=StartWatchArguments, risk=RiskLevel.READ_ONLY, handler=start,
    ))
    registry.register(ToolDefinition(
        name="watch.list", description="What Navya is watching for right now.",
        input_model=_NoArguments, risk=RiskLevel.READ_ONLY,
        handler=lambda _a: {"watching": [w.description for w in watcher.active()]},
    ))
    registry.register(ToolDefinition(
        name="watch.cancel", description="Stop all watches ('stop watching').",
        input_model=_NoArguments, risk=RiskLevel.READ_ONLY,
        handler=lambda _a: {"stopped": watcher.cancel_all()},
    ))
