"""Terminal theme of the Ovid2 installer.

The single palette of ``ovid2 install``: deep-space indigo ground,
starlight-blue text and an amber ``INSTALLER`` band that no web theme uses.
The tokens, the colour-depth ladder (truecolor → 256 → 16 → mono) and the
motion switch are specified in
the installer-theme-spec design note and pinned by
``tests/unit/installer/test_theme_tokens.py`` — change the spec first.

This module is pure: it builds strings and never writes to the terminal.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from enum import Enum
from types import MappingProxyType
from typing import Final

__all__ = [
    "CREED",
    "LOGO_ERROR",
    "LOGO_REST",
    "LOGO_SUCCESS",
    "PROGRESS_SEGMENTS",
    "STATUS",
    "TOKENS",
    "ColorDepth",
    "color",
    "detect_depth",
    "hex_to_rgb",
    "motion_enabled",
    "paint",
    "progress_rule",
    "progress_states",
    "sgr",
    "status_label",
    "wordmark",
]

CREED: Final = "Fidelity over fortune."

TOKENS: Final[Mapping[str, str]] = MappingProxyType(
    {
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
)
"""Token name → ``#RRGGBB``. The table of the theme spec, verbatim."""

LOGO_REST: Final[Mapping[str, str]] = MappingProxyType(
    {"o": "#A9C2F0", "i": "#E6EEFC", "d": "#6A8FD6", "stem": "#6A8FD6"}
)
"""Idle gradient of the sprout, left → right."""

LOGO_SUCCESS: Final[Mapping[str, str]] = MappingProxyType(
    {"o": "#3CC48E", "i": "#8EE6C0", "d": "#2FA877", "stem": "#2FA877"}
)
"""Sprout colours in the ``success`` state."""

LOGO_ERROR: Final[Mapping[str, str]] = MappingProxyType(
    {"o": "#F0705F", "i": "#F7A79C", "d": "#D2453B", "stem": "#D2453B"}
)
"""Sprout colours in the ``error`` state."""

STATUS: Final[Mapping[str, tuple[str, str, str]]] = MappingProxyType(
    {
        "ok": ("✓", "ok", "ok"),
        "warning": ("!", "note", "warning"),
        "error": ("✗", "error", "error"),
        "working": ("◐", "working", "transform"),
    }
)
"""State → ``(glyph, word, token)``; glyph and word survive ``NO_COLOR``."""

PROGRESS_SEGMENTS: Final = 14
_PROGRESS_GLYPH: Final = "━"
_PROGRESS_MONO: Final[Mapping[str, str]] = {"ok": "━", "installer": "╍", "dim": "─"}
_ESC: Final = "\x1b["
_RESET: Final = "\x1b[0m"

