"""Long-term memory: short facts the user asked Navya to remember, kept on this PC.

Only text from the user's own request can be stored (the tools are goal-bound), so a web
page or document Navya reads can never plant a "memory". Memories are recalled only when a
request asks for them, so they are not sent to a cloud model with unrelated tasks.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

_MAX_CHARS = 300
_STOP = frozenset(
    ["a", "an", "the", "is", "are", "was", "were", "be", "my", "me", "i", "you", "your", "of", "to", "in", "on", "at", "for", "and", "or", "what", "whats", "what's", "who", "whom", "which", "do", "does", "did", "about", "that", "this", "it", "remember", "recall", "forget", "know", "please", "tell"]
)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[\w']+", text.casefold()) if w not in _STOP}


class MemoryStore:
    """A small JSON list of facts, newest last, at most ``limit`` of them."""

    def __init__(self, path: Path, limit: int = 200) -> None:
        self.path, self.limit = path, limit
        self._lock = threading.Lock()

    def _load(self) -> list[str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = data.get("memories", []) if isinstance(data, dict) else []
        return [str(m) for m in items if isinstance(m, str)]

    def _save(self, items: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({"memories": items}, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)

    def remember(self, text: str) -> dict[str, Any]:
        fact = " ".join(text.split())
        if not fact:
            raise ValueError("Nothing to remember.")
        if len(fact) > _MAX_CHARS:
            raise ValueError(f"Memories are at most {_MAX_CHARS} characters.")
        with self._lock:
            items = self._load()
            same = [m for m in items if m.casefold() == fact.casefold()]
            kept = same[0] if same else fact
            items = ([m for m in items if m.casefold() != fact.casefold()] + [kept])[-self.limit:]
            self._save(items)
        return {"remembered": kept, "count": len(items)}

    def all(self) -> list[str]:
        return self._load()

    def recall(self, query: str = "") -> dict[str, Any]:
        items = self._load()
        wanted = _words(query)
        if not wanted:
            return {"memories": items[-20:]}
        scored = [(len(wanted & _words(m)), n, m) for n, m in enumerate(items)]
        hits = [m for score, _n, m in sorted(scored, key=lambda t: (-t[0], -t[1])) if score]
        return {"memories": hits[:20]}

    def forget(self, text: str) -> dict[str, Any]:
        needle = " ".join(text.split()).casefold()
        with self._lock:
            items = self._load()
            kept = [m for m in items if needle not in m.casefold()]
            self._save(kept)
        return {"forgotten": len(items) - len(kept)}


class RememberArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=_MAX_CHARS)


class RecallArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", max_length=500)


def register_memory_tools(registry: ToolRegistry, store: MemoryStore) -> None:
    registry.register(ToolDefinition(
        name="memory.remember",
        description="Remember a short fact for later tasks. The text must be the user's own "
                    "words from the request, e.g. \"my manager is Priya\".",
        input_model=RememberArguments,
        risk=RiskLevel.LOCAL_WRITE,
        handler=lambda a: store.remember(RememberArguments.model_validate(a).text),
        goal_bound_fields=("text",),
    ))
    registry.register(ToolDefinition(
        name="memory.recall",
        description="Look up remembered facts related to a query (empty query: the latest).",
        input_model=RecallArguments,
        risk=RiskLevel.READ_ONLY,
        handler=lambda a: store.recall(RecallArguments.model_validate(a).query),
    ))
    registry.register(ToolDefinition(
        name="memory.forget",
        description="Forget remembered facts containing this text (the user's own words).",
        input_model=RememberArguments,
        risk=RiskLevel.LOCAL_WRITE,
        handler=lambda a: store.forget(RememberArguments.model_validate(a).text),
        goal_bound_fields=("text",),
    ))
