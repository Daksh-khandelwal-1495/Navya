"""Sanitized append-only JSONL audit logging."""

from __future__ import annotations

import hashlib
import json
import re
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
_BODY_KEYS = {"content", "text"}  # user data: record only its size
_TOKENS = re.compile(
    r"nvapi-[A-Za-z0-9_\-]{16,}"
    r"|sk-[A-Za-z0-9_\-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_\-]{20,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{10,}"
    r"|(?:Bearer|Basic)\s+[A-Za-z0-9._\-+/=]{8,}"
)
_LABELLED = re.compile(
    r"\b(password|passwd|token|secret|api[_-]?key)(\s*[:=]\s*|\s+is\s+)[^\s\"',}]+", re.IGNORECASE
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def scrub(text: str) -> str:
    """Remove secret-looking values and terminal control characters from text."""

    text = _TOKENS.sub(_REDACTED, _CONTROL.sub("", text))
    return _LABELLED.sub(lambda m: f"{m.group(1)}{m.group(2)}{_REDACTED}", text)


def redact(value: Any) -> Any:
    """Recursively remove likely secret fields before persistence."""

    if isinstance(value, Mapping):
        return {
            str(key): _REDACTED
            if any(marker in str(key).lower() for marker in _SECRET_MARKERS)
            else f"[{len(item)} chars]"
            if str(key).lower() in _BODY_KEYS and isinstance(item, str)
            else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return scrub(value)
    return value


def _digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def verify_chain(path: Path) -> int | None:
    """Return None if the hash chain is intact, else the first bad line number.

    Detects edited, removed or reordered events. It cannot detect truncation of
    the newest events or a rewrite of the whole file by someone with access.
    """

    previous = ""
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        try:
            payload = json.loads(line)
            digest = payload.pop("hash")
        except (json.JSONDecodeError, KeyError, AttributeError):
            return number
        if payload.get("prev") != previous or _digest(payload) != digest:
            return number
        previous = digest
    return None


class AuditLogger:
    """Writes sanitized, hash-chained events to a local JSON Lines file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _last_hash(self) -> str:
        if not self.path.exists():
            return ""
        lines = self.path.read_text(encoding="utf-8").splitlines()
        try:
            return str(json.loads(lines[-1]).get("hash", "")) if lines else ""
        except json.JSONDecodeError:
            return ""

    def log(self, event: AuditEvent) -> None:
        """Append one event, creating its local parent directory if required."""

        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = event.model_dump(mode="json")
        payload["arguments"] = redact(payload["arguments"])
        payload["message"] = scrub(payload["message"])
        payload["prev"] = self._last_hash()
        payload["hash"] = _digest(payload)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, sort_keys=True) + "\n")
