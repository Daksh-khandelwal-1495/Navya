"""Spotlight for terminal runs: its own Tk thread, since the terminal has no window loop."""

from __future__ import annotations

import gc
import queue
import threading
from collections.abc import Callable
from typing import Any

from navya.spotlight import Spotlight


class _Gone:
    """Stands in for the view once its thread has ended."""

    def show(self, *_args: object) -> None:
        return None

    def hide(self) -> None:
        return None


class BackgroundSpotlight:
    """Starts a hidden Tk root on a thread of its own; every Tk call happens there."""

    def __init__(self) -> None:
        self._jobs: queue.Queue[Callable[[], None]] = queue.Queue()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="navya-spotlight", daemon=True)
        self.spotlight: Spotlight | None = None
        self._root: Any = None

    def _run(self) -> None:
        self._serve()
        # Tk objects (fonts, windows, the interpreter) must be freed on the thread that made
        # them; collecting here, after every reference is gone, keeps them off the main thread.
        gc.collect()

    def _serve(self) -> None:
        import tkinter as tk

        from navya.ui.spotlight_view import TkSpotlightView, virtual_screen

        try:
            self._root = tk.Tk()
            self._root.withdraw()
            view = TkSpotlightView(self._root, post=self._jobs.put)
        except (tk.TclError, OSError):
            self._root = None
            self._ready.set()
            return
        self.spotlight = Spotlight(view, screen=virtual_screen)
        self._pump()
        self._ready.set()
        self._root.mainloop()
        self.spotlight.view = _Gone()
        while not self._jobs.empty():  # queued jobs hold the view; drop them here
            self._jobs.get_nowait()
        view.close()
        root, self._root = self._root, None
        root.destroy()

    def _quit(self) -> None:
        if self._root is not None:
            self._root.quit()

    def _pump(self) -> None:
        while not self._jobs.empty():
            self._jobs.get_nowait()()
        if self._root is not None:
            self._root.after(15, self._pump)

    def start(self) -> Spotlight | None:
        self._thread.start()
        self._ready.wait(timeout=10)
        return self.spotlight

    def stop(self) -> None:
        if self.spotlight is not None:
            self.spotlight.finish()
            # Never hold the root here: if this thread dropped the last reference, Tcl would
            # be freed on the wrong thread and abort the process.
            self._jobs.put(self._quit)
            self._thread.join(timeout=5)
