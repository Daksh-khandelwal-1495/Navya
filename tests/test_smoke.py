from __future__ import annotations

from navya.evals.fakes import FakeDesktop
from navya.skillpacks import SkillApp
from navya.smoke import SmokeTarget, run_smoke
from navya.tools.desktop import DesktopService


def service(backend: FakeDesktop) -> DesktopService:
    return DesktopService(backend, is_admin=lambda: False, wait_seconds=0)


def test_smoke_opens_checks_and_closes_what_it_opened() -> None:
    backend = FakeDesktop()
    results = run_smoke(service(backend), [
        SmokeTarget("calculator", ("Equals", "Plus")),
        SmokeTarget("paint", ("Pencil", "Lasso")),
    ])
    assert [(r.app, r.passed) for r in results] == [("calculator", True), ("paint", False)]
    assert results[1].missing == ("Lasso",)
    assert sorted(backend.closed) == [200, 400]


def test_windows_open_before_are_left_open() -> None:
    backend = FakeDesktop()
    backend.launch("notepad.exe")
    run_smoke(service(backend), [SmokeTarget("notepad", ("Text editor",))])
    assert backend.closed == []


def test_an_app_that_will_not_open_fails_cleanly() -> None:
    backend = FakeDesktop()
    desk = service(backend)
    desk.add_app(SkillApp("ghost", "ghost.exe", frozenset({"ghost.exe"}), True))
    result = run_smoke(desk, [SmokeTarget("ghost", ("Go",))])[0]
    assert not result.passed and result.error
