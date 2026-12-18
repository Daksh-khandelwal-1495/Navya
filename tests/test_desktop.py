from __future__ import annotations

from pathlib import Path

import pytest

from navya.approvals import ApprovalRequest
from navya.audit import AuditLogger
from navya.config import Settings
from navya.controller import TaskController
from navya.policy import PolicyEngine
from navya.registry import ToolRegistry
from navya.schemas import RiskLevel, TaskPlan, TaskState, ToolCall
from navya.tools.desktop import (
    DesktopAccessError,
    DesktopService,
    WindowInfo,
    register_desktop_tools,
)


class FakeBackend:
    def __init__(self, foreground: str = "Untitled - Notepad", process: str = "Notepad.exe") -> None:
        self.front = WindowInfo(1, foreground, process)
        self.others: list[WindowInfo] = []
        self.calls: list[tuple] = []
        self.focus_works = True

    def launch(self, executable: str) -> None:
        self.calls.append(("launch", executable))

    def windows(self) -> list[WindowInfo]:
        return [self.front, *self.others]

    def focus(self, handle: int) -> None:
        self.calls.append(("focus", handle))
        if self.focus_works:
            self.front = next(w for w in [self.front, *self.others] if w.handle == handle)

    def foreground(self) -> WindowInfo | None:
        return self.front

    def list_controls(self, handle: int) -> list[dict[str, str]]:
        self.calls.append(("list", handle))
        return [{"name": "Text editor", "control_type": "Edit"}]

    def click(self, handle: int, control_name: str) -> None:
        self.calls.append(("click", handle, control_name))

    def type_text(self, handle: int, control_name: str, text: str) -> None:
        self.calls.append(("type", handle, control_name, text))


def make_service(backend: FakeBackend | None = None, admin: bool = False):
    backend = backend or FakeBackend()
    service = DesktopService(
        backend,
        allowed_apps={"notepad": "notepad.exe", "calculator": "calc.exe"},
        is_admin=lambda: admin,
        wait_seconds=0,
    )
    return service, backend


def test_open_allowlisted_app_launches_executable() -> None:
    service, backend = make_service(FakeBackend("PowerShell", "powershell.exe"))
    service.open_app("Notepad")
    assert backend.calls == [("launch", "notepad.exe")]


@pytest.mark.parametrize("app", ["cmd", "powershell", "notepad.exe && calc", "..\\evil", "C:\\x.exe"])
def test_non_allowlisted_app_rejected(app: str) -> None:
    service, backend = make_service()
    with pytest.raises(DesktopAccessError):
        service.open_app(app)
    assert backend.calls == []


def test_refuses_to_act_when_elevated() -> None:
    service, backend = make_service(admin=True)
    with pytest.raises(DesktopAccessError, match="administrator"):
        service.open_app("notepad")
    assert backend.calls == []


def test_inspect_only_allowlisted_app_windows() -> None:
    service, _ = make_service()
    controls = service.inspect_window("Untitled - Notepad")
    assert controls == [{"name": "Text editor", "control_type": "Edit"}]
    with pytest.raises(DesktopAccessError):
        service.inspect_window("Bank - Chrome")


def test_click_and_type_require_matching_foreground_window() -> None:
    service, backend = make_service(FakeBackend(foreground="Some Other App"))
    with pytest.raises(DesktopAccessError, match="foreground"):
        service.click("Untitled - Notepad", "Text editor")
    with pytest.raises(DesktopAccessError, match="foreground"):
        service.type_text("Untitled - Notepad", "Text editor", "hi")
    assert not any(c[0] in {"click", "type"} for c in backend.calls)


def test_click_and_type_work_when_window_matches() -> None:
    service, backend = make_service()
    service.click("Untitled - Notepad", "Text editor")
    service.type_text("Untitled - Notepad", "Text editor", "hello")
    assert ("click", 1, "Text editor") in backend.calls
    assert ("type", 1, "Text editor", "hello") in backend.calls


