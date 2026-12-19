"""Two-speed brain: a fast model for routine turns, a strong one for planning and recovery.

Slow answers are hedged: if the chosen model has not replied within ``hedge_after``
seconds, the other model is asked too and the first good answer wins.
"""

from __future__ import annotations

import json
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Any, Protocol

from navya.planner import PlanningError


class ChatModel(Protocol):
    def complete(self, system: str, user: str, schema: dict[str, Any] | None = None) -> str: ...


def needs_strong(user: str) -> bool:
    """First turn, a rejected reply, a failed step or a missing-work reminder."""

    try:
        request = json.loads(user)
    except ValueError:
        return True
    observations = request.get("observations") or []
    if not observations or "your_previous_reply_was_rejected" in request:
        return True
    latest_step = max(o.get("step", 0) for o in observations)
    return any(
        o.get("status") in {"failed", "not done yet"}
        for o in observations if o.get("step", 0) == latest_step
    )


class TieredModel:
    def __init__(self, strong: ChatModel, fast: ChatModel, hedge_after: float = 12.0,
                 route: bool = True) -> None:
        # route=False: always start with the strong model; the fast one only hedges slow calls.
        self.strong, self.fast, self.hedge_after, self.route = strong, fast, hedge_after, route
        self.last_model = ""
        self.remote = bool(getattr(strong, "remote", True) or getattr(fast, "remote", True))
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="navya-model")

    def complete(self, system: str, user: str, schema: dict[str, Any] | None = None) -> str:
        names = ("strong", "fast") if not self.route or needs_strong(user) else ("fast", "strong")
        models: dict[str, ChatModel] = {"strong": self.strong, "fast": self.fast}
        running: dict[Future[str], str] = {
            self._pool.submit(models[names[0]].complete, system, user, schema): names[0]
        }
        done, _ = wait(running, timeout=self.hedge_after)
        if not done or next(iter(done)).exception() is not None:
            running[self._pool.submit(models[names[1]].complete, system, user, schema)] = names[1]
        errors: list[str] = []
        pending = set(running)
        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                if future.exception() is None:
                    self.last_model = running[future]
                    return future.result()
                errors.append(str(future.exception()))
        raise PlanningError("Both models failed: " + " | ".join(errors))
