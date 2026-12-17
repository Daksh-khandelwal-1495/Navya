"""The only place Navya records the microphone: one push-to-talk utterance at a time.

``record_utterance`` opens the microphone, waits for speech, stops after a short
pause or a hard time limit, closes the microphone and returns the audio. There is
no background recording and nothing is saved.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from navya.voice import VoiceError

_RATE = 16_000


def _open_stream(**options: Any) -> Any:
    import sounddevice  # type: ignore[import-untyped]

    return sounddevice.InputStream(**options)


def record_utterance(
    max_seconds: float = 15.0,
    start_timeout: float = 6.0,
    silence_seconds: float = 1.2,
    stream_factory: Callable[..., Any] = _open_stream,
) -> Any:
    """Record one spoken request; raises VoiceError if nothing is said."""

    import numpy as np

    block = _RATE // 10  # 100 ms per read
    chunks: list[Any] = []
    noise = 0.003  # a quiet room; adapted only from quiet blocks, so talking early still counts
    speaking, quiet = False, 0
    with stream_factory(samplerate=_RATE, channels=1, dtype="float32", blocksize=block) as stream:
        for index in range(int(max_seconds * 10)):
            data, _overflowed = stream.read(block)
            level = float(np.sqrt(np.mean(np.square(data))))
            threshold = max(0.015, noise * 3)
            if not speaking:
                if level > threshold:
                    speaking = True
                    chunks.append(data)
                elif index + 1 >= start_timeout * 10:
                    raise VoiceError("Nothing was heard.")
                else:
                    noise = 0.9 * noise + 0.1 * level
                continue
            chunks.append(data)
            quiet = quiet + 1 if level <= threshold else 0
            if quiet >= silence_seconds * 10:
                break
    if not chunks:
        raise VoiceError("Nothing was heard.")
    return np.concatenate(chunks).reshape(-1)
