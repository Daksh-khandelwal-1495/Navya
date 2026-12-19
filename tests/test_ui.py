from __future__ import annotations

import gc
import time
import tkinter
from pathlib import Path

import pytest

from navya.approvals import ApprovalRequest
from navya.ui.session import MODES, UiSession


def make(tmp_path: Path, approve=lambda _r: True):
    lines: list[tuple[str, str]] = []
    session = UiSession(lambda text, kind: lines.append((kind, text)), approve, base_dir=tmp_path)
    return session, lines


def text(lines) -> str:
    return "\n".join(line for _, line in lines)


def test_dry_run_shows_plan_and_writes_nothing(tmp_path: Path) -> None:
    session, lines = make(tmp_path)
    state = session.run("Create a file named a.txt with text: hi", MODES[0], live=False)
    assert state == "completed"
    assert "Plan (1 step)" in text(lines)
    assert "DRY RUN" in text(lines)
    assert not (tmp_path / "data" / "workspace" / "a.txt").exists()


def test_live_run_asks_for_approval_and_honours_denial(tmp_path: Path) -> None:
    asked: list[ApprovalRequest] = []
    session, _ = make(tmp_path, approve=lambda r: asked.append(r) or False)
    state = session.run("Create a file named a.txt with text: hi", MODES[0], live=True)
    assert state == "needs_user_input"
    assert asked[0].tool_name == "workspace.create_text_file"
    assert not (tmp_path / "data" / "workspace" / "a.txt").exists()


def test_live_run_with_approval_writes(tmp_path: Path) -> None:
    session, _ = make(tmp_path)
    session.run("Create a file named a.txt with text: hi", MODES[0], live=True)
    assert (tmp_path / "data" / "workspace" / "a.txt").read_text() == "hi"


def test_results_are_shown_in_readable_form(tmp_path: Path) -> None:
    session, lines = make(tmp_path)
    session.run("List the files in my workspace", MODES[0], live=False)
    assert any(kind == "result" and "files" in line for kind, line in lines)


