"""``ovid2.voice.tts.split_sentences`` — speak long answers one sentence at a time."""

from __future__ import annotations

import pytest

from ovid2.voice.tts import split_sentences


def test_splits_at_sentence_punctuation() -> None:
    text = "The run finished. Two checks failed! Want me to open the fix?"
    assert split_sentences(text) == [
        "The run finished.",
        "Two checks failed!",
        "Want me to open the fix?",
    ]


def test_keeps_abbreviations_and_decimals() -> None:
    text = "Use a fixer, e.g. future date to null. The rate is 3.5 percent today."
    assert split_sentences(text) == [
        "Use a fixer, e.g. future date to null.",
        "The rate is 3.5 percent today.",
    ]


def test_breaks_at_lines_and_drops_bullet_markers() -> None:
    text = "Failed checks:\n- future date on ENCOUNTER\n2) missing DX_TYPE on DIAGNOSIS\n\n"
    assert split_sentences(text) == [
        "Failed checks:",
        "future date on ENCOUNTER",
        "missing DX_TYPE on DIAGNOSIS",
    ]


def test_folds_short_fragments() -> None:
    assert split_sentences("Yes. The workflow ran in twelve seconds.") == [
        "Yes. The workflow ran in twelve seconds."
    ]


def test_wraps_long_sentences_at_commas_then_spaces() -> None:
    text = ", ".join(f"clause number {i} of a very long answer" for i in range(20)) + "."
    pieces = split_sentences(text, max_chars=80)
    assert all(len(p) <= 80 for p in pieces)
    assert " ".join(pieces).replace(" ,", ",") == text


def test_quotes_after_the_stop_stay_with_the_sentence() -> None:
    assert split_sentences('He said "stop." Then it ran.') == ['He said "stop."', "Then it ran."]


@pytest.mark.parametrize("text", ["", "   ", "\n\n"])
def test_empty_text_gives_no_sentences(text: str) -> None:
    assert split_sentences(text) == []