_CUBE_LEVELS: Final = (0, 95, 135, 175, 215, 255)
_ANSI16_RGB: Final[tuple[tuple[int, int, int], ...]] = (
    (0, 0, 0),
    (205, 0, 0),
    (0, 205, 0),
    (205, 205, 0),
    (0, 0, 238),
    (205, 0, 205),
    (0, 205, 205),
    (229, 229, 229),
    (127, 127, 127),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (92, 92, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
)


class ColorDepth(Enum):
    """Colour capability of the terminal, richest first."""

    TRUECOLOR = "truecolor"
    ANSI256 = "256"
    ANSI16 = "16"
    MONO = "mono"


def detect_depth(
    env: Mapping[str, str] | None = None,
    *,
    is_tty: bool | None = None,
    no_color: bool = False,
) -> ColorDepth:
    """Pick the colour depth for this terminal.

    Args:
        env: Environment to read (defaults to ``os.environ``).
        is_tty: Whether output is a terminal (defaults to ``sys.stdout``).
        no_color: The ``--no-color`` flag.

    Returns:
        ``MONO`` under ``--no-color``, a non-empty ``NO_COLOR``, a non-TTY or
        ``TERM=dumb``; otherwise the richest depth the terminal announces.
    """
    environ = os.environ if env is None else env
    tty = sys.stdout.isatty() if is_tty is None else is_tty
    term = environ.get("TERM", "").lower()
    if no_color or environ.get("NO_COLOR") or not tty or term == "dumb":
        return ColorDepth.MONO
    if environ.get("COLORTERM", "").lower() in {"truecolor", "24bit"} or "direct" in term:
        return ColorDepth.TRUECOLOR
    if "256color" in term:
        return ColorDepth.ANSI256
    return ColorDepth.ANSI16


def motion_enabled(
    env: Mapping[str, str] | None = None,
    *,
    is_tty: bool | None = None,
    no_motion: bool = False,
) -> bool:
    """Tell whether the installer may animate.

    Args:
        env: Environment to read (defaults to ``os.environ``).
        is_tty: Whether output is a terminal (defaults to ``sys.stdout``).
        no_motion: The ``--no-motion`` flag.

    Returns:
        ``False`` under ``--no-motion``, ``OVID2_INSTALLER_NO_MOTION=1``, a
        non-TTY or ``TERM=dumb``.
    """
    environ = os.environ if env is None else env
    tty = sys.stdout.isatty() if is_tty is None else is_tty
    if no_motion or environ.get("OVID2_INSTALLER_NO_MOTION") == "1":
        return False
    return tty and environ.get("TERM", "").lower() != "dumb"


def color(token: str) -> str:
    """Resolve a token name (or pass a ``#RRGGBB`` value through).

    Raises:
        KeyError: ``token`` is neither a hex colour nor a known token.
    """
    return token if token.startswith("#") else TOKENS[token]


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    """Split ``#RRGGBB`` into its three channels."""
    digits = value.lstrip("#")
    if len(digits) != 6:
        raise ValueError(f"not a #RRGGBB colour: {value!r}")
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def _distance(left: tuple[int, int, int], right: tuple[int, int, int]) -> int:
    return sum((a - b) ** 2 for a, b in zip(left, right, strict=True))


def _nearest_level(channel: int) -> int:
    return min(range(6), key=lambda index: abs(_CUBE_LEVELS[index] - channel))


def _to_256(rgb: tuple[int, int, int]) -> int:
    """Nearest xterm-256 index (colour cube or grey ramp)."""
    steps = [_nearest_level(channel) for channel in rgb]
    cube_rgb = (_CUBE_LEVELS[steps[0]], _CUBE_LEVELS[steps[1]], _CUBE_LEVELS[steps[2]])
    cube = 16 + 36 * steps[0] + 6 * steps[1] + steps[2]
    grey_step = min(range(24), key=lambda i: abs(8 + 10 * i - sum(rgb) // 3))
    grey_level = 8 + 10 * grey_step
    if _distance(rgb, (grey_level, grey_level, grey_level)) < _distance(rgb, cube_rgb):
        return 232 + grey_step
    return cube


def _to_16(rgb: tuple[int, int, int]) -> int:
    """Nearest of the sixteen ANSI colours (index 0–15)."""
    return min(range(16), key=lambda i: _distance(rgb, _ANSI16_RGB[i]))


def sgr(token: str, depth: ColorDepth, *, background: bool = False) -> str:
    """SGR parameters that select a colour at the given depth.

    Args:
        token: Token name or ``#RRGGBB``.
        depth: Terminal colour depth.
        background: Select the background instead of the foreground.

    Returns:
        The parameter string (e.g. ``38;2;250;178;131``), empty for ``MONO``.
    """
    if depth is ColorDepth.MONO:
        return ""
    rgb = hex_to_rgb(color(token))
    lead = 48 if background else 38
    if depth is ColorDepth.TRUECOLOR:
        return f"{lead};2;{rgb[0]};{rgb[1]};{rgb[2]}"
    if depth is ColorDepth.ANSI256:
        return f"{lead};5;{_to_256(rgb)}"
    index = _to_16(rgb)
    base = (40 if background else 30) if index < 8 else (100 if background else 90)
    return str(base + index % 8)


def paint(
    text: str,
    depth: ColorDepth,
    *,
    fg: str | None = None,
    bg: str | None = None,
    bold: bool = False,
) -> str:
    """Wrap ``text`` in colour escapes; unchanged at ``MONO`` depth.

    Args:
        text: Text to colour.
        depth: Terminal colour depth.
        fg: Foreground token or hex.
        bg: Background token or hex.
        bold: Also set bold.
    """
    if depth is ColorDepth.MONO or not text:
        return text
    params = ["1"] if bold else []
    if fg is not None:
        params.append(sgr(fg, depth))
    if bg is not None:
        params.append(sgr(bg, depth, background=True))
    if not params:
        return text
    return f"{_ESC}{';'.join(params)}m{text}{_RESET}"


def status_label(state: str, depth: ColorDepth) -> str:
    """Glyph and word of a state (``✓ ok``), coloured when the depth allows.

    Raises:
        KeyError: ``state`` is not one of :data:`STATUS`.
    """
    glyph, word, token = STATUS[state]
    return paint(f"{glyph} {word}", depth, fg=token)


def wordmark(depth: ColorDepth, *, fg: str = "installer") -> str:
    """The letter-spaced wordmark ``O V I D 2``, the ``2`` in prompt green."""
    return paint("O V I D ", depth, fg=fg, bold=True) + paint("2", depth, fg="prompt", bold=True)


def progress_states(step: int, total: int) -> tuple[str, ...]:
    """Token of each of the 14 progress segments at ``step`` of ``total``.

    Finished steps are ``ok``, the current step ``installer`` (at least one
    segment), the rest ``dim``.

    Raises:
        ValueError: ``step`` is outside ``1..total``.
    """
    if total < 1 or not 1 <= step <= total:
        raise ValueError(f"step {step} of {total} is out of range")
    done = (step - 1) * PROGRESS_SEGMENTS // total
    current_end = max(done + 1, step * PROGRESS_SEGMENTS // total)
    return tuple(
        "ok" if index < done else "installer" if index < current_end else "dim"
        for index in range(PROGRESS_SEGMENTS)
    )


def progress_rule(step: int, total: int, depth: ColorDepth) -> str:
    """The 14-segment progress rule of the top band.

    Without colour the segments still read: heavy for finished, half-heavy
    for the current step, light for the rest.
    """
    states = progress_states(step, total)
    if depth is ColorDepth.MONO:
        return "".join(_PROGRESS_MONO[token] for token in states)
    return "".join(paint(_PROGRESS_GLYPH, depth, fg=token) for token in states)
