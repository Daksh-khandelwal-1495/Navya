"""On-screen Spotlight: a dim layer with a clear cutout, and a glowing ring with a caption.

Two borderless, always-on-top, click-through windows cover the whole desktop. The dim
layer is semi-transparent black with a fully transparent hole over the target; the glow
layer is transparent except for the ring and the caption pill. Clicks pass through both
(WS_EX_TRANSPARENT), and Navya's own screen captures hide them first (capture_guard), so
they show up in a screen recording but never in what Navya reads.
"""

from __future__ import annotations

import sys
import tkinter as tk
from collections.abc import Callable
from tkinter import font as tkfont
from typing import Any

from navya import capture_guard
from navya.spotlight import Frame, Rect

_KEY = "#010203"  # painted pixels of this colour are see-through
_TONES = {  # inner glow -> outer glow
    "act": ("#7fd8ff", "#3aa9e6", "#1d6fa5", "#123f5e"),
    "send": ("#ffd08a", "#ffb347", "#b8741f", "#5e3c10"),
    "private": ("#e2ccff", "#c9a2ff", "#7d5cc0", "#40306a"),
    "guide": ("#b9f6ca", "#5fe08a", "#23a455", "#11552c"),
}
_LABEL = {"act": "NAVYA", "send": "NAVYA · LEAVES YOUR PC", "private": "NAVYA · PRIVATE",
          "guide": "NAVYA · SHOW ME HOW"}
_DIM_ALPHA = 0.42
_STEPS = 7  # frames for the ring to glide to a new target


def virtual_screen() -> Rect:
    """The whole desktop across monitors, in physical pixels."""

    if sys.platform != "win32":
        return (0, 0, 1920, 1080)
    import ctypes

    metrics = ctypes.windll.user32.GetSystemMetrics
    left, top = metrics(76), metrics(77)
    return (left, top, left + metrics(78), top + metrics(79))


def _click_through(window: tk.Toplevel) -> int:
    """Let clicks fall through the window; returns its HWND (0 off Windows)."""

    if sys.platform != "win32":
        return 0
    import ctypes

    window.update_idletasks()
    hwnd = int(window.wm_frame(), 16)
    gwl_exstyle = -20
    styles = 0x80000 | 0x20 | 0x80 | 0x8000000  # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
    user32 = ctypes.windll.user32
    user32.SetWindowLongW(hwnd, gwl_exstyle, user32.GetWindowLongW(hwnd, gwl_exstyle) | styles)
    return hwnd


