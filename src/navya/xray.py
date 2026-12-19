"""Privacy X-Ray: live visual view of what Navya sees (with private windows shielded)."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from navya.privacy import (
    PrivateWindow,
    is_private,
    private_rects,
    redact,
    visible_windows,
)
from navya.tools.ocr import OcrWord, windows_ocr_words
from navya.ui.palette import ACCENT, BG, CARD, MUTED, OK, SURFACE, TEXT
from navya.ui.palette import dark_title_bar as _dark_title_bar

if TYPE_CHECKING:
    from PIL import ImageTk

_SHIELD_BG = "#080d0a"
_PREVIEW_BG = "#202428"


@dataclass(frozen=True, slots=True)
class XRaySnapshot:
    """One privacy-redacted, OCR-annotated view of the user's primary screen."""

    image: Image.Image
    shielded_count: int
    shielded_apps: list[str]
    ocr_word_count: int
    ocr_lines: list[str]
    origin: tuple[int, int] = (0, 0)

    def summary(self) -> str:
        """One-line human summary for the toolbar and CLI (never includes window titles)."""

        noun = "window" if self.shielded_count == 1 else "windows"
        apps = f" ({', '.join(self.shielded_apps)})" if self.shielded_apps else ""
        return (
            f"{self.shielded_count} private {noun} shielded{apps} · "
            f"{self.ocr_word_count} local OCR words · 0 bytes sent"
        )


def capture_primary_screen() -> tuple[Image.Image, tuple[int, int]]:
    """Capture the raw primary monitor and its virtual-screen origin."""

    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined,unused-ignore]
    except (AttributeError, OSError):
        pass
    import mss

    factory = getattr(mss, "MSS", None) or mss.mss
    with factory() as session:
        monitor = session.monitors[1]
        from navya import capture_guard

        with capture_guard.hidden():  # never Navya's own overlays
            pixels = session.grab(monitor)
        image = Image.frombytes("RGB", pixels.size, pixels.rgb)
        origin = (int(monitor["left"]), int(monitor["top"]))
    return image, origin


def _load_font(size: int) -> Any:
    for candidate in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _clip_rect(
    rect: tuple[int, int, int, int], width: int, height: int
) -> tuple[int, int, int, int] | None:
    x1 = max(0, min(width, rect[0]))
    y1 = max(0, min(height, rect[1]))
    x2 = max(0, min(width, rect[2]))
    y2 = max(0, min(height, rect[3]))
    return (x1, y1, x2, y2) if x2 - x1 >= 4 and y2 - y1 >= 4 else None


