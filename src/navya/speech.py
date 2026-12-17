"""Spoken replies with the offline Windows voice.

The text goes to the speech process on stdin, never into its command line, so
nothing in a reply can be run as a command.
"""

from __future__ import annotations

import subprocess
from typing import Any

_SCRIPT = (
    "[Console]::InputEncoding = [Text.Encoding]::UTF8; "
    "Add-Type -AssemblyName System.Speech; "
    "$text = [Console]::In.ReadToEnd(); "
    "$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "$voice.Speak($text); $voice.Dispose()"
)
_MAX_CHARS = 600


class Speech:
    """A reply being spoken; it can be stopped when the user talks over it."""

    def __init__(self, process: Any) -> None:
        self._process = process

    @property
    def active(self) -> bool:
        return self._process.poll() is None

    def stop(self) -> None:
        if self.active:
            self._process.terminate()


def speak(text: str, popen: Any = subprocess.Popen) -> Speech | None:
    """Start speaking ``text`` in the background and return immediately."""

    words = " ".join(text.split())[:_MAX_CHARS]
    if not words:
        return None
    process = popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
        stdin=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        shell=False,
    )
    process.stdin.write(words)
    process.stdin.close()
    return Speech(process)
