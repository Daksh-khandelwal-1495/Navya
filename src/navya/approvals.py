"""One-time approvals bound to an exact task, tool and normalized target."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID


def normalize_target(arguments: dict[str, Any]) -> str:
    """Canonical JSON form of tool arguments, used to bind approvals."""

    return json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str)


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """What the user is asked to approve; binds to exactly one action."""

    task_id: UUID
    tool_name: str
    target: str
    operation: str
    consequence: str
    expires_at: float
    nonce: str
    step_tools: tuple[str, ...] = ()  # set when one approval covers several steps


class ApprovalManager:
    """Issues, grants and consumes single-use approvals with an expiry."""

    def __init__(
        self,
        ttl_seconds: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be greater than 0")
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._pending: dict[str, ApprovalRequest] = {}
        self._granted: dict[str, ApprovalRequest] = {}

    def request(
        self, task_id: UUID, tool_name: str, arguments: dict[str, Any], consequence: str
    ) -> ApprovalRequest:
        """Create a pending approval request with a fresh one-time nonce."""

        request = ApprovalRequest(
            task_id=task_id,
            tool_name=tool_name,
            target=normalize_target(arguments),
            operation=tool_name,
            consequence=consequence,
            expires_at=self._clock() + self.ttl_seconds,
            nonce=secrets.token_hex(16),
        )
        self._pending[request.nonce] = request
        return request

    def grant(self, nonce: str) -> bool:
        """Mark a pending request approved; unknown or expired nonces fail."""

        request = self._pending.pop(nonce, None)
        if request is None or self._clock() > request.expires_at:
            return False
        self._granted[nonce] = request
        return True

    def consume(self, task_id: UUID, tool_name: str, arguments: dict[str, Any]) -> bool:
        """Spend a matching granted approval exactly once."""

        target = normalize_target(arguments)
        now = self._clock()
        for nonce, request in list(self._granted.items()):
            if now > request.expires_at:
                del self._granted[nonce]
                continue
            if (
                request.task_id == task_id
                and request.tool_name == tool_name
                and request.target == target
            ):
                del self._granted[nonce]
                return True
        return False
