"""Read on-screen text locally with Windows OCR and lay it out as Markdown.

Windows OCR reports where each line is; lines at the same height become table
rows, so a table on screen stays a table. The image is never saved or sent.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from navya.privacy import capture_private_safe
from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel

_MAX_CHARS = 5_000


@dataclass(frozen=True, slots=True)
class OcrLine:
    """One recognised line and where it sits on the screen (pixels)."""

    text: str
    x: float
    y: float
    height: float


@dataclass(frozen=True, slots=True)
class OcrWord:
    """One recognised word and its box (pixels)."""

    text: str
    x: float
    y: float
    width: float
    height: float


def windows_ocr_words(image: Any) -> list[list[OcrWord]]:
    """Recognised words with their boxes, grouped by line."""

    return [
        [OcrWord(w.text, w.bounding_rect.x, w.bounding_rect.y, w.bounding_rect.width,
                 w.bounding_rect.height) for w in line.words]
        for line in _recognize(image).lines
    ]


class ReadScreenArguments(BaseModel):
    """The screen reading tool takes no arguments."""

    model_config = ConfigDict(extra="forbid")


def lines_to_markdown(lines: list[OcrLine]) -> str:
    """Group lines into rows by height on screen; rows of 3+ parts become tables."""

    rows: list[list[OcrLine]] = []
    for item in sorted(lines, key=lambda line: line.y + line.height / 2):
        centre = item.y + item.height / 2
        if rows:
            last = rows[-1][-1]
            if abs(centre - (last.y + last.height / 2)) <= max(item.height, last.height) * 0.6:
                rows[-1].append(item)
                continue
        rows.append([item])
    output: list[str] = []
    width = 0  # cells in the table being written, 0 when not in a table
    for row in rows:
        cells = [line.text.strip().replace("|", "/") for line in sorted(row, key=lambda i: i.x)]
        if len(cells) >= 3:
            output.append("| " + " | ".join(cells) + " |")
            if len(cells) != width:
                output.append("| " + " | ".join("---" for _ in cells) + " |")
                width = len(cells)
        else:
            output.append(" ".join(cells))
            width = 0
    return "\n".join(output)


def _bitmap(image: Any) -> Any:
    try:
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter
    except ImportError as exc:
        raise RuntimeError("Screen reading needs the Windows OCR packages.") from exc
    writer = DataWriter()
    writer.write_bytes(image.convert("RGBA").tobytes("raw", "BGRA"))
    return SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, image.width, image.height
    )


def _recognize(image: Any) -> Any:
    from winrt.windows.media.ocr import OcrEngine

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("No Windows OCR language is installed.")
    bitmap = _bitmap(image)

    async def run() -> Any:
        return await engine.recognize_async(bitmap)

    return asyncio.run(run())


def windows_ocr_lines(image: Any) -> list[OcrLine]:
    """Recognised lines with their positions, from the built-in Windows OCR."""

    lines: list[OcrLine] = []
    for line in _recognize(image).lines:
        boxes = [word.bounding_rect for word in line.words]
        if not boxes:
            continue
        top = min(b.y for b in boxes)
        bottom = max(b.y + b.height for b in boxes)
        lines.append(OcrLine(line.text, min(b.x for b in boxes), top, bottom - top))
    return lines


def windows_ocr(image: Any) -> str:
    """Plain recognised text, one line per line."""

    return "\n".join(line.text for line in _recognize(image).lines)


def register_ocr_tool(
    registry: ToolRegistry,
    capture: Callable[[], Any] = capture_private_safe,
    recognize: Callable[[Any], str | list[OcrLine]] = windows_ocr_lines,
) -> None:
    """Register ``screen.read_text``: one capture, OCR in memory, Markdown out."""

    def read(_arguments: BaseModel) -> dict[str, Any]:
        image = capture()
        found = recognize(image)
        if isinstance(found, str):
            text, kind = found, "text"
        else:
            text, kind = lines_to_markdown(found), "markdown"
        data: dict[str, Any] = {"text": text[:_MAX_CHARS], "format": kind, "untrusted_content": True}
        hidden = getattr(image, "info", {}).get("navya_hidden", 0) if image is not None else 0
        if hidden:
            data["private_windows_hidden"] = hidden
        return data

    registry.register(
        ToolDefinition(
            name="screen.read_text",
            description="Read the text on the primary screen (local OCR), laid out as Markdown.",
            input_model=ReadScreenArguments,
            risk=RiskLevel.READ_ONLY,
            handler=read,
        )
    )
