"""Record a demonstration for teach-by-showing.

Low-level Windows hooks see every key, so this module is careful about what it keeps:
- a key is sorted at once into a step key (Enter, Tab, Ctrl+S ...), "typing", or nothing;
  the character itself is never stored or passed on;
- typing is recorded as the field's final text, read once (UI Automation) when the user
  moves on, and never from a password field;
- Alt and Windows-key shortcuts and the clipboard are never recorded; nor is input that
  software injected (only the user's own mouse and keyboard count).
Recording ends with Esc pressed twice, or after five minutes.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from navya.teach import Clicked, Event, Pressed, Target, Typed, _refusal
from navya.tools.desktop import KEY_SEQUENCES

MAX_SECONDS = 300.0
_DOUBLE_ESCAPE = 1.5

_NAMED = {0x0D: "Enter", 0x1B: "Escape", 0x71: "F2", 0x74: "F5", 0x21: "PageUp", 0x22: "PageDown"}
_CTRL_NAMED = {0x24: "Home", 0x23: "End", 0x0D: "Enter", 0x6B: "Plus", 0xBB: "Plus",
               0x6D: "Minus", 0xBD: "Minus"}
_EDITING = {0x20, 0x08, 0x2E, 0x25, 0x26, 0x27, 0x28, 0x24, 0x23}  # space, backspace, delete, arrows, home, end
_MODIFIERS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x14}


def classify_key(vk: int, ctrl: bool, shift: bool, alt: bool, win: bool
                 ) -> tuple[str, str | None] | None:
    """('key', name) for a step key, ('typing', None) for typing, None to ignore."""

    if alt or win or vk in _MODIFIERS:
        return None
    if ctrl:
        if 0x41 <= vk <= 0x5A:
            name = "Ctrl+" + ("Shift+" if shift else "") + chr(vk)
        elif vk in _CTRL_NAMED:
            name = "Ctrl+" + _CTRL_NAMED[vk]
        else:
            return None
        return ("key", name) if name in KEY_SEQUENCES else None
    if vk == 0x09:
        return ("key", "Shift+Tab" if shift else "Tab")
    if vk in _NAMED:
        return ("key", _NAMED[vk])
    # VK_PACKET (0xE7): characters from input methods, the emoji panel or handwriting.
    printable = 0x30 <= vk <= 0x5A or 0x60 <= vk <= 0x6F or 0xBA <= vk <= 0xE2 or vk == 0xE7
    return ("typing", None) if printable or vk in _EDITING else None


class Probe(Protocol):
    def element_at(self, x: int, y: int) -> dict[str, Any] | None: ...
    def focused_element(self) -> dict[str, Any] | None: ...
    def read_text(self, handle: int, name: str) -> str | None: ...


def _target(element: dict[str, Any], with_control: bool = True, ocr_text: str = "") -> Target:
    window = element["window"]
    if not with_control:
        return Target(window.title, window.process.casefold(), "", "")
    kind = str(element.get("control_type", "")).split(".")[-1]
    return Target(window.title, window.process.casefold(), str(element.get("name") or ""), kind,
                  bool(element.get("password", False)), ocr_text)


class Recorder:
    """Turns clicks, typing activity and step keys into teach events."""

    def __init__(
        self,
        probe: Probe,
        clock: Callable[[], float] = time.monotonic,
        private: Callable[[Target], bool] | None = None,
    ) -> None:
        self.probe, self.clock, self.private = probe, clock, private
        self.events: list[Event] = []
        self.stopped = False
        self._started = clock()
        self._field: dict[str, Any] | None = None  # the field being typed into
        self._field_text: str | None = None  # its text at the last pause, if a later read fails
        self._dirty = False
        self._last_escape: float | None = None

    def _alive(self) -> bool:
        if not self.stopped and self.clock() - self._started > MAX_SECONDS:
            self.stop()
        return not self.stopped

    def _checkpoint(self) -> None:
        field, earlier = self._field, self._field_text
        self._field, self._field_text, self._dirty = None, None, False
        if field is None:
            return
        target = _target(field)
        if target.password:  # never read: recorded only so the review can say it was skipped
            self.events.append(Typed(target, ""))
            return
        text = self._read(field)
        self.events.append(Typed(target, text if text is not None else earlier or ""))

    def _read(self, field: dict[str, Any]) -> str | None:
        name = str(field.get("name") or "")
        if not name or field.get("password"):
            return None
        try:
            return self.probe.read_text(field["window"].handle, name)
        except Exception:  # noqa: BLE001 - the field may be gone (a dialog closed)
            return None

    def on_typing(self) -> None:
        if not self._alive():
            return
        if self._field is None:
            self._field = self.probe.focused_element()
        self._dirty = True

    def on_idle(self) -> None:
        """Typing paused: read the field once, in case it is gone by the time the user moves on."""

        if self._alive() and self._field is not None and self._dirty:
            self._dirty = False
            text = self._read(self._field)
            if text is not None:
                self._field_text = text

    def on_click(self, x: int, y: int) -> None:
        if not self._alive():
            return
        self._checkpoint()
        element = self.probe.element_at(x, y)
        if element is not None:
            target = _target(element)
            if (
                not target.control_name.strip()
                and _refusal(target, self.private) is None
                and callable(ocr_at := getattr(self.probe, "ocr_at", None))
            ):
                label = ocr_at(element["window"].handle, x, y)
                if label:
                    target = _target(element, ocr_text=str(label))
            self.events.append(Clicked(target))

    def on_key(self, name: str) -> None:
        if not self._alive():
            return
        now = self.clock()
        if name == "Escape":
            if self._last_escape is not None and now - self._last_escape <= _DOUBLE_ESCAPE:
                last = self.events[-1] if self.events else None
                if isinstance(last, Pressed) and last.keys == ("Escape",):
                    self.events.pop()
                self.stop()
                return
            self._last_escape = now
        self._checkpoint()
        focused = self.probe.focused_element()
        if focused is not None:
            self.events.append(Pressed(_target(focused, with_control=False), (name,)))

    def stop(self) -> None:
        if not self.stopped:
            self._checkpoint()
            self.stopped = True


class HookSession:  # pragma: no cover - needs a real desktop; exercised by the live check
    """Windows low-level hooks on their own thread, feeding a Recorder on a worker thread."""

    def __init__(self, recorder: Recorder, on_stop: Callable[[], None] = lambda: None,
                 accept_injected: bool = False) -> None:
        # accept_injected is only for automated checks; the user's demonstration never needs it.
        self.recorder, self.on_stop, self.accept_injected = recorder, on_stop, accept_injected
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._thread_id = 0
        self._hooks: list[Any] = []
        self._ready = threading.Event()
        self.error = ""  # why the hooks could not be installed, if they could not

    def start(self) -> None:
        threading.Thread(target=self._hook_loop, daemon=True, name="navya-teach-hooks").start()
        self._ready.wait(5)
        threading.Thread(target=self._work, daemon=True, name="navya-teach-worker").start()

    def stop(self) -> None:
        self._queue.put(("stop", None))

    def _work(self) -> None:
        recorder = self.recorder
        while not recorder.stopped:
            try:
                kind, value = self._queue.get(timeout=0.25)
            except queue.Empty:
                recorder.on_idle()  # a pause in typing: note the field's text so far
                continue
            if kind == "click":
                recorder.on_click(*value)
            elif kind == "typing":
                recorder.on_typing()
            elif kind == "key":
                recorder.on_key(value)
            elif kind == "stop":
                recorder.stop()
        self._unhook()
        self.on_stop()

    def _unhook(self) -> None:
        import ctypes

        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT

    def _hook_loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        lresult = ctypes.c_ssize_t
        hook_proc = ctypes.WINFUNCTYPE(lresult, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = lresult
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hook_proc, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE  # a 64-bit handle, not an int

        class KBD(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]

        class MOUSE(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                        ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]

        def down(vk: int) -> bool:
            return bool(user32.GetAsyncKeyState(vk) & 0x8000)

        def keyboard(code: int, wparam: int, lparam: int) -> int:
            if code == 0 and wparam in (0x0100, 0x0104):  # WM_KEYDOWN, WM_SYSKEYDOWN
                info = ctypes.cast(lparam, ctypes.POINTER(KBD)).contents
                if self.accept_injected or not info.flags & 0x10:  # LLKHF_INJECTED
                    sorted_key = classify_key(
                        int(info.vkCode), ctrl=down(0x11), shift=down(0x10),
                        alt=bool(info.flags & 0x20) or down(0x12), win=down(0x5B) or down(0x5C))
                    if sorted_key is not None:
                        self._queue.put(sorted_key)  # ("typing", None) or ("key", name)
            return int(user32.CallNextHookEx(None, code, wparam, lparam))

        def mouse(code: int, wparam: int, lparam: int) -> int:
            if code == 0 and wparam == 0x0202:  # WM_LBUTTONUP
                info = ctypes.cast(lparam, ctypes.POINTER(MOUSE)).contents
                if self.accept_injected or not info.flags & 0x01:  # LLMHF_INJECTED
                    self._queue.put(("click", (int(info.pt.x), int(info.pt.y))))
            return int(user32.CallNextHookEx(None, code, wparam, lparam))

        keyboard_proc, mouse_proc = hook_proc(keyboard), hook_proc(mouse)
        self._hooks = [keyboard_proc, mouse_proc]  # keep the callbacks alive
        module = kernel32.GetModuleHandleW(None)
        handles = [user32.SetWindowsHookExW(13, keyboard_proc, module, 0),  # WH_KEYBOARD_LL
                   user32.SetWindowsHookExW(14, mouse_proc, module, 0)]     # WH_MOUSE_LL
        if not all(handles):
            self.error = f"Windows refused the input hooks (error {ctypes.GetLastError()})."
            self.recorder.stop()
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for handle in handles:
            if handle:
                user32.UnhookWindowsHookEx(handle)


def _is_private_target(target: Target) -> bool:
    from navya.privacy import is_private
    from navya.tools.desktop import WindowInfo

    return is_private(WindowInfo(0, target.window_title, target.process))


class LiveTeachRun:  # pragma: no cover - needs a real desktop
    """A recording in progress on the real desktop, for the window's Teach button."""

    def __init__(self) -> None:
        from navya.tools.desktop import PywinautoBackend

        backend = PywinautoBackend()
        self.open_before = {w.process.casefold() for w in backend.windows()}
        self.recorder = Recorder(backend, private=_is_private_target)
        self.session = HookSession(self.recorder)
        self.session.start()
        self.error = self.session.error

    def stop(self) -> None:
        self.session.stop()