def test_password_fields_are_refused() -> None:
    service, backend = make_service()
    with pytest.raises(DesktopAccessError, match="credential"):
        service.type_text("Untitled - Notepad", "Password", "hunter2")
    assert not any(c[0] == "type" for c in backend.calls)


def test_tool_risks() -> None:
    service, _ = make_service()
    registry = ToolRegistry()
    register_desktop_tools(registry, service)
    assert registry.get("desktop.inspect_window").risk is RiskLevel.READ_ONLY
    for name in ("desktop.open_app", "desktop.click", "desktop.type_text"):
        assert registry.get(name).risk is RiskLevel.INTERACTIVE


def controller_for(tmp_path: Path, backend: FakeBackend, dry_run: bool, approver=None):
    service, _ = make_service(backend)
    registry = ToolRegistry()
    register_desktop_tools(registry, service)
    settings = Settings(data_dir=tmp_path / "d", dry_run=dry_run)
    return TaskController(
        settings, registry, PolicyEngine(), AuditLogger(tmp_path / "a.jsonl"), approver=approver
    )


def open_plan() -> TaskPlan:
    return TaskPlan(
        goal="Open Notepad",
        summary="s",
        steps=[ToolCall(name="desktop.open_app", arguments={"app": "notepad"}, expected_outcome="x")],
    )


def test_dry_run_never_touches_desktop(tmp_path: Path) -> None:
    backend = FakeBackend()
    result = controller_for(tmp_path, backend, dry_run=True).run(open_plan())
    assert result.state is TaskState.COMPLETED
    assert result.results[0].skipped is True
    assert backend.calls == []


def test_live_open_requires_and_uses_approval(tmp_path: Path) -> None:
    backend = FakeBackend("PowerShell", "powershell.exe")
    seen: list[ApprovalRequest] = []

    def approver(request: ApprovalRequest) -> bool:
        seen.append(request)
        return True

    result = controller_for(tmp_path, backend, dry_run=False, approver=approver).run(open_plan())
    assert result.state is TaskState.COMPLETED
    assert backend.calls == [("launch", "notepad.exe")]
    assert seen and seen[0].tool_name == "desktop.open_app"


def test_live_without_approval_does_not_launch(tmp_path: Path) -> None:
    backend = FakeBackend()
    result = controller_for(tmp_path, backend, dry_run=False).run(open_plan())
    assert result.state is TaskState.NEEDS_USER_INPUT
    assert backend.calls == []


def test_app_name_must_appear_in_goal(tmp_path: Path) -> None:
    backend = FakeBackend()
    plan = TaskPlan(
        goal="Tidy my notes",
        summary="s",
        steps=[ToolCall(name="desktop.open_app", arguments={"app": "calculator"}, expected_outcome="x")],
    )
    result = controller_for(tmp_path, backend, dry_run=False, approver=lambda _r: True).run(plan)
    assert result.state is TaskState.FAILED
    assert backend.calls == []


def background_notepad(focus_works: bool = True):
    backend = FakeBackend("PowerShell", "WindowsTerminal.exe")
    backend.others = [WindowInfo(2, "Untitled - Notepad", "Notepad.exe")]
    backend.focus_works = focus_works
    service, _ = make_service(backend)
    return service, backend


def test_approved_target_is_brought_forward_then_clicked() -> None:
    service, backend = background_notepad()
    service.click("Notepad", "Text editor")
    assert backend.calls == [("focus", 2), ("click", 2, "Text editor")]


def test_nothing_is_sent_if_the_window_will_not_come_forward() -> None:
    service, backend = background_notepad(focus_works=False)
    with pytest.raises(DesktopAccessError, match="foreground"):
        service.type_text("Notepad", "Text editor", "hi")
    assert backend.calls == [("focus", 2)]


def test_two_matching_windows_are_ambiguous_and_refused() -> None:
    service, backend = background_notepad()
    backend.others.append(WindowInfo(3, "diary - Notepad", "Notepad.exe"))
    with pytest.raises(DesktopAccessError, match="more than one"):
        service.click("Notepad", "Text editor")
    assert backend.calls == []


