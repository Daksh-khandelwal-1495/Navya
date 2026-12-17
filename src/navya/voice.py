"""Push-to-talk dictation using the offline Windows speech recogniser.

The microphone is open only during one explicit call, and the transcript is
returned as text for the user to check. It is never executed automatically.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
from collections.abc import Callable
from typing import Any

_SCRIPT = """
Add-Type -AssemblyName System.Speech
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$r.SetInputToDefaultAudioDevice()
$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$r.InitialSilenceTimeout = [TimeSpan]::FromSeconds(6)
$r.EndSilenceTimeout = [TimeSpan]::FromSeconds(1.2)
$result = $r.Recognize([TimeSpan]::FromSeconds(15))
if ($result) { $result.Text }
$r.Dispose()
"""


class VoiceError(RuntimeError):
    """Raised when nothing usable was heard."""


_whisper: Any = None


def asr_backend() -> str:
    """'whisper' (default when installed, far more accurate) or 'windows'."""

    chosen = os.environ.get("NAVYA_ASR", "").casefold()
    if chosen in {"whisper", "windows"}:
        return chosen
    return "whisper" if importlib.util.find_spec("faster_whisper") else "windows"


def _whisper_text(audio: Any) -> str:
    """Transcribe audio offline with a Whisper model (downloaded once, then cached)."""

    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel  # type: ignore[import-untyped]

        _whisper = WhisperModel(os.environ.get("NAVYA_WHISPER_MODEL", "base.en"),
                                device="cpu", compute_type="int8")
    segments, _info = _whisper.transcribe(audio, language="en", beam_size=5)
    return " ".join(segment.text for segment in segments).strip()


def listen_once(run: Callable[..., Any] | None = None) -> str:
    """Listen for a single utterance and return its transcript."""

    if run is None and asr_backend() == "whisper":
        from navya import microphone

        text = _whisper_text(microphone.record_utterance())
        if not text:
            raise VoiceError("Nothing was heard.")
        return text
    try:
        done = (run or subprocess.run)(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VoiceError("Speech recognition did not respond.") from exc
    if done.returncode != 0:
        raise VoiceError("Speech recognition failed; check that a microphone is connected.")
    text = str(done.stdout).strip()
    if not text:
        raise VoiceError("Nothing was heard.")
    return text
