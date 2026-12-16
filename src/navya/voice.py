"""Push-to-talk dictation using the offline Windows speech recogniser.

The microphone is open only during one explicit call, and the transcript is
returned as text for the user to check. It is never executed automatically.
"""

from __future__ import annotations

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


def listen_once(run: Callable[..., Any] = subprocess.run) -> str:
    """Listen for a single utterance and return its transcript."""

    try:
        done = run(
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
