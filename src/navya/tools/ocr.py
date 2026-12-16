"""Read on-screen text locally with Windows OCR. The image is never saved."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel
from navya.tools.screenshot import capture_primary_display

_MAX_CHARS = 5_000


class ReadScreenArguments(BaseModel):
    """The screen reading tool takes no arguments."""

    model_config = ConfigDict(extra="forbid")


def windows_ocr(image: Any) -> str:
    """Recognise text in a PIL image with the built-in Windows OCR engine."""

    try:
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter
    except ImportError as exc:
        raise RuntimeError("Screen reading needs the Windows OCR packages.") from exc

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("No Windows OCR language is installed.")
    writer = DataWriter()
    writer.write_bytes(image.convert("RGBA").tobytes("raw", "BGRA"))
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, image.width, image.height
    )

    async def recognize() -> str:
        result = await engine.recognize_async(bitmap)
        return "\n".join(line.text for line in result.lines)

    return asyncio.run(recognize())


def register_ocr_tool(
    registry: ToolRegistry,
    capture: Callable[[], Any] = capture_primary_display,
    recognize: Callable[[Any], str] = windows_ocr,
) -> None:
    """Register ``screen.read_text``: one capture, OCR in memory, text only."""

    registry.register(
        ToolDefinition(
            name="screen.read_text",
            description="Read the text currently visible on the primary screen.",
            input_model=ReadScreenArguments,
            risk=RiskLevel.READ_ONLY,
            handler=lambda _arguments: {
                "text": recognize(capture())[:_MAX_CHARS],
                "untrusted_content": True,
            },
        )
    )
