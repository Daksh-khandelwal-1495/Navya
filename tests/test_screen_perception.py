"""Phase 6: apps with almost no accessibility controls are perceived by local screen text."""

from __future__ import annotations

from navya.evals.fakes import FakeDesktop
from navya.tools.desktop import DesktopService


def todo_desk() -> tuple[DesktopService, FakeDesktop]:
    backend = FakeDesktop(extra_apps=True)
    backend.add_window(600, "Microsoft To Do", "todo.exe", [("", "Pane"), ("Minimize", "Button")])
    backend.screen_lines[600] = ["My Day", "Buy milk", "Add a task"]
    service = DesktopService(backend, is_admin=lambda: False, wait_seconds=0)
    service.grant_app("Microsoft To Do")
    return service, backend


def test_a_window_without_useful_controls_is_read_by_screen_text() -> None:
    service, _ = todo_desk()
    controls = service.inspect_window("Microsoft To Do")
    assert {"name": "Buy milk", "control_type": "Text (screen)"} in controls


def test_screen_text_that_appeared_since_the_last_look_is_marked_new() -> None:
    service, backend = todo_desk()
    service.inspect_window("Microsoft To Do")
    backend.screen_lines[600] = ["My Day", "Buy milk", "Call the bank", "Add a task"]
    controls = service.inspect_window("Microsoft To Do")
    assert {"name": "Call the bank", "control_type": "Text (screen, new)"} in controls
    assert {"name": "Buy milk", "control_type": "Text (screen)"} in controls


def test_windows_with_real_controls_are_not_read_by_ocr() -> None:
    service, backend = todo_desk()
    service.grant_app("Untitled - Writer")
    backend.screen_lines[500] = ["should not be read"]
    controls = service.inspect_window("Untitled - Writer")
    assert not any(c["control_type"].startswith("Text (screen") for c in controls)
    assert 500 not in backend.screen_reads


def test_read_window_also_falls_back_to_screen_text() -> None:
    service, _ = todo_desk()
    names = [c["name"] for c in service.read_window("Microsoft To Do")["controls"]]
    assert "Add a task" in names


def test_title_bar_buttons_do_not_count_as_useful_controls() -> None:
    backend = FakeDesktop(extra_apps=True)
    backend.add_window(601, "Painted App", "painted.exe", [
        ("System", "MenuItem"), ("Minimize", "Button"), ("Maximize", "Button"),
        ("Close", "Button"), ("Painted App", "TitleBar"),
    ])
    backend.screen_lines[601] = ["Total: 42"]
    service = DesktopService(backend, is_admin=lambda: False, wait_seconds=0)
    names = [c["name"] for c in service.read_window("Painted App")["controls"]]
    assert "Total: 42" in names
