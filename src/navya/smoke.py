"""Real-app smoke tests: open each app, check its controls are there, close what was opened."""

from __future__ import annotations

import time
from dataclasses import dataclass

from navya.tools.desktop import DesktopService

BUILT_IN = {
    "notepad": ("Text editor",),
    "calculator": ("Equals", "Plus"),
    "paint": ("Pencil", "Fill"),
}


@dataclass(frozen=True, slots=True)
class SmokeTarget:
    app: str
    expect: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SmokeResult:
    app: str
    passed: bool
    missing: tuple[str, ...] = ()
    error: str = ""
    seconds: float = 0.0


def run_smoke(service: DesktopService, targets: list[SmokeTarget],
              settle_seconds: float = 10.0, poll: float = 0.5) -> list[SmokeResult]:
    backend = service._backend
    results: list[SmokeResult] = []
    for target in targets:
        before = {w.handle for w in backend.windows()}
        started = time.monotonic()
        try:
            title = service.open_app(target.app).get("window_title", "")
            window = next((w for w in backend.windows() if title and w.title == title), None)
            if window is None:
                raise RuntimeError("no window appeared")
            # Store apps show a splash first; wait for their controls to load.
            deadline = time.monotonic() + settle_seconds
            missing = target.expect
            for _ in range(int(settle_seconds / poll) + 1):
                names = {str(c["name"]) for c in backend.list_controls(window.handle)}
                missing = tuple(name for name in target.expect if name not in names)
                if not missing or time.monotonic() >= deadline:
                    break
                time.sleep(poll)
            result = SmokeResult(target.app, not missing, missing,
                                 seconds=round(time.monotonic() - started, 1))
        except Exception as exc:  # noqa: BLE001 - one broken app must not stop the run
            result = SmokeResult(target.app, False, error=str(exc)[:200],
                                 seconds=round(time.monotonic() - started, 1))
        for window in backend.windows():
            if window.handle not in before and service._owner(window, window.title) == target.app:
                service.close_window(window.handle)
        results.append(result)
    return results
