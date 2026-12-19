"""Hide Navya's own overlays while Navya captures the screen.

Overlays (Spotlight) are visible to screen recorders, so a video shows them, but they
must never appear in Navya's own OCR, screenshots or redaction checks. Every capture site
wraps itself in ``hidden()``; overlays register how to hide and show themselves (with
plain Win32 calls, safe from any thread).
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import count

_lock = threading.RLock()
_overlays: dict[int, tuple[Callable[[], None], Callable[[], None]]] = {}
_depth = 0
_ids = count(1)


def register(hide: Callable[[], None], show: Callable[[], None]) -> int:
    with _lock:
        token = next(_ids)
        _overlays[token] = (hide, show)
        return token


def unregister(token: int) -> None:
    with _lock:
        _overlays.pop(token, None)


def _each(index: int) -> None:
    for pair in list(_overlays.values()):
        with contextlib.suppress(Exception):  # display/overlay only: never fails the task
            pair[index]()


@contextmanager
def hidden() -> Iterator[None]:
    """Overlays are hidden for the duration (once, however deeply nested)."""

    global _depth
    with _lock:
        _depth += 1
        if _depth == 1:
            _each(0)
    try:
        yield
    finally:
        with _lock:
            _depth -= 1
            if _depth == 0:
                _each(1)