def record_with_bar(probe: Probe) -> Recorder:  # pragma: no cover - needs a real desktop
    """Show a small 'recording' bar, record until Esc twice, Stop, or five minutes."""

    import tkinter as tk
    from tkinter import ttk

    from navya.ui.app import apply_theme
    from navya.ui.palette import BG, TEXT, dark_title_bar

    recorder = Recorder(probe, private=_is_private_target)
    session = HookSession(recorder)
    root = tk.Tk()
    root.title("Navya - Recording")
    root.configure(bg=BG)
    root.attributes("-topmost", True)
    root.attributes("-toolwindow", True)
    root.resizable(False, False)
    apply_theme(root)
    frame = tk.Frame(root, bg=BG, padx=14, pady=10)
    frame.pack(fill="both")
    tk.Label(frame, text="\u25cf", fg="#ff5c5c", bg=BG, font=("Segoe UI", 12)).pack(side="left")
    tk.Label(frame, text="Navya is watching. Do the task, then press Esc twice.", fg=TEXT, bg=BG,
             font=("Segoe UI", 10)).pack(side="left", padx=(6, 12))
    ttk.Button(frame, text="Stop", command=session.stop).pack(side="left")
    root.update_idletasks()
    root.geometry(f"+{(root.winfo_screenwidth() - root.winfo_reqwidth()) // 2}+12")
    dark_title_bar(root)

    def watch() -> None:
        if recorder.stopped:
            root.destroy()
        else:
            root.after(150, watch)

    session.start()
    root.after(150, watch)
    root.protocol("WM_DELETE_WINDOW", session.stop)
    root.mainloop()
    return recorder
