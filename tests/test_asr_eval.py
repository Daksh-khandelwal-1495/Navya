from __future__ import annotations

import pytest

from navya.evals.asr import COMMANDS, normalise, word_error_rate


@pytest.mark.parametrize(
    "reference, heard, wer",
    [
        ("open calculator", "open calculator", 0.0),
        ("open calculator", "open the calculator", 0.5),
        ("send hi to myself", "send high to myself", 0.25),
        ("what time is it", "", 1.0),
    ],
)
def test_word_error_rate(reference: str, heard: str, wer: float) -> None:
    assert word_error_rate(reference, heard) == pytest.approx(wer)


def test_normalise_ignores_case_punctuation_and_number_words() -> None:
    assert normalise("Multiply 12 by 3, please!") == normalise("multiply twelve by three please")


def test_command_set_covers_the_skills() -> None:
    text = " ".join(COMMANDS).lower()
    for word in ("calculator", "whatsapp", "note", "stopwatch", "files", "window"):
        assert word in text