def _rounded(canvas: tk.Canvas, box: tuple[float, float, float, float], radius: float,
             **options: Any) -> int:
    x1, y1, x2, y2 = box
    r = max(2.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
              x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(points, smooth=True, **options)


class TkSpotlightView:
    """The Spotlight drawn with Tk. ``post`` runs a callable on the Tk thread."""

    def __init__(self, root: tk.Misc, post: Callable[[Callable[[], None]], None]) -> None:
        self.root, self.post = root, post
        self.screen = virtual_screen()
        left, top, right, bottom = self.screen
        geometry = f"{right - left}x{bottom - top}+{left}+{top}"
        self.dim = self._layer(geometry, "black", _DIM_ALPHA)
        self.glow = self._layer(geometry, _KEY, 1.0)
        self.dim_canvas = tk.Canvas(self.dim, bg="black", highlightthickness=0)
        self.glow_canvas = tk.Canvas(self.glow, bg=_KEY, highlightthickness=0)
        for canvas in (self.dim_canvas, self.glow_canvas):
            canvas.pack(fill="both", expand=True)
        self.caption_font = tkfont.Font(family="Segoe UI Semibold", size=15)
        self.label_font = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self.hwnds = [_click_through(self.dim), _click_through(self.glow)]
        self.dim.withdraw()
        self.glow.withdraw()
        self.visible = {"dim": False, "glow": False}
        self.ring: tuple[float, float, float, float] | None = None
        self._tick = 0
        self._shown = 0  # counts shows, so a delayed hide skips newer ones
        self._job: str | None = None
        self._token = capture_guard.register(self._os_hide, self._os_show)

    def _layer(self, geometry: str, bg: str, alpha: float) -> tk.Toplevel:
        layer = tk.Toplevel(self.root, bg=bg)
        layer.overrideredirect(True)
        layer.geometry(geometry)
        layer.attributes("-topmost", True)
        try:
            layer.attributes("-transparentcolor", _KEY)
            layer.attributes("-alpha", alpha)
        except tk.TclError:
            pass
        return layer

    # Called from any thread by capture_guard: plain Win32 calls, no Tk.
    def _os_hide(self) -> None:
        if sys.platform == "win32":
            import ctypes

            for hwnd in self.hwnds:
                ctypes.windll.user32.ShowWindow(hwnd, 0)

    def _os_show(self) -> None:
        if sys.platform == "win32":
            import ctypes

            for name, hwnd in zip(("dim", "glow"), self.hwnds, strict=True):
                if self.visible[name]:
                    ctypes.windll.user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE

    # SpotlightView protocol (worker thread)
    def show(self, frame: Frame, caption: str, tone: str) -> None:
        self.post(lambda: self._draw(frame, caption, tone))

    def hide(self) -> None:
        self.post(self._hide)

    def annotate(self, marks: list[tuple[Rect, str]], caption: str) -> None:
        self.post(lambda: self._draw_marks(marks, caption))

    def hide_after(self, seconds: float) -> None:
        """Hide later, unless something new is shown first."""

        def schedule() -> None:
            shown = self._shown

            def maybe() -> None:
                if self._shown == shown:
                    self._hide()

            self.root.after(int(seconds * 1000), maybe)

        self.post(schedule)

    def close(self) -> None:
        capture_guard.unregister(self._token)
        for layer in (self.dim, self.glow):
            try:
                layer.destroy()
            except tk.TclError:
                pass

    # Tk thread
    def _local(self, rect: tuple[float, ...]) -> tuple[float, float, float, float]:
        return (rect[0] - self.screen[0], rect[1] - self.screen[1],
                rect[2] - self.screen[0], rect[3] - self.screen[1])

    def _set_visible(self, name: str, layer: tk.Toplevel, show: bool) -> None:
        if show and not self.visible[name]:
            layer.deiconify()
            layer.lift()
        elif not show and self.visible[name]:
            layer.withdraw()
        self.visible[name] = show

    def _hide(self) -> None:
        if self._job is not None:
            self.root.after_cancel(self._job)
            self._job = None
        self.ring = None
        self._set_visible("dim", self.dim, False)
        self._set_visible("glow", self.glow, False)

    def _draw_marks(self, marks: list[tuple[Rect, str]], caption: str) -> None:
        """Explain this screen: a numbered outline on each control and a legend; no dimming."""

        if self._job is not None:
            self.root.after_cancel(self._job)
            self._job = None
        self._shown += 1
        self.ring = None
        self.tone, self.caption = "guide", caption
        self.frame = Frame(None, None, (0, self.screen[1] + 72))
        self._set_visible("dim", self.dim, False)
        self._set_visible("glow", self.glow, True)
        colors = _TONES["guide"]
        canvas = self.glow_canvas
        canvas.delete("all")
        span = self.screen[2] - self.screen[0]
        for rect, number in marks:
            x1, y1, x2, y2 = self._local(rect)
            _rounded(canvas, (x1 - 4, y1 - 4, x2 + 4, y2 + 4), 10, fill="", outline=colors[1],
                     width=3)
            cx, cy = max(18.0, x1 + 2), max(18.0, y1 + 2)  # keep the badge on screen
            canvas.create_oval(cx - 15, cy - 15, cx + 15, cy + 15, fill=colors[2],
                               outline=colors[0], width=2)
            canvas.create_text(cx, cy, text=number, fill="#ffffff", font=self.label_font)
        self._paint_legend(canvas, colors, caption.split(" · "), span)

    def _paint_legend(self, canvas: tk.Canvas, colors: tuple[str, ...], items: list[str],
                      span: float) -> None:
        """The numbered legend, wrapped onto lines that fit the screen, near the bottom."""

        limit = span * 0.6
        lines: list[str] = []
        for item in items:
            if lines and self.caption_font.measure(f"{lines[-1]}   {item}") <= limit:
                lines[-1] = f"{lines[-1]}   {item}"
            else:
                lines.append(item)
        line_h = self.caption_font.metrics("linespace") + 4
        width = max(self.caption_font.measure(line) for line in lines) + 48
        height = 34 + line_h * len(lines) + 14
        x = (span - width) / 2
        y = (self.screen[3] - self.screen[1]) - height - 70
        _rounded(canvas, (x + 3, y + 5, x + width + 3, y + height + 5), 22, fill="#050608",
                 outline="")
        _rounded(canvas, (x, y, x + width, y + height), 22, fill="#14171f", outline=colors[1],
                 width=2)
        canvas.create_oval(x + 22, y + 15, x + 32, y + 25, fill=colors[1], outline="")
        canvas.create_text(x + 40, y + 20, text="NAVYA · WHAT'S ON SCREEN", anchor="w",
                           fill=colors[1], font=self.label_font)
        for n, line in enumerate(lines):
            canvas.create_text(x + 24, y + 34 + n * line_h, text=line, anchor="nw",
                               fill="#f5f7fa", font=self.caption_font)

    def _draw(self, frame: Frame, caption: str, tone: str) -> None:
        self.tone, self.caption, self.frame = tone, caption, frame
        self._shown += 1
        target = self._local(frame.ring) if frame.ring else None
        start = self.ring or target
        if self._job is not None:
            self.root.after_cancel(self._job)
        self._set_visible("dim", self.dim, target is not None and frame.cutout is not None)
        self._set_visible("glow", self.glow, True)
        self._animate(start, target, 1)

    def _animate(self, start: tuple[float, float, float, float] | None,
                 target: tuple[float, float, float, float] | None, step: int) -> None:
        if target is not None and start is not None and step <= _STEPS:
            ease = 1 - (1 - step / _STEPS) ** 3
            self.ring = tuple(a + (b - a) * ease for a, b in zip(start, target, strict=True))  # type: ignore[assignment]
        else:
            self.ring = target
        self._tick += 1
        self._paint()
        delay = 16 if step <= _STEPS else 60
        self._job = self.root.after(delay, lambda: self._animate(start, target, step + 1))

    def _paint(self) -> None:
        colors = _TONES.get(self.tone, _TONES["act"])
        dim, glow = self.dim_canvas, self.glow_canvas
        dim.delete("all")
        glow.delete("all")
        if self.ring is not None:
            if self.frame.cutout is not None:
                _rounded(dim, self.ring, 14, fill=_KEY, outline="")
            pulse = (self._tick // 2) % 10
            breathe = pulse if pulse < 5 else 10 - pulse
            for index, color in enumerate(reversed(colors)):
                grow = (3 - index) * 4 + breathe
                x1, y1, x2, y2 = self.ring
                _rounded(glow, (x1 - grow, y1 - grow, x2 + grow, y2 + grow), 16 + grow,
                         fill="", outline=color, width=3 if index < 3 else 4)
        self._paint_caption(glow, colors)

    def _paint_caption(self, canvas: tk.Canvas, colors: tuple[str, ...]) -> None:
        text_w = self.caption_font.measure(self.caption)
        label = _LABEL.get(self.tone, "NAVYA")
        width = max(text_w, self.label_font.measure(label)) + 64
        height = 66
        sx, sy = self.screen[0], self.screen[1]
        if self.ring is not None:
            centre = (self.ring[0] + self.ring[2]) / 2
        else:
            centre = (self.screen[2] - self.screen[0]) / 2
        span = self.screen[2] - self.screen[0]
        x = max(16.0, min(centre - width / 2, span - width - 16))
        y = self.frame.caption_at[1] - sy
        _rounded(canvas, (x + 3, y + 5, x + width + 3, y + height + 5), 22, fill="#050608",
                 outline="")  # soft shadow
        _rounded(canvas, (x, y, x + width, y + height), 22, fill="#14171f", outline=colors[1],
                 width=2)
        canvas.create_oval(x + 22, y + 15, x + 32, y + 25, fill=colors[1], outline="")
        canvas.create_text(x + 40, y + 20, text=label, anchor="w", fill=colors[1],
                           font=self.label_font)
        canvas.create_text(x + 22, y + 45, text=self.caption, anchor="w", fill="#f5f7fa",
                           font=self.caption_font)
        del sx