def _draw_shield(
    draw: ImageDraw.ImageDraw, rect: tuple[int, int, int, int], process: str
) -> None:
    x1, y1, x2, y2 = rect
    draw.rectangle(rect, fill=_SHIELD_BG, outline=OK, width=3)
    w, h = x2 - x1, y2 - y1
    if w < 140 or h < 54:
        return
    title_font = _load_font(max(13, min(20, w // 22)))
    sub_font = _load_font(max(11, min(15, w // 28)))
    headline = "PRIVACY SHIELD  ·  HIDDEN FROM AI"
    sub = process or "private window"
    box_w = min(w - 20, max(240, len(headline) * 10 + 36))
    box_h = 56
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    pill = (cx - box_w // 2, cy - box_h // 2, cx + box_w // 2, cy + box_h // 2)
    draw.rounded_rectangle(pill, radius=10, fill="#101c15", outline=OK, width=2)
    draw.text((cx, cy - 11), headline, fill=OK, font=title_font, anchor="mm")
    draw.text((cx, cy + 12), sub, fill=TEXT, font=sub_font, anchor="mm")


def capture_xray_snapshot(
    *,
    show_ocr: bool = True,
    exclude_rect: tuple[int, int, int, int] | None = None,
    raw_capture: Callable[[], tuple[Image.Image, tuple[int, int]]] | None = None,
    windows_fn: Callable[[], list[PrivateWindow]] | None = None,
    ocr_fn: Callable[[Any], list[list[OcrWord]]] | None = None,
) -> XRaySnapshot:
    """Capture the screen, redact private windows BEFORE OCR, and annotate the result."""

    raw_image, origin = (raw_capture or capture_primary_screen)()
    windows = (windows_fn or visible_windows)()
    ox, oy = origin
    priv_windows = [w for w in windows if is_private(w.window)]
    priv_rects = private_rects(priv_windows, origin)

    # Redact private windows first so unredacted pixels never touch OCR or display.
    ocr_input = redact(raw_image, priv_rects)
    self_rect: tuple[int, int, int, int] | None = None
    if exclude_rect is not None:
        self_rect = _clip_rect(
            (exclude_rect[0] - ox, exclude_rect[1] - oy, exclude_rect[2] - ox, exclude_rect[3] - oy),
            ocr_input.width,
            ocr_input.height,
        )
        if self_rect is not None:
            ImageDraw.Draw(ocr_input).rectangle(self_rect, fill=_PREVIEW_BG)

    run_ocr = ocr_fn or windows_ocr_words
    try:
        lines = run_ocr(ocr_input)
    except Exception:  # noqa: BLE001 - OCR errors degrade cleanly to empty overlays
        lines = []

    rendered = ocr_input.copy()
    draw = ImageDraw.Draw(rendered)
    if show_ocr:
        for line in lines:
            for word in line:
                box = _clip_rect(
                    (
                        int(word.x),
                        int(word.y),
                        int(word.x + word.width),
                        int(word.y + word.height),
                    ),
                    rendered.width,
                    rendered.height,
                )
                if box is not None:
                    draw.rectangle(box, outline=ACCENT, width=2)

    if self_rect is not None:
        draw.rectangle(self_rect, fill=_PREVIEW_BG, outline=MUTED, width=2)
        sw, sh = self_rect[2] - self_rect[0], self_rect[3] - self_rect[1]
        if sw >= 180 and sh >= 48:
            draw.text(
                ((self_rect[0] + self_rect[2]) // 2, (self_rect[1] + self_rect[3]) // 2),
                "NAVYA X-RAY PREVIEW",
                fill=MUTED,
                font=_load_font(14),
                anchor="mm",
            )

    # Always draw private shields on top so private windows remain clearly marked.
    shielded_apps: list[str] = []
    for item, rect in zip(priv_windows, priv_rects, strict=True):
        clipped = _clip_rect(rect, rendered.width, rendered.height)
        if clipped is None:
            continue
        proc = item.window.process or "private"
        if proc not in shielded_apps:
            shielded_apps.append(proc)
        _draw_shield(draw, clipped, proc)

    ocr_lines = [" ".join(w.text for w in line).strip() for line in lines if line]
    word_count = sum(len(line) for line in lines)
    return XRaySnapshot(
        image=rendered,
        shielded_count=len(priv_rects),
        shielded_apps=shielded_apps,
        ocr_word_count=word_count,
        ocr_lines=[line for line in ocr_lines if line][:25],
        origin=origin,
    )


def render_proof_card(
    snapshot: XRaySnapshot, mode_label: str = "Local OCR only"
) -> Image.Image:
    """Wrap an X-Ray frame in a 1280px dark shareable proof card (zero secrets)."""

    card_w = 1280
    pad = 24
    header_h = 68
    footer_h = 52
    inner_w = card_w - pad * 2
    scale = inner_w / max(1, snapshot.image.width)
    inner_h = max(360, round(snapshot.image.height * scale))
    card_h = header_h + inner_h + footer_h

    card = Image.new("RGB", (card_w, card_h), BG)
    draw = ImageDraw.Draw(card)
    draw.rectangle((0, 0, card_w, header_h), fill=SURFACE)
    draw.line((0, header_h, card_w, header_h), fill=CARD, width=2)

    title_font = _load_font(22)
    meta_font = _load_font(15)
    badge_font = _load_font(14)

    draw.text((pad, 22), "NAVYA PRIVACY X-RAY", fill=TEXT, font=title_font)
    draw.text((pad, 46), f"What Navya sees  ·  {mode_label}", fill=MUTED, font=badge_font)

    noun = "WINDOW" if snapshot.shielded_count == 1 else "WINDOWS"
    badge_text = (
        f"SHIELDED: {snapshot.shielded_count} PRIVATE {noun}  ·  {snapshot.ocr_word_count} OCR WORDS"
    )
    badge_color = OK if snapshot.shielded_count > 0 else ACCENT
    pill_w = min(560, max(320, len(badge_text) * 9 + 28))
    pill = (card_w - pad - pill_w, 16, card_w - pad, 52)
    draw.rounded_rectangle(pill, radius=8, fill=CARD, outline=badge_color, width=2)
    draw.text(
        ((pill[0] + pill[2]) // 2, (pill[1] + pill[3]) // 2),
        badge_text,
        fill=badge_color,
        font=badge_font,
        anchor="mm",
    )

    preview = snapshot.image.resize((inner_w, inner_h), Image.Resampling.LANCZOS)
    card.paste(preview, (pad, header_h + 10))
    draw.rectangle((pad, header_h + 10, pad + inner_w, header_h + 10 + inner_h), outline=CARD, width=2)

    apps = ", ".join(snapshot.shielded_apps) if snapshot.shielded_apps else "none open"
    footer = f"Shielded processes: {apps}   ·   Private windows are blacked out before OCR or cloud vision."
    draw.text((pad, card_h - 24), footer, fill=MUTED, font=meta_font, anchor="lm")
    return card


class NavyaXRayWindow:
    """Live 'What Navya Sees' preview window; stops capturing as soon as it closes."""

    def __init__(
        self,
        parent: tk.Misc,
        data_dir: Path,
        on_log: Callable[[str, str], None] | None = None,
        refresh_ms: int = 1_000,
    ) -> None:
        self.parent = parent
        self.data_dir = data_dir
        self._on_log = on_log
        self._refresh_ms = refresh_ms
        self._job: str | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._last_snapshot: XRaySnapshot | None = None
        self._closed = False

        self.window = tk.Toplevel(parent, bg=BG)
        self.window.title("Navya — Privacy X-Ray (What Navya Sees)")
        self.window.geometry("920x620")
        self.window.minsize(640, 440)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        try:
            _dark_title_bar(self.window)
        except (OSError, AttributeError, tk.TclError):
            pass

        self.live = tk.BooleanVar(self.window, value=True)
        self.show_ocr = tk.BooleanVar(self.window, value=True)
        self.status = tk.StringVar(self.window, value="Capturing redacted view...")
        self.ocr_preview = tk.StringVar(self.window, value="")

        top = ttk.Frame(self.window, padding=(14, 10))
        top.pack(fill="x")
        ttk.Label(top, textvariable=self.status).pack(side="left", fill="x", expand=True)
        ttk.Button(top, text="Save proof PNG", command=self.save_proof).pack(side="right", padx=(6, 0))
        ttk.Button(top, text="Refresh", command=self.refresh_once).pack(side="right", padx=(6, 0))
        ttk.Checkbutton(
            top, text="OCR boxes", variable=self.show_ocr,
            command=self.refresh_once, style="Switch.TCheckbutton",
        ).pack(side="right", padx=(6, 6))
        ttk.Checkbutton(
            top, text="Live (1s)", variable=self.live,
            command=self._on_live_toggle, style="Switch.TCheckbutton",
        ).pack(side="right")

        self.canvas = tk.Canvas(self.window, bg=SURFACE, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        self.canvas.bind("<Configure>", lambda _e: self._draw_current(), add="+")

        bottom = ttk.Frame(self.window, padding=(14, 0, 14, 10))
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.ocr_preview, style="Muted.TLabel").pack(anchor="w")

        self.refresh_once()
        self._schedule_next()

    def _self_rect(self) -> tuple[int, int, int, int] | None:
        if self._closed or not self.window.winfo_exists() or not self.window.winfo_viewable():
            return None
        x = self.window.winfo_rootx()
        y = self.window.winfo_rooty()
        w = self.window.winfo_width()
        h = self.window.winfo_height()
        if w <= 1 or h <= 1:
            return None
        return (x, y, x + w, y + h)

    def refresh_once(self) -> None:
        if self._closed or not self.window.winfo_exists():
            return
        try:
            snap = capture_xray_snapshot(
                show_ocr=self.show_ocr.get(),
                exclude_rect=self._self_rect(),
            )
        except Exception as exc:  # noqa: BLE001 - show capture error instead of crashing UI
            self.status.set(f"X-Ray capture failed: {exc}")
            return
        self._last_snapshot = snap
        self.status.set(snap.summary())
        sample = "  |  ".join(snap.ocr_lines[:6])
        self.ocr_preview.set(f"Local OCR sample: {sample[:140]}" if sample else "Local OCR sample: (none)")
        self._draw_current()

    def _draw_current(self) -> None:
        if self._closed or self._last_snapshot is None or not self.canvas.winfo_exists():
            return
        from PIL import ImageTk

        cw = max(200, self.canvas.winfo_width())
        ch = max(140, self.canvas.winfo_height())
        fitted = ImageOps.contain(self._last_snapshot.image, (cw, ch), Image.Resampling.BILINEAR)
        self._photo = ImageTk.PhotoImage(fitted)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self._photo, anchor="center")

    def save_proof(self) -> Path | None:
        if self._last_snapshot is None:
            self.refresh_once()
        if self._last_snapshot is None:
            return None
        self.data_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = self.data_dir / f"xray-proof-{stamp}.png"
        render_proof_card(self._last_snapshot).save(out)
        self.status.set(f"Saved proof card: {out}")
        if self._on_log is not None:
            self._on_log(f"Saved Privacy X-Ray proof: {out}", "result")
        return out

    def _on_live_toggle(self) -> None:
        if self.live.get():
            self._schedule_next()
        elif self._job is not None:
            self.window.after_cancel(self._job)
            self._job = None

    def _schedule_next(self) -> None:
        if self._closed or not self.live.get() or not self.window.winfo_exists():
            return
        if self._job is not None:
            self.window.after_cancel(self._job)
        self._job = self.window.after(self._refresh_ms, self._tick)

    def _tick(self) -> None:
        self._job = None
        if self._closed or not self.live.get() or not self.window.winfo_exists():
            return
        self.refresh_once()
        self._schedule_next()

    def close(self) -> None:
        self._closed = True
        if self._job is not None and self.window.winfo_exists():
            self.window.after_cancel(self._job)
            self._job = None
        if self.window.winfo_exists():
            self.window.destroy()
