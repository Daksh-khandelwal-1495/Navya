"""Voice conversation: listen, act, speak, listen again; talking over Navya interrupts it.

Also spoken approvals. Anything unclear counts as "no", and sending something
outside the computer needs the exact words "send it".
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, Protocol

from navya.approvals import ApprovalRequest
from navya.voice import VoiceError

_STOP = re.compile(r"\b(stop listening|goodbye|bye navya|that's all|thats all)\b", re.IGNORECASE)
_YES = re.compile(r"^\s*(yes|yeah|yep|yup|sure|okay|ok|go ahead|do it|approve|approved)\b",
                  re.IGNORECASE)
_NO = re.compile(r"\b(no|nope|don't|dont|do not|cancel|stop|wait)\b", re.IGNORECASE)


class Speaking(Protocol):
    @property
    def active(self) -> bool: ...
    def stop(self) -> None: ...


Listen = Callable[[], str]
Speak = Callable[[str], Any]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.casefold())


def is_echo(heard: str, said: str) -> bool:
    """Whether what the microphone heard is mostly Navya's own reply."""

    heard_words = _words(heard)
    if not heard_words:
        return True
    said_words = set(_words(said))
    return sum(word in said_words for word in heard_words) / len(heard_words) >= 0.6


class Conversation:
    """A spoken back-and-forth until the user says "stop listening" or goes quiet."""

    def __init__(
        self,
        listen: Listen,
        speak: Speak,
        respond: Callable[[str], str],
        max_turns: int = 50,
        max_silences: int = 2,
        notify: Callable[[str], None] = lambda _m: None,
    ) -> None:
        self.listen, self.speak, self.respond = listen, speak, respond
        self.max_turns, self.max_silences, self.notify = max_turns, max_silences, notify

    def _next(self, speaker: Speaking | None, said: str) -> str:
        for _ in range(4):
            heard = self.listen()
            if speaker is not None and speaker.active:
                if is_echo(heard, said):
                    continue  # the microphone picked up Navya's own voice
                speaker.stop()
                self.notify("Interrupted.")
            return heard
        raise VoiceError("Only Navya's own voice was heard.")

    def run(self) -> list[tuple[str, str]]:
        transcript: list[tuple[str, str]] = []
        silences, speaker, said = 0, None, ""
        for _ in range(self.max_turns):
            try:
                heard = self._next(speaker, said)
            except VoiceError:
                silences += 1
                if silences >= self.max_silences:
                    break
                continue
            silences = 0
            self.notify(f"You: {heard}")
            if _STOP.search(heard):
                self.speak("Okay, I'll stop listening.")
                break
            reply = self.respond(heard)
            transcript.append((heard, reply))
            self.notify(f"Navya: {reply}")
            said, speaker = reply, self.speak(reply)
        return transcript


def describe_step(tool: str, arguments: dict[str, Any]) -> str:
    """One action in plain words, e.g. "press keys Ctrl+A then Delete in Untitled - Writer"."""

    def say(value: Any) -> str:
        if isinstance(value, list):
            return " then ".join(str(v)[:60] for v in value[:10])
        return str(value)[:60]

    verb = tool.split(".")[-1].replace("_", " ")
    values = [say(v) for k, v in arguments.items() if k != "window_title"]
    where = str(arguments.get("window_title") or "")[:60]
    return " ".join([verb, *values, *(["in", where] if where else [])]).strip()


def spoken_summary(request: ApprovalRequest) -> str:
    """A short sentence describing what needs approval, without JSON."""

    step = describe_step

    try:
        target = json.loads(request.target)
    except ValueError:
        target = {}
    if isinstance(target, list):
        parts = [step(s["tool"], s.get("arguments", {})) for s in target]
        return f"Navya wants to run {len(parts)} steps: " + ", ".join(parts) + "."
    return f"Navya wants to {step(request.tool_name, dict(target))}."


# A reply that is ONLY a command may repeat words from the prompt (e.g. "send it").
# Anything longer must pass the echo check, so Navya's own prompt heard through the
# speakers ("say send it to confirm") can never approve a send.
_COMMAND = re.compile(
    r"^\s*(yes|yeah|yep|yup|sure|okay|ok|go ahead|do it|approve|approved|no|nope|"
    r"(yes\s+)?send it)\s*[.!]?\s*$",
    re.IGNORECASE,
)


def voice_approval_verdict(
    request: ApprovalRequest,
    listen: Listen,
    speak: Speak,
    stop_when: Callable[[], bool] = lambda: False,
) -> bool | None:
    """Ask out loud and return True/False, or None if cancelled or nothing was heard."""

    external = "external_side_effect" in request.consequence
    prompt = spoken_summary(request) + (
        " This sends something outside your computer. Say send it to confirm, or no."
        if external else " Say yes to approve, or no."
    )
    speaker = speak(prompt)
    try:
        heard = ""
        for _ in range(3):
            if stop_when():
                return None
            heard = listen()
            if stop_when():
                return None
            if _COMMAND.search(heard) or not is_echo(heard, prompt):
                break
    except VoiceError:
        return None
    finally:
        if stop_when() and speaker is not None and getattr(speaker, "active", False):
            speaker.stop()
    if _NO.search(heard):
        return False
    if external:
        return re.search(r"\bsend it\b", heard, re.IGNORECASE) is not None
    return _YES.search(heard) is not None


def voice_approver(listen: Listen, speak: Speak) -> Callable[[ApprovalRequest], bool]:
    """Ask out loud; "yes" approves, "send it" is required for anything sent outside."""

    def approve(request: ApprovalRequest) -> bool:
        verdict = voice_approval_verdict(request, listen, speak)
        return bool(verdict)

    return approve
