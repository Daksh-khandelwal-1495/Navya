"""Explicit, local-only screenshot capture for active Navya tasks."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, cast
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from navya.registry import ToolDefinition, ToolRegistry
from navya.schemas import RiskLevel


class ScreenshotImage(Protocol):
    """The narrow image interface required for locally saving a capture."""

    def save(self, path: Path, format: str) -> None:
        """Save the image at a local path in the specified format."""


class CaptureScreenArguments(BaseModel):
    """Typed input for a single explicit screen capture."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True, slots=True)
class ScreenshotResult:
    """Metadata for one explicit locally persisted screenshot."""

    path: Path
    bytes_written: int


def capture_primary_display() -> ScreenshotImage:
    """Capture the primary display only when explicitly invoked by a task."""

    try:
        import mss
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            "Screenshot support requires the mss and Pillow packages."
        ) from exc

    factory = getattr(mss, "MSS", None) or mss.mss
    with factory() as session:
        primary_monitor = session.monitors[1]
        from navya import capture_guard

        with capture_guard.hidden():
            pixels = session.grab(primary_monitor)
        return cast(ScreenshotImage, Image.frombytes("RGB", pixels.size, pixels.rgb))


def cleanup_screenshots(paths: list[Path]) -> int:
    """Delete the given capture files; returns how many were removed."""

    removed = 0
    for path in paths:
        try:
            path.unlink()
            removed += 1
        except FileNotFoundError:
            continue
    return removed


class ScreenshotService:
    """Captures an image only through an explicit, visible task operation."""

    def __init__(
        self,
        capture_dir: Path,
        capture_image: Callable[[], ScreenshotImage] = capture_primary_display,
    ) -> None:
        self.capture_dir = capture_dir.resolve()
        self._capture_image = capture_image

    def capture(self) -> ScreenshotResult:
        """Capture and store one PNG locally; this service has no background mode."""

        image = self._capture_image()
        self.capture_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        path = self.capture_dir / f"navya-{timestamp}-{uuid4().hex[:8]}.png"
        image.save(path, format="PNG")
        return ScreenshotResult(path=path, bytes_written=path.stat().st_size)


def register_screenshot_tool(
    registry: ToolRegistry, service: ScreenshotService
) -> None:
    """Register the explicit, local-only screenshot operation."""

    def capture(_arguments: BaseModel) -> dict[str, int | str]:
        result = service.capture()
        return {"path": str(result.path), "bytes_written": result.bytes_written}

    registry.register(
        ToolDefinition(
            name="screen.capture",
            description="Capture one local screenshot during an active visible task.",
            input_model=CaptureScreenArguments,
            risk=RiskLevel.READ_ONLY,
            handler=capture,
            verifier=lambda _arguments, data: Path(str(data["path"])).is_file()
            and Path(str(data["path"])).stat().st_size > 0,
        )
    )