def test_worker_thread_pointer_element_frees_com_before_main_gc() -> None:
    import gc
    from concurrent.futures import ThreadPoolExecutor

    from navya.tools.desktop import PywinautoBackend

    backend = PywinautoBackend()
    for _ in range(2):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(backend.pointer_element).result(timeout=10)
    gc.collect()


def test_ocr_word_at_picks_contiguous_label_near_click() -> None:
    from navya.tools.desktop import _ocr_word_at
    from navya.tools.ocr import OcrWord

    lines = [[
        OcrWord("Save", 20, 40, 40, 20),
        OcrWord("changes", 68, 40, 52, 20),
        OcrWord("Cancel", 200, 40, 50, 20),
    ]]
    assert _ocr_word_at(lines, 35, 48) == "Save changes"
    assert _ocr_word_at(lines, 220, 48) == "Cancel"
    assert _ocr_word_at(lines, 400, 48) is None


def test_inspect_waits_for_ui_change_after_input() -> None:
    backend = FakeBackend()
    snapshots = iter([
        [{"name": "Display is 0", "control_type": "Text"}],
        [{"name": "Display is 0", "control_type": "Text"}],
        [{"name": "Display is 0", "control_type": "Text"}],
        [{"name": "Display is 12", "control_type": "Text"}],
    ])
    backend.list_controls = lambda _handle: next(snapshots)  # type: ignore[method-assign]
    now = [0.0]
    sleeps: list[float] = []

    def sleep(dt: float) -> None:
        sleeps.append(dt)
        now[0] += dt

    service = DesktopService(
        backend,
        allowed_apps={"notepad": "notepad.exe"},
        is_admin=lambda: False,
        wait_seconds=1.0,
        change_wait_seconds=0.5,
        clock=lambda: now[0],
        sleep=sleep,
    )
    assert service.inspect_window("Untitled - Notepad") == [{"name": "Display is 0", "control_type": "Text"}]
    service.click("Untitled - Notepad", "Text editor")
    assert sum(sleeps) <= 0.3 + 1e-9  # the click's brief check for pop-up dialogs
    sleeps.clear()
    controls = service.inspect_window("Untitled - Notepad")
    assert controls == [{"name": "Display is 12", "control_type": "Text"}]
    assert len(sleeps) == 2  # stopped as soon as the tree changed, well before 0.5s


def test_inspect_stops_waiting_at_change_budget_if_unchanged() -> None:
    backend = FakeBackend()
    now = [0.0]
    service = DesktopService(
        backend,
        allowed_apps={"notepad": "notepad.exe"},
        is_admin=lambda: False,
        wait_seconds=1.0,
        change_wait_seconds=0.15,
        clock=lambda: now[0],
        sleep=lambda dt: now.__setitem__(0, now[0] + dt),
    )
    service.inspect_window("Untitled - Notepad")
    service.type_text("Untitled - Notepad", "Text editor", "hi")
    controls = service.inspect_window("Untitled - Notepad")
    assert controls == [{"name": "Text editor", "control_type": "Edit"}]
    assert now[0] >= 0.15


def test_a_hung_accessibility_call_does_not_block_later_ones(monkeypatch) -> None:
    import threading

    from navya.tools import desktop

    monkeypatch.setattr(desktop, "_UIA_TIMEOUT", 0.2)
    release = threading.Event()
    with pytest.raises(DesktopAccessError, match="stopped responding"):
        desktop.PywinautoBackend._uia_call(lambda: release.wait(5))
    assert desktop.PywinautoBackend._uia_call(lambda: "next call works") == "next call works"
    release.set()


