from __future__ import annotations

from pathlib import Path

from navya.controller import TaskController
from navya.schemas import TaskPlan, TaskState, ToolCall
from navya.tools.screenshot import ScreenshotService, register_screenshot_tool


class FakeImage:
    """A small image double that records local PNG saving."""

    def __init__(self) -> None:
        self.saved_paths: list[Path] = []

    def save(self, path: Path, format: str) -> None:
        assert format == "PNG"
        self.saved_paths.append(path)
        path.write_bytes(b"fake-png")


def test_capture_writes_one_explicit_local_png(tmp_path: Path) -> None:
    image = FakeImage()
    service = ScreenshotService(tmp_path / "captures", capture_image=lambda: image)

    result = service.capture()

    assert result.path.parent == tmp_path / "captures"
    assert result.path.suffix == ".png"
    assert result.path.read_bytes() == b"fake-png"
    assert result.bytes_written == 8
    assert image.saved_paths == [result.path]


def test_capture_does_not_run_until_explicitly_requested(tmp_path: Path) -> None:
    calls = 0

    def capture_image() -> FakeImage:
        nonlocal calls
        calls += 1
        return FakeImage()

    service = ScreenshotService(tmp_path / "captures", capture_image=capture_image)

    assert calls == 0
    service.capture()
    assert calls == 1


def test_capture_tool_is_registered_as_read_only(
    tmp_path: Path, runtime_factory
) -> None:
    image = FakeImage()
    service = ScreenshotService(tmp_path / "captures", capture_image=lambda: image)
    settings, registry, policy, audit = runtime_factory()
    register_screenshot_tool(registry, service)
    plan = TaskPlan(
        goal="Capture the screen",
        summary="Capture one visible screenshot.",
        steps=[
            ToolCall(name="screen.capture", expected_outcome="A local PNG is created.")
        ],
    )

    result = TaskController(settings, registry, policy, audit).run(plan)

    assert result.state is TaskState.COMPLETED
    assert result.results[0].data["bytes_written"] == 8
    assert image.saved_paths
