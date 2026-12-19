"""Undo the last task: Navya journals every workspace change it makes and can put it back.

Workspace tools never overwrite, so each change has a clean reverse:
- a created file (or copy) is moved to Navya's undo folder, not deleted;
- a move is moved back, if the old name is still free;
- a created folder is removed only if it is empty.
Anything you changed since Navya made it is left alone and named in the report.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_KEEP = 20  # tasks remembered


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class Change:
    op: str  # created | copied | moved | folder
    path: str  # the file or folder Navya made (for moves: where it went)
    origin: str = ""  # moves: where it came from
    sha: str = ""


@dataclass
class UndoEntry:
    id: str
    goal: str
    changes: list[Change] = field(default_factory=list)
    undone: bool = False

    def describe(self) -> list[str]:
        lines = []
        for change in self.changes:
            if change.op == "folder":
                lines.append(f"Create folder {change.path}")
            elif change.op == "moved":
                lines.append(f"Move {change.origin} to {change.path}")
            elif change.op == "copied":
                lines.append(f"Copy to {change.path}")
            else:
                lines.append(f"Create {change.path}")
        return lines


class UndoJournal:
    def __init__(self, root: Path, store: Path) -> None:
        self.root, self.store = root.resolve(), store
        self._file = store / "undo.json"
        self._pending: list[Change] = []
        self._lock = threading.Lock()

    # ----- recording (called by the workspace tools) ----------------------
    def record(self, op: str, path: str, origin: str = "") -> None:
        target = self.root / path
        sha = digest(target) if target.is_file() else ""
        with self._lock:
            self._pending.append(Change(op, path, origin, sha))

    def finish(self, goal: str) -> UndoEntry | None:
        """Close the task: its changes become one undoable entry (None if nothing changed)."""

        with self._lock:
            changes, self._pending = self._pending, []
        if not changes:
            return None
        entry = UndoEntry(f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}",
                          " ".join(goal.split())[:200], changes)
        entries = [*self._load(), entry][-_KEEP:]
        self._save(entries)
        return entry

    # ----- reading ------------------------------------------------------------
    def _load(self) -> list[UndoEntry]:
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            return [UndoEntry(e["id"], e["goal"], [Change(**c) for c in e["changes"]],
                              bool(e.get("undone"))) for e in raw]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def _save(self, entries: list[UndoEntry]) -> None:
        self.store.mkdir(parents=True, exist_ok=True)
        self._file.write_text(json.dumps([asdict(e) for e in entries], indent=1), encoding="utf-8")

    def last(self) -> UndoEntry | None:
        """The most recent task that can still be undone."""

        entries = self._load()
        return entries[-1] if entries and not entries[-1].undone else None

    def get(self, entry_id: str) -> UndoEntry | None:
        return next((e for e in self._load() if e.id == entry_id), None)

    # ----- undoing --------------------------------------------------------------
    def undo(self, entry_id: str) -> list[str]:
        entries = self._load()
        entry = next((e for e in entries if e.id == entry_id), None)
        if entry is None:
            return ["Nothing to undo: that task is no longer in the journal."]
        if entry.undone:
            return ["That task was already undone."]
        report = [self._reverse(entry.id, change) for change in reversed(entry.changes)]
        entry.undone = True
        self._save(entries)
        return report

    def _unchanged(self, path: Path, sha: str) -> bool:
        return path.is_file() and (not sha or digest(path) == sha)

    def _reverse(self, entry_id: str, change: Change) -> str:
        target = self.root / change.path
        if change.op == "folder":
            if not target.exists():
                return f"Folder {change.path} is already gone."
            if any(target.iterdir()):
                return f"Folder {change.path} has other files in it now, so it was left alone."
            target.rmdir()
            return f"Removed the folder {change.path}."
        if not target.exists():
            return f"{change.path} is already gone."
        if not self._unchanged(target, change.sha):
            return f"{change.path} changed since Navya made it, so it was left alone."
        if change.op == "moved":
            back = self.root / change.origin
            if back.exists():
                return (f"{change.origin} exists again, so {change.path} was left alone "
                        "rather than moved back over it.")
            target.rename(back)
            return f"Moved {change.path} back to {change.origin}."
        kept = self.store / "trash" / entry_id / change.path
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), str(kept))
        return f"Removed {change.path} (a copy is kept in Navya's undo folder)."

    def as_data(self, entry: UndoEntry) -> dict[str, Any]:
        return {"id": entry.id, "goal": entry.goal, "changes": entry.describe()}