def test_a_click_that_opens_a_modal_dialog_returns_quickly(monkeypatch) -> None:
    import threading
    import time

    from navya.tools import desktop

    monkeypatch.setattr(desktop, "_UIA_BUSY_AFTER", 0.2)
    release = threading.Event()  # stands in for the modal dialog still being open
    backend = desktop.PywinautoBackend()

    class Button:
        def invoke(self) -> None:
            release.wait(5)

    monkeypatch.setattr(backend, "_control", lambda handle, name, **_: Button())
    started = time.monotonic()
    backend.click(1, "Show dialog")  # delivered; the app is busy showing the dialog
    assert time.monotonic() - started < 2
    assert desktop.PywinautoBackend._uia_call(lambda: "next call works") == "next call works"
    release.set()


def test_while_a_dialog_blocks_the_app_navya_reads_it_by_screen_text(monkeypatch) -> None:
    import threading

    from navya.tools import desktop

    monkeypatch.setattr(desktop, "_UIA_BUSY_AFTER", 0.2)
    release = threading.Event()
    backend = desktop.PywinautoBackend()

    class Button:
        def invoke(self) -> None:
            release.wait(5)

    monkeypatch.setattr(backend, "_control", lambda handle, name, **_: Button())
    monkeypatch.setattr(desktop, "_window_pid", lambda handle: 42)  # app and its dialog
    monkeypatch.setattr(desktop, "_win32_windows", lambda: [WindowInfo(9, "Confirm", "app.exe")])
    monkeypatch.setattr(desktop, "_win32_rect", lambda handle: (0, 0, 100, 50))
    monkeypatch.setattr(desktop, "_screen_text_controls",
                        lambda rect: [{"name": "Are you sure?", "control_type": "Text (screen)"}])
    try:
        backend.click(1, "Delete")
        assert backend.windows() == [WindowInfo(9, "Confirm", "app.exe")]  # no accessibility call
        assert backend.list_controls(9)[0]["name"] == "Are you sure?"
        with pytest.raises(DesktopAccessError, match="click_text"):
            backend.click(9, "OK")
    finally:
        release.set()
    for _ in range(50):  # once the dialog closes, the app answers normally again
        if not backend._busy(9):
            break
        threading.Event().wait(0.05)
    assert not backend._busy(9)


@pytest.mark.parametrize("seen, wanted, found", [
    ("0K", "OK", True),            # OCR read the letter O as a zero
    ("Save fi1e", "Save file", True),
    ("Cancel", "OK", False),
    ("Total 10", "10", True),
    ("Total 70", "10", False),
])
def test_screen_text_matching_tolerates_common_ocr_confusions(seen: str, wanted: str, found: bool) -> None:
    from navya.tools.desktop import _match_screen_words
    from navya.tools.ocr import OcrWord

    line = [OcrWord(text=w, x=10.0 * i, y=0.0, width=8.0, height=8.0) for i, w in enumerate(seen.split())]
    assert (_match_screen_words([line], wanted) is not None) is found


def test_click_by_text_reads_the_screen_with_private_windows_blacked_out(monkeypatch) -> None:
    from types import SimpleNamespace

    from navya import privacy
    from navya.tools import desktop, ocr

    captured: list[tuple[int, int, int, int]] = []
    monkeypatch.setattr(privacy, "capture_rect_private_safe", lambda rect: captured.append(rect) or "img")
    monkeypatch.setattr(ocr, "windows_ocr_words", lambda image: [] if image == "img" else 1 / 0)
    desktop._find_text_on_screen(SimpleNamespace(left=1, top=2, right=30, bottom=40), "OK")
    assert captured == [(1, 2, 30, 40)]


def test_keystrokes_are_paced_so_windows_11_apps_do_not_garble_them(monkeypatch) -> None:
    from navya.tools import desktop

    seen: dict[str, object] = {}

    class Field:
        element_info = type("Info", (), {"element": type("E", (), {"CurrentIsPassword": False})()})()

        def set_focus(self) -> None:
            pass

        def type_keys(self, keys: str, **kwargs: object) -> None:
            seen.update(kwargs)

    backend = desktop.PywinautoBackend()
    monkeypatch.setattr(backend, "_control", lambda handle, name, **_: Field())
    backend.type_text(1, "Text editor", "abc def")
    assert float(seen["pause"]) >= 0.02  # type: ignore[arg-type]  # 0.01 garbled 1 in 3 in Notepad


