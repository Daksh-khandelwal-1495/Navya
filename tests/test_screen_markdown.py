from __future__ import annotations

import base64
import io
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from navya.registry import ToolRegistry
from navya.schemas import RiskLevel
from navya.tools.ocr import OcrLine, lines_to_markdown, register_ocr_tool
from navya.tools.vision import DESCRIBE_TOOL, register_vision_tool


def line(text: str, x: float, y: float, h: float = 20) -> OcrLine:
    return OcrLine(text=text, x=x, y=y, height=h)


def test_lines_on_the_same_row_become_a_table_row() -> None:
    md = lines_to_markdown([
        line("Status", 900, 210), line("Invoice", 40, 212), line("Customer", 280, 211),
        line("INV-1044", 40, 300), line("Aiko Tanaka", 280, 302), line("Overdue", 900, 299),
        line("Customer invoices", 24, 90, 30),
    ])
    assert md.splitlines() == [
        "Customer invoices",
        "| Invoice | Customer | Status |",
        "| --- | --- | --- |",
        "| INV-1044 | Aiko Tanaka | Overdue |",
    ]


def test_two_part_rows_stay_plain_text() -> None:
    assert lines_to_markdown([line("Name:", 10, 10), line("Priya", 120, 11)]) == "Name: Priya"


def test_empty_screen() -> None:
    assert lines_to_markdown([]) == ""


def test_screen_text_tool_returns_markdown_from_positioned_lines() -> None:
    registry = ToolRegistry()
    register_ocr_tool(registry, capture=lambda: "IMG",
                      recognize=lambda _img: [line("A", 0, 0), line("B", 100, 0), line("C", 200, 0)])
    data = registry.get("screen.read_text").handler(registry.validate_arguments("screen.read_text", {}))
    assert data["text"] == "| A | B | C |\n| --- | --- | --- |"
    assert data["format"] == "markdown"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OCR")
def test_real_windows_ocr_rebuilds_a_table() -> None:
    from navya.tools.ocr import windows_ocr_lines

    img = Image.new("RGB", (900, 200), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("segoeui.ttf", 18)
    for c, cell in enumerate(["Invoice", "Customer", "Status"]):
        draw.text((20 + c * 280, 30), cell, font=font, fill="black")
    for c, cell in enumerate(["INV-1044", "Aiko Tanaka", "Overdue"]):
        draw.text((20 + c * 280, 90), cell, font=font, fill="black")
    md = lines_to_markdown(windows_ocr_lines(img))
    assert "| INV-1044 | Aiko Tanaka | Overdue |" in md


class FakeVision:
    def __init__(self) -> None:
        self.calls: list[tuple[bytes, str]] = []

    def describe_image(self, png: bytes, prompt: str) -> str:
        self.calls.append((png, prompt))
        return "# Invoices\n| Invoice | Status |"


def test_describe_tool_sends_one_downscaled_screenshot_and_marks_output_untrusted() -> None:
    vision = FakeVision()
    registry = ToolRegistry()
    register_vision_tool(registry, vision, capture=lambda: Image.new("RGB", (3840, 2160), "white"))
    tool = registry.get(DESCRIBE_TOOL)
    assert tool.risk is RiskLevel.EXTERNAL_SIDE_EFFECT
    data = tool.handler(registry.validate_arguments(DESCRIBE_TOOL, {"question": "Which invoice is overdue?"}))
    assert data["markdown"].startswith("# Invoices") and data["untrusted_content"] is True
    png, prompt = vision.calls[0]
    assert Image.open(io.BytesIO(png)).width <= 1600
    assert "Which invoice is overdue?" in prompt


def test_openai_model_sends_images_in_chat_format() -> None:
    from navya.planners.openai_compat import OpenAICompatibleModel

    sent: list[dict] = []

    def post(_url, payload, _headers):
        sent.append(payload)
        return {"choices": [{"message": {"content": "# Title"}}]}

    model = OpenAICompatibleModel("m", "k", "https://integrate.api.nvidia.com/v1", post=post)
    assert model.describe_image(b"PNGDATA", "describe", model="vision-x") == "# Title"
    content = sent[0]["messages"][0]["content"]
    assert sent[0]["model"] == "vision-x" and "response_format" not in sent[0]
    assert content[0] == {"type": "text", "text": "describe"}
    assert content[1]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(b"PNGDATA").decode()


def test_cli_registers_cloud_vision_only_with_its_own_opt_in(tmp_path: Path, monkeypatch) -> None:
    from navya import cli

    monkeypatch.chdir(tmp_path)
    for name, value in {"NAVYA_CLOUD_ENABLED": "1", "NAVYA_CLOUD_PROVIDER": "nvidia",
                        "NAVYA_NVIDIA_API_KEY": "nvapi-x"}.items():
        monkeypatch.setenv(name, value)
    assert DESCRIBE_TOOL not in cli.build_controller().registry.names()
    monkeypatch.setenv("NAVYA_CLOUD_SHARE_SCREENSHOTS", "1")
    controller = cli.build_controller()
    assert DESCRIBE_TOOL in controller.registry.names()
    assert controller.policy.evaluate(RiskLevel.EXTERNAL_SIDE_EFFECT, DESCRIBE_TOOL).requires_approval
