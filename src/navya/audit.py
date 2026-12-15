"""Sanitized append-only JSONL audit logging."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from navya.schemas import AuditEvent

_SECRET_MARKERS = (
    "password",
    "secret",
    "token",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
)
_REDACTED = "[REDACTED]"


def redact(value: Any) -> Any:
    """Recursively remove likely secret fields before persistence."""

    if isinstance(value, Mapping):
        return {
            str(key): _REDACTED
            if any(marker in str(key).lower() for marker in _SECRET_MARKERS)
            else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return [redact(item) for item in value]
    return value


class AuditLogger:
    """Writes sanitized events to a local JSON Lines file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def log(self, event: AuditEvent) -> None:
        """Append one event, creating its local parent directory if required."""

        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = event.model_dump(mode="json")
        payload["arguments"] = redact(payload["arguments"])
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, sort_keys=True) + "\n")