def test_planning_problems_are_reported_not_raised(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("NAVYA_OLLAMA_MODEL", raising=False)
    session, lines = make(tmp_path)
    assert session.run("hello", "Local AI agent", live=False) == "failed"
    assert "NAVYA_OLLAMA_MODEL" in text(lines)
    assert session.run("   ", MODES[0], live=False) == "failed"


def test_stop_before_next_step_cancels(tmp_path: Path) -> None:
    session, _ = make(tmp_path, approve=lambda _r: session.stop() or True)
    state = session.run("Create a file named a.txt with text: hi", MODES[0], live=True)
    assert state == "cancelled"
    assert not (tmp_path / "data" / "workspace" / "a.txt").exists()


@pytest.fixture(scope="module")
def interpreter():
    """One Tcl interpreter for the module; repeated Tk() start-up is flaky on Windows."""

    try:
        master = tkinter.Tk()
    except tkinter.TclError as exc:
        pytest.skip(f"no display: {exc}")
    master.withdraw()
    yield master
    master.destroy()


@pytest.fixture
def root(interpreter):
    scaling = interpreter.tk.call("tk", "scaling")
    window = tkinter.Toplevel(interpreter)
    window.withdraw()
    yield window
    window.destroy()
    interpreter.tk.call("tk", "scaling", scaling)
    # Tk objects must be freed on this thread; a later collection on a worker
    # thread would call into Tcl from the wrong thread and corrupt it.
    gc.collect()


def pump(window, done, limit: float = 15.0) -> None:
    end = time.monotonic() + limit
    while not done():
        assert time.monotonic() < end, "UI did not finish"
        window.update()
        time.sleep(0.02)


def test_window_runs_a_task_and_returns_to_idle(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    assert ui.badge.cget("text") == "DRY RUN"
    ui.goal.insert("1.0", "List the files in my workspace")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    assert "workspace.list_files" in ui.log.get("1.0", "end")
    assert str(ui.run_button.cget("state")) == "normal"
    assert str(ui.stop_button.cget("state")) == "disabled"


def test_window_live_mode_needs_confirmation(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    answers = iter([False, True])
    ui = NavyaApp(root, base_dir=tmp_path, confirm=lambda _t, _m: next(answers))
    ui.live_check.invoke()
    assert ui.live.get() is False and ui.badge.cget("text") == "DRY RUN"
    ui.live_check.invoke()
    assert ui.live.get() is True and ui.badge.cget("text") == "LIVE ACTIONS"


def test_window_voice_fills_the_box_without_running(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, listen=lambda: "list my files")
    ui.speak_button.invoke()
    pump(root, lambda: "list my files" in ui.goal.get("1.0", "end"))
    assert not (tmp_path / "data" / "audit.jsonl").exists()


def test_window_approval_reaches_the_dialog(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    asked: list[ApprovalRequest] = []
    ui = NavyaApp(
        root,
        base_dir=tmp_path,
        confirm=lambda _t, _m: True,
        approval_dialog=lambda r: asked.append(r) or True,
    )
    ui.live_check.invoke()
    ui.goal.insert("1.0", "Create a file named a.txt with text: hi")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    assert asked and (tmp_path / "data" / "workspace" / "a.txt").exists()


@pytest.mark.parametrize("size", ["", "700x480"])
def test_every_button_is_fully_visible(root, tmp_path: Path, size: str) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    root.tk.call("tk", "scaling", 2.0)  # high-DPI display
    if size:
        root.geometry(size)
    root.attributes("-alpha", 0.0)
    root.deiconify()
    ui._set_busy(True)  # Pause, Resume and Stop show while Navya works
    root.update()
    right_edge = root.winfo_rootx() + root.winfo_width()
    for button in (
        ui.run_button, ui.speak_button, ui.pause_button, ui.resume_button, ui.stop_button,
        ui.live_check,
    ):
        assert button.winfo_width() >= button.winfo_reqwidth(), button.cget("text")
        assert button.winfo_rootx() + button.winfo_width() <= right_edge, button.cget("text")
    ui._set_busy(False)


def test_history_sidebar_lists_runs_and_refills_the_task(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.goal.insert("1.0", "List the files in my workspace")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    rows = ui.history.get_children()
    assert len(rows) == 1
    assert "List the files" in ui.history.item(rows[0], "values")[1]
    ui.goal.delete("1.0", "end")
    ui.history.selection_set(rows[0])
    ui.history.event_generate("<<TreeviewSelect>>")
    root.update()
    assert ui.goal.get("1.0", "end").strip() == "List the files in my workspace"


def test_example_prompts_fill_the_task_box(root, tmp_path: Path) -> None:
    from navya.ui.app import EXAMPLES, NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.example_buttons[1].invoke()
    assert ui.goal.get("1.0", "end").strip() == EXAMPLES[1][1]


def test_activity_marks_done_skipped_and_failed_steps(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.goal.insert("1.0", "List the files in my workspace and create a file named a.txt with text: hi")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    log = ui.log.get("1.0", "end")
    assert "○ Looking through your files  · workspace.list_files" in log
    assert "✓ Files: " in log and "· workspace.list_files" in log
    assert "– Writing a file: skipped, dry run  · workspace.create_text_file" in log
    assert "Plan (" not in log  # the steps show the plan


def test_ai_status_is_shown(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, ai_status=lambda: "Local AI: qwen2.5:3b ready")
    pump(root, lambda: "qwen2.5:3b" in ui.ai_label.cget("text"))


def test_sidebar_hides_in_a_narrow_window(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    root.attributes("-alpha", 0.0)
    root.deiconify()
    scale = ui._scale  # pywinauto makes the process DPI-aware, as the real app is
    root.geometry(f"{int(1100 * scale)}x{int(700 * scale)}")
    root.update()
    assert ui.sidebar.winfo_ismapped()
    root.geometry(f"{int(720 * scale)}x{int(600 * scale)}")
    root.update()
    root.update()
    assert not ui.sidebar.winfo_ismapped()


def in_fresh_process(code: str) -> str:
    """Run Tk code the way the app runs: one interpreter in its own process."""

    import subprocess
    import sys
    import textwrap

    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)], capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout.strip()


def test_theme_recovers_from_a_half_loaded_state() -> None:
    out = in_fresh_process("""
        import tkinter, sv_ttk
        from tkinter import ttk
        from navya.ui.app import apply_theme
        root = tkinter.Tk(); root.withdraw()
        # What a failed read of sv.tcl leaves behind: light theme defined, dark missing.
        root.tk.call("source", str(sv_ttk.TCL_THEME_FILE_PATH.parent / "theme" / "light.tcl"))
        print(apply_theme(root), ttk.Style(root).theme_use())
    """)
    assert out == "True sun-valley-dark"


def test_theme_falls_back_instead_of_crashing() -> None:
    out = in_fresh_process("""
        import pathlib, tkinter, sv_ttk
        from tkinter import ttk
        from navya.ui import app
        sv_ttk.TCL_THEME_FILE_PATH = pathlib.Path("missing") / "sv.tcl"
        app.time.sleep = lambda _s: None
        root = tkinter.Tk(); root.withdraw()
        print(app.apply_theme(root), ttk.Style(root).theme_use())
    """)
    assert out == "False clam"


def test_speak_replies_reads_the_answer_aloud(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    spoken: list[str] = []
    ui = NavyaApp(root, base_dir=tmp_path, speaker=spoken.append)
    ui.speak_replies.set(True)
    ui.session.last_answer = "It is 60."
    ui._events.put(("done", "completed"))
    pump(root, lambda: bool(spoken))
    assert spoken == ["It is 60."]


def test_new_conversation_forgets_earlier_messages(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.session.history = [{"request": "a", "answer": "b"}]
    ui.new_chat_button.invoke()
    assert ui.session.history == []


def test_summon_brings_the_window_forward_and_listens(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, listen=lambda: "what time is it")
    root.withdraw()
    ui._events.put(("summon", None))
    pump(root, lambda: "what time is it" in ui.goal.get("1.0", "end"))
    assert root.state() != "withdrawn"


def test_header_names_the_cloud_brain_when_configured(monkeypatch) -> None:
    from navya.ui import app

    monkeypatch.setattr("navya.cli.ollama_models", lambda: None)
    monkeypatch.setenv("NAVYA_CLOUD_ENABLED", "1")
    monkeypatch.setenv("NAVYA_CLOUD_PROVIDER", "nvidia")
    monkeypatch.setenv("NAVYA_NVIDIA_API_KEY", "nvapi-x")
    assert app.default_ai_status().startswith("Cloud AI: nemotron-3-ultra-550b-a55b")


def test_window_overlay_follows_the_task(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, ai_status=lambda: "x")
    assert ui.overlay.state() == "withdrawn"
    assert ui.overlay.attributes("-topmost") == 1
    ui._set_busy(True)
    assert ui.overlay.state() == "normal"
    ui._events.put(("log", ("-> workspace.list_files", "step")))
    pump(root, lambda: "workspace.list_files" in ui.overlay_text.get())
    ui._events.put(("log", ("Paused: you moved the mouse.", "warning")))
    pump(root, lambda: "Paused" in ui.overlay_text.get())
    ui.overlay_stop.invoke()
    ui._set_busy(False)
    assert ui.overlay.state() == "withdrawn"
    ui.close()


def test_window_conversation_mode(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    from .test_conversation import Speaker, scripted

    said: list[str] = []
    ui = NavyaApp(root, base_dir=tmp_path, ai_status=lambda: "x",
                  listen=scripted("List the files in my workspace", "goodbye"),
                  speaker=lambda t: said.append(t) or Speaker())
    ui.conversation.set(True)
    ui.speak_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Conversation ended"))
    assert "workspace.list_files" in ui.log.get("1.0", "end")
    assert any("Okay" in s for s in said)
    ui.close()


def test_conversation_mode_voice_approval_wins_and_closes_dialog(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    from .test_conversation import Speaker, scripted

    said: list[str] = []
    ui = NavyaApp(
        root,
        base_dir=tmp_path,
        ai_status=lambda: "x",
        confirm=lambda _t, _m: True,
        listen=scripted("Create a file named a.txt with text: hi", "yes", "goodbye"),
        speaker=lambda t: said.append(t) or Speaker(),
    )
    ui.live_check.invoke()
    ui.conversation.set(True)
    ui.speak_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Conversation ended"))
    assert (tmp_path / "data" / "workspace" / "a.txt").read_text() == "hi"
    assert any("say yes to approve" in s.lower() for s in said)
    ui.close()


def test_conversation_mode_unclear_voice_denies_approval(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    from .test_conversation import Speaker, scripted

    ui = NavyaApp(
        root,
        base_dir=tmp_path,
        ai_status=lambda: "x",
        confirm=lambda _t, _m: True,
        listen=scripted("Create a file named b.txt with text: hi", "maybe", "goodbye"),
        speaker=lambda _t: Speaker(),
    )
    ui.live_check.invoke()
    ui.conversation.set(True)
    ui.speak_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Conversation ended"))
    assert not (tmp_path / "data" / "workspace" / "b.txt").exists()
    ui.close()


def test_conversation_mode_dialog_wins_over_slow_voice(root, tmp_path: Path) -> None:
    import threading

    from navya.ui.app import NavyaApp

    from .test_conversation import Speaker

    gate = threading.Event()
    calls = iter(["Create a file named c.txt with text: hi", None, "goodbye"])

    def listen() -> str:
        item = next(calls)
        if item is None:
            gate.wait(5)
            return "no"
        return item

    ui = NavyaApp(
        root,
        base_dir=tmp_path,
        ai_status=lambda: "x",
        confirm=lambda _t, _m: True,
        approval_dialog=lambda _r: True,
        listen=listen,
        speaker=lambda _t: Speaker(),
    )
    ui.live_check.invoke()
    ui.conversation.set(True)
    ui.speak_button.invoke()
    try:
        pump(root, lambda: (tmp_path / "data" / "workspace" / "c.txt").exists(), limit=5.0)
    finally:
        gate.set()
    pump(root, lambda: ui.status.get().startswith("Conversation ended"))
    ui.close()


def test_conversation_mode_silence_lets_dialog_approve(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp
    from navya.voice import VoiceError

    from .test_conversation import Speaker, scripted

    ui = NavyaApp(
        root,
        base_dir=tmp_path,
        ai_status=lambda: "x",
        confirm=lambda _t, _m: True,
        approval_dialog=lambda _r: True,
        listen=scripted("Create a file named d.txt with text: hi", VoiceError("quiet"), "goodbye"),
        speaker=lambda _t: Speaker(),
    )
    ui.live_check.invoke()
    ui.conversation.set(True)
    ui.speak_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Conversation ended"))
    assert (tmp_path / "data" / "workspace" / "d.txt").read_text() == "hi"
    ui.close()


def test_window_shows_memories_and_forgets_the_selected_one(root, tmp_path: Path) -> None:
    from navya.config import Settings
    from navya.memory import MemoryStore
    from navya.ui.app import NavyaApp

    store = MemoryStore(Settings.default(tmp_path).data_dir / "memory.json")
    store.remember("my manager is Priya")
    store.remember("my train leaves at 8:15")
    asked: list[str] = []
    ui = NavyaApp(root, base_dir=tmp_path, confirm=lambda _t, m: asked.append(m) or True)
    shown = [ui.memory_list.item(i, "values")[0] for i in ui.memory_list.get_children()]
    assert shown == ["my train leaves at 8:15", "my manager is Priya"]  # newest first
    ui.memory_list.selection_set(ui.memory_list.get_children()[1])
    ui.forget_button.invoke()
    assert asked and "my manager is Priya" in asked[0]
    assert store.all() == ["my train leaves at 8:15"]
    assert len(ui.memory_list.get_children()) == 1


def test_notice_pops_up_on_screen_and_snoozes(root) -> None:
    from navya.ui.notice import Notice

    snoozed: list[int] = []
    first = Notice(root, "Reminder", "call the bank", on_snooze=lambda: snoozed.append(1))
    second = Notice(root, "Routine: notes", "3 things are due")
    root.update()
    assert first.window.attributes("-topmost")
    assert "call the bank" in first.message.cget("text")
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    for notice in (first, second):
        x, y = notice.window.winfo_x(), notice.window.winfo_y()
        assert 0 <= x and x + notice.window.winfo_width() <= screen_w
        assert 0 <= y and y + notice.window.winfo_height() <= screen_h
    assert second.window.winfo_y() < first.window.winfo_y()  # stacked, not on top of each other
    assert second.snooze_button is None  # only reminders snooze
    first.snooze_button.invoke()
    assert snoozed == [1] and not first.window.winfo_exists()
    second.done_button.invoke()
    assert not second.window.winfo_exists()


def test_window_fires_due_reminders_and_runs_routines(root, tmp_path: Path) -> None:
    from datetime import datetime, timedelta

    from navya.schedule import ScheduleStore
    from navya.ui.app import NavyaApp

    store = ScheduleStore(tmp_path / "data" / "schedule.json")
    past = datetime.now().astimezone() - timedelta(minutes=2)
    store.add("reminder", "stretch your legs", "in 1 minute", past)
    store.add("routine", "what files are in my workspace", "in 1 minute", past)
    store.add("reminder", "later thing", "in 2 hours", datetime.now().astimezone())
    spoken: list[str] = []
    ui = NavyaApp(root, base_dir=tmp_path, speaker=spoken.append,
                  routine_runner=lambda goal: f"Answer for {goal}")
    ui.speak_replies.set(True)
    assert len(ui.schedule_list.get_children()) == 3
    ui.check_schedule()
    pump(root, lambda: len(ui.notices) == 2)
    log = ui.log.get("1.0", "end")
    assert "Reminder: stretch your legs" in log
    assert "Answer for what files are in my workspace" in log
    assert any("stretch your legs" in s for s in spoken)
    assert len(ui.schedule_list.get_children()) == 1
    for notice in list(ui.notices):
        notice.done_button.invoke()
    ui.close()


def test_scheduled_tab_cancels_after_asking(root, tmp_path: Path) -> None:
    from datetime import datetime

    from navya.schedule import ScheduleStore
    from navya.ui.app import NavyaApp

    store = ScheduleStore(tmp_path / "data" / "schedule.json")
    store.add("reminder", "call the bank", "in 2 hours", datetime.now().astimezone())
    answers = iter([False, True])
    ui = NavyaApp(root, base_dir=tmp_path, confirm=lambda _t, _m: next(answers))
    first = ui.schedule_list.get_children()[0]
    assert "call the bank" in str(ui.schedule_list.item(first, "values")[0])
    ui.schedule_list.selection_set(first)
    ui.cancel_schedule_button.invoke()
    assert len(store.items()) == 1
    ui.schedule_list.selection_set(ui.schedule_list.get_children()[0])
    ui.cancel_schedule_button.invoke()
    assert store.items() == [] and ui.schedule_list.get_children() == ()
    ui.close()


class _TeachRun:
    def __init__(self) -> None:
        from types import SimpleNamespace

        from navya.teach import Clicked, Target, Typed

        sheet = "Week 51 - Timesheet"
        self.recorder = SimpleNamespace(stopped=True, events=[
            Typed(Target(sheet, "timesheet.exe", "Hours", "Edit"), "3"),
            Typed(Target(sheet, "timesheet.exe", "PIN", "Edit", True), ""),
            Clicked(Target(sheet, "timesheet.exe", "Save", "Button")),
        ])
        self.open_before = {"timesheet.exe"}
        self.error = ""

    def stop(self) -> None:
        pass


def test_teach_button_records_reviews_and_saves_a_disabled_draft(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, teach_run=_TeachRun,
                  find_app=lambda _title: ("Timesheet", "timesheet.exe"))
    ui.teach_button.invoke()
    pump(root, lambda: ui.teach_review is not None)
    shown = " ".join(str(w.cget("text")) for w in ui.teach_review.winfo_children()[0].winfo_children()
                     if isinstance(w, tkinter.Label) or w.winfo_class() == "TLabel")
    assert "type '3' into 'Hours'" in shown and "click 'Save'" in shown
    assert "password field" in shown          # what was left out, never what was typed
    assert ui.teach_open_first.get() is False  # the app was already open
    ui.teach_name.set("log-hours")
    ui.teach_save_button.invoke()
    text = (tmp_path / "skills" / "log-hours" / "skill.toml").read_text(encoding="utf-8")
    assert "{hours}" in text and "timesheet.exe" in text
    assert ui.teach_review is None
    assert "navya skills enable log-hours" in ui.log.get("1.0", "end")
    ui.close()


def test_teach_review_can_keep_typed_text_and_refuses_bad_names(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, teach_run=_TeachRun,
                  find_app=lambda _title: ("Timesheet", "timesheet.exe"))
    ui.teach_button.invoke()
    pump(root, lambda: ui.teach_review is not None)
    ui.teach_keep[0].set(True)
    ui.teach_name.set("Log Hours!")
    ui.teach_save_button.invoke()
    assert ui.teach_review is not None and "lowercase" in ui.teach_problem.get()
    ui.teach_name.set("log-hours")
    ui.teach_save_button.invoke()
    text = (tmp_path / "skills" / "log-hours" / "skill.toml").read_text(encoding="utf-8")
    assert 'text = "3"' in text and "{hours}" not in text
    ui.close()


def test_privacy_xray_button_opens_live_shield_window(root, tmp_path: Path, monkeypatch) -> None:
    from PIL import Image

    from navya import xray
    from navya.privacy import PrivateWindow
    from navya.tools.desktop import WindowInfo
    from navya.tools.ocr import OcrWord
    from navya.ui.app import NavyaApp

    raw = Image.new("RGB", (640, 360), "#e8eef5")
    windows = [
        PrivateWindow(WindowInfo(2, "MyBank - Secret Vault", "1password.exe"), (340, 20, 620, 300)),
    ]
    words = [OcrWord("Calculator", 40, 50, 90, 20)]
    monkeypatch.setattr(xray, "capture_primary_screen", lambda: (raw, (0, 0)))
    monkeypatch.setattr(xray, "visible_windows", lambda: windows)
    monkeypatch.setattr(xray, "windows_ocr_words", lambda _img: [words])

    ui = NavyaApp(root, base_dir=tmp_path, ai_status=lambda: "x")
    ui.xray_button.invoke()
    root.update()
    assert ui.xray_window is not None
    assert ui.xray_window.window.winfo_exists()
    assert "1 private window" in ui.xray_window.status.get()
    ui.xray_window.close()
    ui.close()


def test_spotlight_switch_and_receipt_window(root, tmp_path: Path) -> None:
    from PIL import Image

    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, spotlight=True)
    try:
        assert ui.spotlight is not None and ui.spotlight.enabled
        ui.spotlight_check.invoke()
        assert ui.spotlight.enabled is False
        card = tmp_path / "receipt.png"
        Image.new("RGB", (1080, 900), "#111318").save(card)
        ui.show_receipt(card)
        assert ui.receipt_window is not None and ui.receipt_window.winfo_exists()
    finally:
        ui.close()


# ----- chat view ---------------------------------------------------------
def test_chat_view_keeps_a_conversation(root) -> None:
    from navya.ui.chat import ChatView

    chat = ChatView(root)
    chat.user("What files are in my workspace?")
    chat.begin_turn("DRY RUN")
    chat.activity("workspace.list_files", "step")
    chat.activity("workspace.list_files: 2 files", "result")
    chat.end_turn("completed")
    chat.navya("You have 2 files.")
    roles = [role for role, _ in chat.entries]
    assert roles == ["user", "activity", "activity", "navya"]
    assert chat.groups[0].header_text() == "▸ 1 step · done"
    assert "You have 2 files." in chat.get("1.0", "end")
    assert "✓ 2 files  · workspace.list_files" in chat.get("1.0", "end")


def test_finished_steps_fold_into_a_summary_you_can_open(root) -> None:
    from navya.ui.chat import ChatView

    chat = ChatView(root)
    chat.begin_turn("DRY RUN")
    for n in range(3):
        chat.activity(f"workspace.step_{n}", "step")
    chat.end_turn("completed")
    group = chat.groups[-1]
    assert not group.open and group.header_text() == "▸ 3 steps · done"
    group.toggle()
    assert group.open and group.header_text().startswith("▾ 3 steps")


def test_copy_a_bubble_with_right_click(root) -> None:
    from navya.ui.chat import ChatView

    chat = ChatView(root)
    bubble = chat.navya("Copy me")
    bubble.copy()
    assert root.clipboard_get() == "Copy me"


def test_window_is_a_chat(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    assert ui.chat.entries[0][0] == "navya"  # the greeting
    ui.goal.insert("1.0", "List the files in my workspace")
    ui.goal.bind("<Return>")  # Enter sends
    ui._on_enter(None)
    pump(root, lambda: ui.status.get().startswith("Finished"))
    roles = [role for role, _ in ui.chat.entries]
    assert ("user", "List the files in my workspace") in ui.chat.entries
    assert ui.goal.get("1.0", "end").strip() == ""  # the box is cleared once sent
    assert "activity" in roles and roles[-1] == "navya"
    assert ui.chat.entries[-1][1].startswith("Done")


def test_shift_enter_adds_a_line_instead_of_sending(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.goal.insert("1.0", "first line")
    ui.goal.event_generate("<Shift-Return>")
    root.update()
    assert ui.goal.get("1.0", "end").strip() == "first line"
    assert not any(role == "user" for role, _ in ui.chat.entries)


def test_dry_run_reply_says_how_to_do_it_for_real(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.goal.insert("1.0", "Create a file named a.txt with text: hi")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    assert "Allow real actions" in ui.chat.entries[-1][1]


def test_new_conversation_clears_the_chat(root, tmp_path: Path) -> None:
    from navya.ui.app import EXAMPLES, NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.chat.user("hello")
    ui.new_chat_button.invoke()
    assert [role for role, _ in ui.chat.entries] == ["navya"]
    ui.example_buttons[0].invoke()
    assert ui.goal.get("1.0", "end").strip() == EXAMPLES[0][1]


# ----- themes -------------------------------------------------------------
def test_light_and_dark_palettes_pair_every_colour() -> None:
    from navya.ui.palette import THEMES

    dark, light = THEMES["dark"], THEMES["light"]
    assert dark.keys() == light.keys()
    # one colour per role, so switching back and forth is lossless
    assert len(set(dark.values())) == len(dark) and len(set(light.values())) == len(light)


def test_theme_switch_recolours_the_window_and_is_remembered(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp
    from navya.ui.palette import THEMES

    ui = NavyaApp(root, base_dir=tmp_path)
    ui.chat.user("hello")
    assert ui.theme == "dark"
    ui.theme_button.invoke()
    assert ui.theme == "light"
    assert ui.chat.canvas.cget("bg") == THEMES["light"]["SURFACE"]
    assert ui.goal.cget("bg") == THEMES["light"]["CARD"]
    assert ("user", "hello") in ui.chat.entries  # the conversation stays
    ui.chat.navya("new reply")  # new messages use the light colours too
    root.update()
    again = NavyaApp(root, base_dir=tmp_path)
    assert again.theme == "light"
    again.theme_button.invoke()
    assert again.goal.cget("bg") == THEMES["dark"]["CARD"]


def test_greeting_follows_the_clock() -> None:
    from navya.ui.app import greeting

    assert [greeting(h) for h in (8, 14, 19, 2)] == [
        "Good morning!", "Good afternoon!", "Good evening!", "Hi there, night owl!"]


def test_typing_while_navya_works_steers_it(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui._set_busy(True)
    assert str(ui.run_button.cget("state")) == "normal"  # you can still send a note
    assert "note" in ui.placeholder.cget("text").lower()
    ui.session.steer = lambda text: "noted"  # type: ignore[method-assign]
    ui.goal.insert("1.0", "use the other file")
    ui.start()
    assert ("user", "use the other file") in ui.chat.entries
    assert ui.goal.get("1.0", "end").strip() == ""
    assert any("next step" in text for role, text in ui.chat.entries if role == "activity")

    ui.session.steer = lambda text: "fixed plan"  # type: ignore[method-assign]
    ui.goal.insert("1.0", "stop after this")
    ui.start()
    assert ui.goal.get("1.0", "end").strip() == "stop after this"  # kept for you
    assert "Simple mode" in ui.chat.entries[-1][1]
    ui._set_busy(False)
    assert "note" not in ui.placeholder.cget("text").lower()


def test_quick_bar_runs_a_task_without_the_big_window(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    bar = ui.quickbar
    assert not bar.visible
    ui.toggle_quickbar()
    assert bar.visible
    bar.entry.insert(0, "List the files in my workspace")
    bar.send()
    assert bar.entry.get() == ""
    pump(root, lambda: ui.status.get().startswith("Finished"))
    assert bar.message.get().startswith("Done")  # the reply shows under the bar
    assert ("user", "List the files in my workspace") in ui.chat.entries  # and in the chat
    bar.hide()
    assert not bar.visible


def test_quick_bar_steers_a_running_task(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    ui._set_busy(True)
    ui.session.steer = lambda text: "noted"  # type: ignore[method-assign]
    ui.toggle_quickbar()
    ui.quickbar.entry.insert(0, "use the other file")
    ui.quickbar.send()
    assert ("user", "use the other file") in ui.chat.entries
    assert "next step" in ui.quickbar.message.get()
    ui._set_busy(False)
    ui.quickbar.hide()


def test_quick_bar_sits_at_the_top_centre(root, tmp_path: Path) -> None:
    from navya.ui.quickbar import bar_geometry

    x, y, width = bar_geometry(screen_width=1920, scale=1.0)
    assert y < 40 and abs((x + width / 2) - 960) <= 1 and 500 <= width <= 900


def test_settings_panel_saves_instructions_resume_and_pointer_speed(root, tmp_path: Path) -> None:
    from navya.tools import desktop
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, confirm=lambda *_a: True)
    ui._memory.remember("My cat is called Biscuit")
    ui.open_settings()
    panel = ui.settings_panel
    panel.instructions.insert("1.0", "Keep answers short.")
    panel.auto_resume.set(True)
    panel.pointer_speed.set("slow")
    panel.save()
    assert ui.settings_panel is None  # closed
    assert ui.session.instructions == "Keep answers short."
    assert ui.session.auto_resume == 3.0
    assert desktop._GLIDE["seconds"] == 0.7

    again = NavyaApp(root, base_dir=tmp_path, confirm=lambda *_a: True)
    assert again.session.instructions == "Keep answers short." and again.session.auto_resume == 3.0
    again.open_settings()
    assert again.settings_panel.instructions.get("1.0", "end").strip() == "Keep answers short."
    again.settings_panel.forget_everything()
    assert again._memory.all() == []
    again.settings_panel.cancel()
    desktop.set_pointer_speed(0.25)


def test_tray_menu_actions(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp
    from navya.ui.tray import MENU

    assert [a for _l, a in MENU if a] == ["open", "quickbar", "stop", "settings", "quit"]
    ui = NavyaApp(root, base_dir=tmp_path)
    stopped = []
    ui.session.stop = lambda: stopped.append(True)  # type: ignore[method-assign]
    ui.tray_action("quickbar")
    assert ui.quickbar.visible
    ui.tray_action("quickbar")
    ui.tray_action("stop")
    assert stopped == [True]
    ui.tray_action("settings")
    assert ui.settings_panel is not None
    ui.settings_panel.cancel()


def test_undo_button_puts_back_what_a_task_changed(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    confirms: list[str] = []
    ui = NavyaApp(root, base_dir=tmp_path,
                  confirm=lambda title, message: confirms.append(message) or True,
                  approval_dialog=lambda _r: True)
    ui.live_check.invoke()
    ui.goal.insert("1.0", "Create a file named undo-me.txt with text: hi")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    made = tmp_path / "data" / "workspace" / "undo-me.txt"
    assert made.exists()
    assert "Undo" in ui.turn_buttons  # offered on the reply
    ui.turn_buttons["Undo"]()
    assert not made.exists()
    assert any("undo-me.txt" in m for m in confirms)  # you saw what would be undone
    assert "Removed undo-me.txt" in ui.chat.entries[-1][1]


def test_quick_bar_mic_fills_the_bar_for_you_to_check(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, listen=lambda: "what time is it")
    ui.toggle_quickbar()
    ui.quickbar.mic_button.invoke()
    pump(root, lambda: ui.quickbar.entry.get() == "what time is it")
    assert "Enter" in ui.quickbar.message.get()  # not run until you press Enter
    assert not ui._busy
    ui.quickbar.hide()


def test_quick_bar_mic_says_when_it_heard_nothing(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    def deaf() -> str:
        raise RuntimeError("No microphone found.")

    ui = NavyaApp(root, base_dir=tmp_path, listen=deaf)
    ui.toggle_quickbar()
    ui.quickbar.mic_button.invoke()
    pump(root, lambda: "microphone" in ui.quickbar.message.get())
    ui.quickbar.hide()


def _a_past_task(root, tmp_path: Path, **extra):
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path, **extra)
    ui.goal.insert("1.0", "What time is it?")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    rows = [r for r in ui.history.get_children() if r != "hint"]
    assert rows
    return ui, rows[0]


def test_run_again_repeats_a_past_task(root, tmp_path: Path) -> None:
    ui, row = _a_past_task(root, tmp_path)
    before = len(ui.chat.entries)
    ui.history_action("again", row)
    assert ("user", "What time is it?") in ui.chat.entries[before:]
    pump(root, lambda: not ui._busy)


def test_make_it_a_routine_schedules_the_task(root, tmp_path: Path) -> None:
    asked: list[str] = []

    def ask(title: str, prompt: str, default: str) -> str:
        asked.append(default)
        return "every weekday at 9"

    ui, row = _a_past_task(root, tmp_path, ask_text=ask)
    ui.history_action("routine", row)
    items = ui._schedule.items()
    assert asked == ["every day at 9 am"]
    assert len(items) == 1 and items[0]["kind"] == "routine"
    assert items[0]["text"] == "What time is it?" and items[0]["rule"]["repeat"] == "weekdays"
    assert ui.schedule_list.get_children()  # shows up under Scheduled
    assert "routine" in ui.chat.entries[-1][1].casefold()


def test_routine_with_a_bad_time_says_why_and_saves_nothing(root, tmp_path: Path) -> None:
    ui, row = _a_past_task(root, tmp_path, ask_text=lambda *_a: "whenever")
    ui.history_action("routine", row)
    assert ui._schedule.items() == []
    assert "time" in ui.chat.entries[-1][1].casefold()


def test_cancelling_the_routine_question_does_nothing(root, tmp_path: Path) -> None:
    ui, row = _a_past_task(root, tmp_path, ask_text=lambda *_a: None)
    entries = len(ui.chat.entries)
    ui.history_action("routine", row)
    assert ui._schedule.items() == [] and len(ui.chat.entries) == entries


def test_history_menu_offers_the_actions(root, tmp_path: Path) -> None:
    ui, _row = _a_past_task(root, tmp_path)
    labels = [ui.history_menu.entrycget(i, "label")
              for i in range(ui.history_menu.index("end") + 1)
              if ui.history_menu.type(i) == "command"]
    assert labels == ["Run again", "Edit, then run", "Make it a routine…"]


def test_watch_results_show_in_chat_and_as_a_notification(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp
    from navya.watch import shared_watcher

    told: list[tuple[str, str]] = []
    ui = NavyaApp(root, base_dir=tmp_path, notifier=lambda t, m: told.append((t, m)))
    shared_watcher().notify("Happened", "Calculator shows “42”")
    pump(root, lambda: bool(told))
    assert told == [("Navya: happened", "Calculator shows “42”")]
    assert "Calculator shows “42”" in ui.chat.entries[-1][1]
    ui.close()


def test_finished_task_notifies_only_when_navya_is_in_the_background(root, tmp_path: Path,
                                                                      monkeypatch) -> None:
    from navya.ui.app import NavyaApp

    told: list[tuple[str, str]] = []
    ui = NavyaApp(root, base_dir=tmp_path, notifier=lambda t, m: told.append((t, m)))
    monkeypatch.setattr(ui, "in_background", lambda: False)
    ui.goal.insert("1.0", "What time is it?")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    assert told == []
    monkeypatch.setattr(ui, "in_background", lambda: True)
    ui.goal.insert("1.0", "What time is it?")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished") and bool(told))
    assert told[0][0] == "Navya: task finished"


def test_notifications_can_be_turned_off(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    told: list[tuple[str, str]] = []
    ui = NavyaApp(root, base_dir=tmp_path, notifier=lambda t, m: told.append((t, m)))
    ui.prefs.update(notifications=False)
    ui.notify("Task finished", "x")
    assert told == []
    ui.open_settings()
    assert ui.settings_panel is not None
    ui.settings_panel.notifications.set(True)
    ui.settings_panel.save()
    assert ui.prefs.notifications is True
    ui.notify("Task finished", "x")
    assert told == [("Navya: task finished", "x")]


def test_tray_notify_builds_a_balloon(monkeypatch) -> None:
    from navya.ui import tray as tray_module

    calls: list = []

    class FakeGui:
        NIF_INFO, NIM_MODIFY = 0x10, 1
        NIF_ICON, NIF_MESSAGE, NIF_TIP = 2, 1, 4

        @staticmethod
        def Shell_NotifyIcon(action, data):
            calls.append((action, data))

    icon = tray_module.TrayIcon(lambda _a: None, Path("x.ico"))
    icon.hwnd, icon._icon_handle = 77, 5
    monkeypatch.setattr(tray_module, "_win32gui", lambda: FakeGui)
    assert icon.notify("Navya: happened", "Calculator shows 42") is True
    action, data = calls[0]
    assert action == FakeGui.NIM_MODIFY and data[0] == 77
    assert "Calculator shows 42" in data and "Navya: happened" in data


def test_settings_private_apps_list_takes_effect(root, tmp_path: Path, monkeypatch) -> None:
    from navya import privacy
    from navya.tools.desktop import WindowInfo
    from navya.ui.app import NavyaApp

    monkeypatch.delenv("NAVYA_PRIVATE_APPS", raising=False)
    ui = NavyaApp(root, base_dir=tmp_path)
    try:
        ui.open_settings()
        panel = ui.settings_panel
        assert panel is not None
        panel.private_apps.insert("1.0", "journal.exe\nTax return\n")
        panel.save()
        assert ui.prefs.private_apps == ["journal.exe", "Tax return"]
        assert privacy.is_private(WindowInfo(1, "Tax return 2026 - Excel", "excel.exe"))
    finally:
        privacy.set_user_private([])


def _seed_history(tmp_path: Path, goal: str, days: int) -> None:
    from datetime import datetime, timedelta
    from uuid import uuid4

    from navya.history import TaskHistory
    from navya.schemas import TaskPlan, TaskResult, TaskState, ToolCall, ToolResult

    history = TaskHistory(tmp_path / "data" / "history.db")
    for n in range(days):
        plan = TaskPlan(task_id=uuid4(), goal=goal, summary="s",
                        steps=[ToolCall(name="system.time", arguments={}, expected_outcome="o")])
        result = TaskResult(task_id=plan.task_id, state=TaskState.COMPLETED,
                            results=[ToolResult(tool_name="system.time", success=True,
                                                message="ok")])
        history.record(plan, result, datetime.now().astimezone() - timedelta(days=n + 1))


def test_new_chat_shows_suggestions_from_your_history(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    _seed_history(tmp_path, "What time is it?", 3)
    ui = NavyaApp(root, base_dir=tmp_path)
    assert [b.cget("text") for b in ui.suggestion_buttons] == ["★  What time is it?"]
    ui.suggestion_buttons[0].invoke()
    assert ui.goal.get("1.0", "end-1c") == "What time is it?"  # filled, not run


def test_no_suggestions_row_without_history(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    assert ui.suggestion_buttons == []


def test_third_day_reply_offers_a_routine(root, tmp_path: Path) -> None:
    from navya.ui.app import NavyaApp

    _seed_history(tmp_path, "What time is it?", 2)
    asked: list[str] = []
    ui = NavyaApp(root, base_dir=tmp_path,
                  ask_text=lambda _t, _p, default: asked.append(default) or default)
    ui.goal.insert("1.0", "What time is it?")
    ui.run_button.invoke()
    pump(root, lambda: ui.status.get().startswith("Finished"))
    assert "Make it a routine" in ui.turn_buttons
    ui.turn_buttons["Make it a routine"]()
    assert asked and asked[0].startswith("every day at ")
    assert [i["text"] for i in ui._schedule.items()] == ["What time is it?"]


def test_text_size_setting_resizes_the_chat_at_once(root, tmp_path: Path) -> None:
    from tkinter import font as tkfont

    from navya.ui.app import NavyaApp

    ui = NavyaApp(root, base_dir=tmp_path)
    bubble = ui.chat.navya("Hello there")

    def size(widget) -> int:
        return abs(int(tkfont.nametofont(str(widget.cget("font"))).cget("size")))

    normal_bubble, normal_box = size(bubble.label), size(ui.goal)
    ui.open_settings()
    panel = ui.settings_panel
    assert panel is not None
    panel.text_size.set("x-large")
    panel.save()
    assert ui.prefs.text_size == "x-large"
    assert size(bubble.label) > normal_bubble and size(ui.goal) > normal_box
    later = ui.chat.navya("A new message")
    assert size(later.label) == size(bubble.label)

    again = NavyaApp(root, base_dir=tmp_path)  # remembered next time
    assert again.prefs.text_size == "x-large"
