"""Take back control: moving the mouse pauses Navya, pressing Esc twice stops it.

While a task runs, a background thread checks the mouse position and the Esc key
about 20 times a second (GetCursorPos / GetAsyncKeyState). It does not record
keystrokes. Navya's own actions and approval dialogs do not count as you taking over.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
import threading
import time
from collections.abc import Callable

from navya.controller import CancellationToken

_JITTER = 6  # pixels of movement ignored
_DOUBLE_ESC = 1.0  # seconds between the two presses


def cursor_position() -> tuple[int, int]:
    if sys.platform != "win32":
        return (0, 0)
    point = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(point))  # type: ignore[attr-defined,unused-ignore]
    return (int(point.x), int(point.y))


def escape_down() -> bool:
    if sys.platform != "win32":
        return False
    return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)  # type: ignore[attr-defined,unused-ignore]


class TakeoverMonitor:
    """Pauses or stops ``token`` when the user takes over the mouse or presses Esc twice."""

    def __init__(
        self,
        token: CancellationToken,
        notify: Callable[[str], None],
        cursor: Callable[[], tuple[int, int]] = cursor_position,
        esc_down: Callable[[], bool] = escape_down,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.token, self.notify = token, notify
        self._cursor, self._esc_down, self._clock = cursor, esc_down, clock
        self._expected: tuple[int, int] | None = None
        self._esc_was_down = False
        self._last_esc = -10.0
        self._thread: threading.Thread | None = None
        self._halt = threading.Event()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def poll_once(self) -> None:
        if self.token.cancelled:
            return
        esc = self._esc_down()
        if esc and not self._esc_was_down:
            now = self._clock()
            if now - self._last_esc <= _DOUBLE_ESC:
                self.token.cancel()
                self.notify("Stopped: you pressed Esc twice.")
            self._last_esc = now
        self._esc_was_down = esc
        position = self._cursor()
        if self._expected is None or self.token.takeover_paused_for_navya:
            self._expected = position
            return
        moved = max(abs(position[0] - self._expected[0]), abs(position[1] - self._expected[1]))
        self._expected = position
        if moved > _JITTER and not self.token.paused:
            self.token.pause()
            self.notify("Paused: you moved the mouse, so you have control. Resume when ready.")

    def start(self, interval: float = 0.05) -> None:
        def loop() -> None:
            while not self._halt.wait(interval):
                self.poll_once()

        self._halt.clear()
        self._thread = threading.Thread(target=loop, name="navya-takeover", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        if self._thread is not None:
            self._thread.join(2)
