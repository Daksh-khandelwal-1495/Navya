from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
from typer.testing import CliRunner

from navya.privacy import PrivateWindow
from navya.tools.desktop import WindowInfo
from navya.tools.ocr import OcrWord


def _synthetic_scene() -> tuple[Image.Image, list[PrivateWindow], list[OcrWord]]:
    img = Image.new("RGB", (640, 360), "#e8eef5")
    draw = ImageDraw.Draw(img)
    # Public region on left: simulated Notepad
    draw.rectangle((20, 20, 300, 300), fill="white")
    # Private region on right: simulated Password Manager (pixels would be sensitive)
    draw.rectangle((340, 20, 620, 300), fill="#ff3333")
    windows = [
        PrivateWindow(WindowInfo(1, "Untitled - Notepad", "notepad.exe"), (20, 20, 300, 300)),
        PrivateWindow(WindowInfo(2, "MyBank - Secret Vault", "1password.exe"), (340, 20, 620, 300)),
    ]
    words = [
        OcrWord("Shopping", 40, 50, 80, 20),
        OcrWord("list", 128, 50, 35, 20),
    ]
    return img, windows, words


def test_xray_snapshot_blacks_out_private_windows_before_ocr_and_shields_title() -> None:
    from navya.xray import capture_xray_snapshot

    raw, windows, words = _synthetic_scene()
    ocr_inputs: list[Image.Image] = []

    def fake_ocr(image: Any) -> list[list[OcrWord]]:
        ocr_inputs.append(image.copy())
        # Verify the private window pixels were already blacked out BEFORE OCR ran!
        assert image.getpixel((450, 120)) == (0, 0, 0)
        return [words]

    snap = capture_xray_snapshot(
        raw_capture=lambda: (raw, (0, 0)),
        windows_fn=lambda: windows,
        ocr_fn=fake_ocr,
    )

    assert len(ocr_inputs) == 1
    assert snap.shielded_count == 1
    assert snap.shielded_apps == ["1password.exe"]
    assert snap.ocr_word_count == 2
    assert snap.ocr_lines == ["Shopping list"]
    # Output proof frame must NEVER expose the original red sensitive pixels or secret title
    assert snap.image.getpixel((345, 25)) != (255, 51, 51)
    assert "Secret Vault" not in snap.summary()


def test_xray_excludes_preview_rect_before_ocr_to_avoid_mirror_loop() -> None:
    from navya.xray import capture_xray_snapshot

    raw, windows, words = _synthetic_scene()
    ocr_inputs: list[Image.Image] = []

    def fake_ocr(image: Any) -> list[list[OcrWord]]:
        ocr_inputs.append(image.copy())
        return [words]

    snap = capture_xray_snapshot(
        raw_capture=lambda: (raw, (0, 0)),
        windows_fn=lambda: windows,
        ocr_fn=fake_ocr,
        exclude_rect=(30, 30, 200, 200),
    )

    assert ocr_inputs[0].getpixel((100, 100)) != (255, 255, 255)
    assert snap.shielded_count == 1


def test_render_proof_card_creates_shareable_png_without_private_pixels(tmp_path: Path) -> None:
    from navya.xray import capture_xray_snapshot, render_proof_card

    raw, windows, words = _synthetic_scene()
    snap = capture_xray_snapshot(
        raw_capture=lambda: (raw, (0, 0)),
        windows_fn=lambda: windows,
        ocr_fn=lambda _img: [words],
    )
    card = render_proof_card(snap, mode_label="Local OCR only")
    out = tmp_path / "proof.png"
    card.save(out)
    assert out.exists() and out.stat().st_size > 1_000
    assert card.width == 1280
    assert card.height > 720


def test_cli_xray_save_writes_proof_card(tmp_path: Path, monkeypatch) -> None:
    from navya import cli, xray

    raw, windows, words = _synthetic_scene()
    monkeypatch.setattr(xray, "capture_primary_screen", lambda: (raw, (0, 0)))
    monkeypatch.setattr(xray, "visible_windows", lambda: windows)
    monkeypatch.setattr(xray, "windows_ocr_words", lambda _img: [words])
    out = tmp_path / "demo-proof.png"
    result = CliRunner().invoke(cli.app, ["xray", "--save", str(out)])
    assert result.exit_code == 0, result.output
    assert out.exists()
    assert "1 private window shielded" in result.output
