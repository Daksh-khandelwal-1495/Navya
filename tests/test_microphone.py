from __future__ import annotations

import re
from pathlib import Path
from typing import Self

import numpy as np
import pytest

from navya.microphone import record_utterance
from navya.voice import VoiceError

RATE = 16_000
BLOCK = RATE // 10  # 100 ms


def tone(blocks: int, loud: bool) -> list[np.ndarray]:
    level = 0.3 if loud else 0.001
    t = np.arange(BLOCK) / RATE
    return [(level * np.sin(2 * np.pi * 220 * t)).astype("float32").reshape(-1, 1)] * blocks


class Stream:
    def __init__(self, blocks: list[np.ndarray]) -> None:
        self.blocks, self.read_count = blocks, 0

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_a) -> None:
        return None

    def read(self, frames: int):
        self.read_count += 1
        if self.blocks:
            return self.blocks.pop(0), False
        return tone(1, loud=False)[0], False


def test_records_from_speech_start_until_a_pause() -> None:
    stream = Stream(tone(3, False) + tone(10, True) + tone(15, False) + tone(10, True))
    audio = record_utterance(stream_factory=lambda **_k: stream)
    assert 1.0 <= len(audio) / RATE <= 2.8  # the second burst after the pause is not recorded


def test_silence_means_nothing_was_heard() -> None:
    with pytest.raises(VoiceError, match="Nothing"):
        record_utterance(stream_factory=lambda **_k: Stream([]), start_timeout=1.0)


def test_recording_never_exceeds_the_limit() -> None:
    stream = Stream(tone(1000, True))
    audio = record_utterance(stream_factory=lambda **_k: stream, max_seconds=2.0)
    assert len(audio) / RATE <= 2.1
    assert stream.read_count <= 21


def test_microphone_code_is_push_to_talk_only() -> None:
    source = (Path(__file__).resolve().parents[1] / "src" / "navya" / "microphone.py").read_text()
    assert "callback" not in source and "Thread" not in source and "while True" not in source
    assert re.search(r"max_seconds: float = 15", source)


def test_whisper_listening_uses_the_microphone_once(monkeypatch) -> None:
    from navya import voice

    calls: list[str] = []
    monkeypatch.setenv("NAVYA_ASR", "whisper")
    monkeypatch.setattr("navya.microphone.record_utterance",
                        lambda **_k: calls.append("rec") or np.zeros(RATE, dtype="float32"))
    monkeypatch.setattr(voice, "_whisper_text", lambda audio: "open calculator")
    assert voice.listen_once() == "open calculator"
    assert calls == ["rec"]


def test_windows_recogniser_is_still_available(monkeypatch) -> None:
    import subprocess

    from navya import voice

    monkeypatch.setenv("NAVYA_ASR", "windows")
    result = voice.listen_once(run=lambda *a, **k: subprocess.CompletedProcess(a, 0, "hello\n", ""))
    assert result == "hello"
