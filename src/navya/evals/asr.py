"""Compare speech recognisers on synthesised spoken commands (no microphone used)."""

from __future__ import annotations

import re
import subprocess
import time
import wave
from pathlib import Path
from typing import Any

COMMANDS = [
    "Open calculator and multiply twelve by three",
    "Send hi how are you to myself on WhatsApp",
    "What files are in my workspace",
    "Take a quick note call the bank at four",
    "Start the stopwatch",
    "What is in the window in front",
    "Read notes dot md and tell me who owns the slides",
    "Click preview in the writer window",
    "Create a folder called reports",
    "Stop listening",
]
_NUMBERS = {str(n): w for n, w in enumerate(
    ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"])}


def normalise(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9']+", text.casefold())
    return [_NUMBERS.get(w, w) for w in words]


def word_error_rate(reference: str, heard: str) -> float:
    """Word-level edit distance divided by the reference length."""

    ref, hyp = normalise(reference), normalise(heard)
    previous = list(range(len(hyp) + 1))
    for i, word in enumerate(ref, start=1):
        current = [i] + [0] * len(hyp)
        for j, other in enumerate(hyp, start=1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1,
                             previous[j - 1] + (word != other))
        previous = current
    return previous[-1] / max(len(ref), 1)


_SAY = """
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice('{voice}'); $s.Rate = {rate}
$s.SetOutputToWaveFile('{path}'); $s.Speak('{text}'); $s.Dispose()
"""
_HEAR = """
Add-Type -AssemblyName System.Speech
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$r.SetInputToWaveFile('{path}')
$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$x = $r.Recognize(); if ($x) {{ $x.Text }}; $r.Dispose()
"""


def _ps(script: str) -> str:
    done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    return done.stdout.strip()


def voices() -> list[str]:
    out = _ps("Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis."
              "SpeechSynthesizer).GetInstalledVoices() | % { $_.VoiceInfo.Name }")
    return [v for v in out.splitlines() if v.strip()]


def synthesise(folder: Path) -> list[tuple[str, Path]]:
    """Each command in each installed voice, clean and with background noise."""

    import array
    import random

    folder.mkdir(parents=True, exist_ok=True)
    clips: list[tuple[str, Path]] = []
    for v, voice in enumerate(voices()[:2]):
        for n, command in enumerate(COMMANDS):
            clean = folder / f"v{v}-{n}.wav"
            _ps(_SAY.format(voice=voice, rate=0, path=clean, text=command.replace("'", "")))
            clips.append((command, clean))
            noisy = folder / f"v{v}-{n}-noisy.wav"
            with wave.open(str(clean)) as src:
                params, frames = src.getparams(), src.readframes(src.getnframes())
            samples = array.array("h", frames)
            rng = random.Random(n)
            peak = max((abs(s) for s in samples), default=1)
            for i in range(len(samples)):
                samples[i] = max(-32768, min(32767, samples[i] + int(rng.gauss(0, peak * 0.08))))
            with wave.open(str(noisy), "wb") as dst:
                dst.setparams(params)
                dst.writeframes(samples.tobytes())
            clips.append((command, noisy))
    return clips


def windows_transcribe(path: Path) -> str:
    return _ps(_HEAR.format(path=path))


def whisper_transcriber(size: str = "base.en") -> Any:
    from faster_whisper import WhisperModel  # type: ignore[import-untyped]

    model = WhisperModel(size, device="cpu", compute_type="int8")

    def transcribe(path: Path) -> str:
        segments, _info = model.transcribe(str(path), language="en", beam_size=5)
        return " ".join(s.text for s in segments).strip()

    return transcribe


def compare(clips: list[tuple[str, Path]], engines: dict[str, Any]) -> dict[str, dict[str, float]]:
    results: dict[str, dict[str, float]] = {}
    for name, transcribe in engines.items():
        errors: dict[str, list[float]] = {"clean": [], "noisy": []}
        started = time.monotonic()
        for reference, path in clips:
            kind = "noisy" if path.stem.endswith("noisy") else "clean"
            errors[kind].append(word_error_rate(reference, transcribe(path)))
        results[name] = {
            "wer_clean": round(sum(errors["clean"]) / len(errors["clean"]), 3),
            "wer_noisy": round(sum(errors["noisy"]) / len(errors["noisy"]), 3),
            "seconds_per_clip": round((time.monotonic() - started) / len(clips), 2),
        }
    return results
