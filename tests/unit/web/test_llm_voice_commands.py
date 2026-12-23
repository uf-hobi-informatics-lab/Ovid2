"""Spoken commands in voice mode (``static/llm_voice.js``).

"End the conversation" turns voice mode off and "stop" / "wait" said over
Ovid cuts his answer short; neither reaches the model. Both match the
*whole* utterance after filler words are dropped, so a question that only
mentions the words still goes to Ovid. The regexes are read from the
script itself and run with Python's ``re`` (they use only syntax both
engines share); ``command_of`` mirrors the script's ``commandWords`` /
``commandOf``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_JS = (
    Path(__file__).resolve().parents[3] / "src" / "ovid2" / "web" / "static" / "llm_voice.js"
).read_text(encoding="utf-8")


def _js_regex(name: str) -> re.Pattern[str]:
    m = re.search(rf"var {name} = /(.+)/;\n", _JS)
    assert m, f"{name} not found in llm_voice.js"
    return re.compile(m.group(1))


def _end_words() -> re.Pattern[str]:
    m = re.search(r'var END_WORDS = new RegExp\("\^\(\?:" \+ \[(.*?)\]\.join', _JS, re.S)
    assert m, "END_WORDS not found in llm_voice.js"
    alts = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))
    assert alts
    return re.compile("^(?:" + "|".join(alts) + ")$")


CMD_LEAD = _js_regex("CMD_LEAD")
CMD_TAIL = _js_regex("CMD_TAIL")
STOP_WORDS = _js_regex("STOP_WORDS")
END_WEAK = _js_regex("END_WEAK")
END_WORDS = _end_words()


def command_words(text: str) -> str:
    """Python mirror of ``commandWords`` in llm_voice.js."""
    t = text.lower().replace("\u2018", "'").replace("\u2019", "'")
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    while True:
        prev = t
        t = CMD_TAIL.sub("", CMD_LEAD.sub("", t)).strip()
        if t == prev:
            return t


def command_of(text: str) -> str:
    """Python mirror of ``commandOf`` in llm_voice.js."""
    w = command_words(text)
    if not w:
        return ""
    if END_WORDS.match(w):
        return "end"
    if STOP_WORDS.match(w):
        return "stop"
    return ""


def test_mirror_matches_the_script() -> None:
    """The normaliser mirrored here is the one in the script."""
    assert '.replace(/[^a-z0-9\' ]+/g, " ")' in _JS
    assert 't = t.replace(CMD_LEAD, "").replace(CMD_TAIL, "").trim();' in _JS
    assert 'if (END_WORDS.test(w)) return "end";' in _JS
    assert 'if (STOP_WORDS.test(w)) return "stop";' in _JS


@pytest.mark.parametrize(
    "said",
    [
        "End the conversation.",
        "Okay, end the conversation please.",
        "Ovid, end our conversation now.",
        "Let's end this chat.",
        "End voice mode.",
        "Turn off voice.",
        "Stop listening.",
        "Ovid stop listening.",
        "Stop talking to me.",
        "That's all.",
        "Thank you, that's all for today.",
        "That will be all.",
        "We're done.",
        "I'm done here.",
        "Goodbye.",
        "Goodbye, Ovid!",
        "Bye bye.",
        "Okay, talk to you later.",
        "OK thanks, see you later.",
    ],
)
def test_end_phrases(said: str) -> None:
    assert command_of(said) == "end", command_words(said)


@pytest.mark.parametrize(
    "said",
    [
        "Stop.",
        "Stop!",
        "Wait.",
        "Wait, wait.",
        "Hold on.",
        "Hang on a",  # cut off mid-word: still not "end"
        "Ovid, stop.",
        "Okay stop.",
        "No, stop.",
        "One second.",
        "Just a moment.",
        "Never mind.",
        "Stop talking.",
        "Pause.",
    ],
)
def test_stop_words(said: str) -> None:
    if said == "Hang on a":
        assert command_of(said) == ""
        return
    assert command_of(said) == "stop", command_words(said)


@pytest.mark.parametrize(
    "said",
    [
        "How do I end a conversation in the chat?",
        "Stop the run.",
        "Stop the job that is running.",
        "Wait for the job to finish.",
        "Can you stop listening to the queue?",
        "That's it.",  # often an answer ("yes, that's the one"), never the end
        "Is that all the tables?",
        "Show me the goodbye page.",
        "End date is wrong in the encounter table.",
        "Run the demo workflow.",
        "",
        "...",
    ],
)
def test_questions_are_not_commands(said: str) -> None:
    assert command_of(said) == "", command_words(said)


def test_goodbyes_are_weak() -> None:
    """Whisper invents goodbyes on noise: they need real speech measured."""
    for said in ("Bye.", "Goodbye.", "See you later."):
        assert END_WEAK.match(command_words(said)), said
    for said in ("End the conversation.", "Stop listening.", "That's all."):
        assert not END_WEAK.match(command_words(said)), said
