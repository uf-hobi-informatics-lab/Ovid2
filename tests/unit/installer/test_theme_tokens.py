"""Pins the installer palette to ``installer-theme-spec.md``."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ovid2.installer import theme
from ovid2.installer.theme import ColorDepth

SPEC = Path(__file__).resolve().parents[3] / ".opencode/knowledge/delta/installer-theme-spec.md"

APPROVED = {
    "ground": "#0A0D1C",
    "panel": "#141A33",
    "panel_alt": "#0D1124",
    "border": "#263056",
    "text": "#DFE6FB",
    "text_strong": "#FFFFFF",
    "text_soft": "#C9D3F0",
    "muted": "#8E9AC0",
    "dim": "#34406E",
    "star": "#2B3560",
    "installer": "#FAB283",
    "prompt": "#3FAE5A",
    "link": "#A9C2F0",
    "extract": "#5B93EE",
    "transform": "#A583EE",
    "load": "#3CC48E",
    "ok": "#3CC48E",
    "warning": "#E0A83A",
    "warning_low": "#7A5C1E",
    "warning_text": "#E9D8AE",
    "warning_ground": "#17150F",
    "error": "#F0705F",
    "error_light": "#F7A79C",
    "error_deep": "#D2453B",
    "orbit": "#9DB0D3",
}


@pytest.mark.unit
def test_tokens_are_the_approved_palette() -> None:
    """Every token has exactly its approved hex value — no more, no fewer."""
    assert dict(theme.TOKENS) == APPROVED


@pytest.mark.unit
def test_logo_palettes_are_the_approved_ones() -> None:
    """Rest, success and error sprout colours match the spec."""
    assert dict(theme.LOGO_REST) == {
        "o": "#A9C2F0",
        "i": "#E6EEFC",
        "d": "#6A8FD6",
        "stem": "#6A8FD6",
    }
    assert dict(theme.LOGO_SUCCESS) == {
        "o": "#3CC48E",
        "i": "#8EE6C0",
        "d": "#2FA877",
        "stem": "#2FA877",
    }
    assert dict(theme.LOGO_ERROR) == {
        "o": "#F0705F",
        "i": "#F7A79C",
        "d": "#D2453B",
        "stem": "#D2453B",
    }


@pytest.mark.unit
def test_every_colour_in_code_is_written_in_the_spec() -> None:
    """A colour cannot be added in code without first being in the spec."""
    if not SPEC.is_file():
        pytest.skip("theme spec not shipped with this checkout")
    in_spec = {value.upper() for value in re.findall(r"#[0-9A-Fa-f]{6}", SPEC.read_text("utf-8"))}
    in_code = {
        *theme.TOKENS.values(),
        *theme.LOGO_REST.values(),
        *theme.LOGO_SUCCESS.values(),
        *theme.LOGO_ERROR.values(),
    }
    assert in_code <= in_spec


@pytest.mark.unit
def test_installer_accent_is_not_a_web_theme_colour() -> None:
    """The amber band is the brand timer orange, the prompt the matrix green."""
    assert theme.TOKENS["installer"] == "#FAB283"
    assert theme.TOKENS["prompt"] == "#3FAE5A"
    assert theme.CREED == "Fidelity over fortune."


@pytest.mark.unit
@pytest.mark.parametrize(
    ("env", "is_tty", "expected"),
    [
        ({"TERM": "xterm-256color", "COLORTERM": "truecolor"}, True, ColorDepth.TRUECOLOR),
        ({"TERM": "xterm-256color", "COLORTERM": "24bit"}, True, ColorDepth.TRUECOLOR),
        ({"TERM": "xterm-direct"}, True, ColorDepth.TRUECOLOR),
        ({"TERM": "xterm-256color"}, True, ColorDepth.ANSI256),
        ({"TERM": "xterm"}, True, ColorDepth.ANSI16),
        ({"TERM": "xterm-256color", "NO_COLOR": "1"}, True, ColorDepth.MONO),
        ({"TERM": "dumb", "COLORTERM": "truecolor"}, True, ColorDepth.MONO),
        ({"TERM": "xterm-256color", "COLORTERM": "truecolor"}, False, ColorDepth.MONO),
    ],
)
def test_depth_ladder(env: dict[str, str], is_tty: bool, expected: ColorDepth) -> None:
    """truecolor → 256 → 16 → mono, with NO_COLOR, dumb and non-TTY at mono."""
    assert theme.detect_depth(env, is_tty=is_tty) is expected


@pytest.mark.unit
def test_no_color_flag_and_empty_no_color() -> None:
    """``--no-color`` forces mono; an empty ``NO_COLOR`` does not."""
    env = {"TERM": "xterm-256color", "NO_COLOR": ""}
    assert theme.detect_depth(env, is_tty=True) is ColorDepth.ANSI256
    assert theme.detect_depth(env, is_tty=True, no_color=True) is ColorDepth.MONO


@pytest.mark.unit
def test_sgr_at_each_depth() -> None:
    """One token resolves to the right escape parameters at every depth."""
    assert theme.sgr("installer", ColorDepth.TRUECOLOR) == "38;2;250;178;131"
    assert theme.sgr("installer", ColorDepth.TRUECOLOR, background=True) == "48;2;250;178;131"
    assert theme.sgr("installer", ColorDepth.ANSI256) == "38;5;216"
    assert theme.sgr("text_strong", ColorDepth.ANSI16) == "97"
    assert theme.sgr("ground", ColorDepth.ANSI16, background=True) == "40"
    assert theme.sgr("installer", ColorDepth.MONO) == ""
    assert theme.sgr("#FFFFFF", ColorDepth.ANSI256) == "38;5;231"


@pytest.mark.unit
def test_paint_is_plain_text_without_colour() -> None:
    """Mono output carries no escape sequence at all."""
    assert theme.paint("hello", ColorDepth.MONO, fg="ok", bg="panel", bold=True) == "hello"
    painted = theme.paint("hello", ColorDepth.TRUECOLOR, fg="ok")
    assert painted == "\x1b[38;2;60;196;142mhello\x1b[0m"


@pytest.mark.unit
def test_every_state_keeps_a_glyph_and_a_word_under_no_color() -> None:
    """``✓ ok · ! note · ✗ error · ◐ working`` survive without colour."""
    labels = [theme.status_label(state, ColorDepth.MONO) for state in theme.STATUS]
    assert labels == ["✓ ok", "! note", "✗ error", "◐ working"]
    assert "\x1b[" in theme.status_label("ok", ColorDepth.ANSI16)


@pytest.mark.unit
def test_wordmark_is_letter_spaced_with_a_green_two() -> None:
    """``O V I D 2``; the ``2`` takes the prompt green."""
    assert theme.wordmark(ColorDepth.MONO) == "O V I D 2"
    coloured = theme.wordmark(ColorDepth.TRUECOLOR)
    assert coloured.endswith("\x1b[1;38;2;63;174;90m2\x1b[0m")


@pytest.mark.unit
def test_progress_rule_has_fourteen_segments() -> None:
    """Finished steps are ok, the current one installer, the rest dim."""
    assert theme.PROGRESS_SEGMENTS == 14
    first = theme.progress_states(1, 7)
    assert first == ("installer", "installer") + ("dim",) * 12
    middle = theme.progress_states(4, 7)
    assert middle == ("ok",) * 6 + ("installer",) * 2 + ("dim",) * 6
    last = theme.progress_states(20, 20)
    assert last == ("ok",) * 13 + ("installer",)
    assert "installer" in theme.progress_states(1, 40)
    assert theme.progress_rule(4, 7, ColorDepth.MONO) == "━━━━━━╍╍──────"
    with pytest.raises(ValueError, match="out of range"):
        theme.progress_states(8, 7)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("env", "is_tty", "flag", "expected"),
    [
        ({"TERM": "xterm"}, True, False, True),
        ({"TERM": "xterm"}, True, True, False),
        ({"TERM": "xterm", "OVID2_INSTALLER_NO_MOTION": "1"}, True, False, False),
        ({"TERM": "xterm"}, False, False, False),
        ({"TERM": "dumb"}, True, False, False),
    ],
)
def test_motion_switch(env: dict[str, str], is_tty: bool, flag: bool, expected: bool) -> None:
    """Motion is off under the flag, the env var, a non-TTY and TERM=dumb."""
    assert theme.motion_enabled(env, is_tty=is_tty, no_motion=flag) is expected