def _fake_uia_window(*controls: tuple[str, bool]):
    from types import SimpleNamespace

    invoked: list[str] = []

    def element(name: str, visible: bool) -> SimpleNamespace:
        return SimpleNamespace(
            element_info=SimpleNamespace(name=name, visible=visible),
            invoke=lambda: invoked.append(name),
        )

    items = [element(n, v) for n, v in controls]
    window = SimpleNamespace(wrapper_object=lambda: SimpleNamespace(descendants=lambda: items))
    return window, invoked


def test_a_control_that_exists_but_is_hidden_is_not_clicked(monkeypatch) -> None:
    from navya.tools import desktop

    backend = desktop.PywinautoBackend()
    window, invoked = _fake_uia_window(("Close Tab", False), ("Close Tab", False))
    monkeypatch.setattr(backend, "_window", lambda handle: window)
    with pytest.raises(DesktopAccessError, match="not visible"):
        backend.click(1, "Close Tab")
    assert invoked == []


def test_the_visible_one_of_several_same_named_controls_is_clicked(monkeypatch) -> None:
    from navya.tools import desktop

    backend = desktop.PywinautoBackend()
    window, invoked = _fake_uia_window(("Save", False), ("Save", True))
    monkeypatch.setattr(backend, "_window", lambda handle: window)
    backend.click(1, "Save")
    assert invoked == ["Save"]


def test_owned_dialogs_are_listed_alongside_top_level_windows(monkeypatch) -> None:
    from navya.tools import desktop

    main = WindowInfo(1, "Form", "app.exe")
    dialog = WindowInfo(2, "Submitted", "app.exe")
    monkeypatch.setattr(desktop.PywinautoBackend, "_uia_call", staticmethod(lambda fn, **_: [main]))
    monkeypatch.setattr(desktop, "_win32_owned_dialogs", lambda: [dialog, main])
    assert desktop.PywinautoBackend().windows() == [main, dialog]


def test_click_text_refuses_when_foreground_window_changes_before_click() -> None:
    backend = FakeBackend()
    clicked: list[tuple[int, int]] = []
    backend.highlight = lambda rect: None  # type: ignore[attr-defined]
    backend.click_point = lambda x, y: clicked.append((x, y))  # type: ignore[attr-defined]

    def steal_focus(_handle: int, _text: str):
        backend.front = WindowInfo(99, "Other App", "other.exe")
        return ("OK", (10, 10, 50, 30))

    backend.find_text = steal_focus  # type: ignore[attr-defined]
    service, _ = make_service(backend)
    with pytest.raises(DesktopAccessError, match="foreground"):
        service.click_text("Untitled - Notepad", "OK")
    assert clicked == []


def test_click_icon_refuses_when_foreground_window_changes_before_click() -> None:
    from PIL import Image

    backend = FakeBackend()
    clicked: list[tuple[int, int]] = []
    backend.highlight = lambda rect: None  # type: ignore[attr-defined]
    backend.click_point = lambda x, y: clicked.append((x, y))  # type: ignore[attr-defined]
    backend.capture_window = lambda _handle: (Image.new("RGB", (100, 100), "white"), (0, 0, 100, 100))  # type: ignore[attr-defined]
    service, _ = make_service(backend)

    class Vision:
        def describe_image(self, _png: bytes, _prompt: str) -> str:
            return '{"found": true, "box": [100, 100, 300, 300]}'

    service.find_icon("Untitled - Notepad", "Gear", Vision())
    # Simulate another app stealing focus right as capture_window runs inside click_icon
    def capture_and_steal(_handle: int):
        backend.front = WindowInfo(99, "Other App", "other.exe")
        return (Image.new("RGB", (100, 100), "white"), (0, 0, 100, 100))

    backend.capture_window = capture_and_steal  # type: ignore[attr-defined]
    with pytest.raises(DesktopAccessError, match="foreground"):
        service.click_icon("Untitled - Notepad", "Gear")
    assert clicked == []
