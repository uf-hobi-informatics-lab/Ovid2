"""Seeded starfield behind the terminal installer's screens.

Sparse and quiet: ``·`` on about 0.8 % of cells and ``✦`` on about 0.15 %, in
the ``star`` colour, drawn behind content only, with a slow twinkle on a few
stars. The field is off on terminals smaller than 100 × 30; with motion off
the static field stays and only the twinkle stops. Specified in
the installer-theme-spec design note.

A cell's star depends only on ``(seed, row, col)``, so the field does not
move when the terminal is resized. This module is pure.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

__all__ = [
    "BRIGHT",
    "BRIGHT_DENSITY",
    "DEFAULT_SEED",
    "DOT",
    "DOT_DENSITY",
    "MIN_COLS",
    "MIN_ROWS",
    "STAR_COLOR",
    "Starfield",
]

DOT: Final = "·"
BRIGHT: Final = "✦"
DOT_DENSITY: Final = 0.008
BRIGHT_DENSITY: Final = 0.0015
MIN_COLS: Final = 100
MIN_ROWS: Final = 30
DEFAULT_SEED: Final = 2
STAR_COLOR: Final = "star"

_TWINKLE_TICKS: Final = 4
_TWINKLE_SHARE: Final = 0.1
_MASK: Final = (1 << 64) - 1


def _mix(value: int) -> int:
    """One splitmix64 step — a stable hash, the same on every platform."""
    value = (value + 0x9E3779B97F4A7C15) & _MASK
    value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
    value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & _MASK
    return value ^ (value >> 31)


def _unit(seed: int, row: int, col: int, salt: int = 0) -> float:
    """A reproducible number in ``[0, 1)`` for one cell."""
    return _mix(_mix(_mix((seed ^ (salt << 32)) & _MASK) + row) + col) / (_MASK + 1)


@dataclass(frozen=True)
class Starfield:
    """The stars of one screen.

    Attributes:
        cols: Screen width in cells.
        rows: Screen height in cells.
        seed: Field seed; the same seed always gives the same sky.
        motion: Whether the stars may twinkle.
    """

    cols: int
    rows: int
    seed: int = DEFAULT_SEED
    motion: bool = True

    @property
    def visible(self) -> bool:
        """Whether the screen is large enough to carry the field."""
        return self.cols >= MIN_COLS and self.rows >= MIN_ROWS

    def _base(self, row: int, col: int) -> str | None:
        value = _unit(self.seed, row, col)
        if value < BRIGHT_DENSITY:
            return BRIGHT
        if value < BRIGHT_DENSITY + DOT_DENSITY:
            return DOT
        return None

    def glyph_at(self, row: int, col: int, tick: int = 0) -> str | None:
        """The star of one cell at an 8 fps ``tick``, or ``None``.

        A twinkling star swaps its glyph (``·`` ↔ ``✦``) for half a second.
        """
        if not self.visible or not (0 <= row < self.rows and 0 <= col < self.cols):
            return None
        glyph = self._base(row, col)
        if glyph is None or not self.motion:
            return glyph
        epoch = tick // _TWINKLE_TICKS + 1
        if _unit(self.seed, row, col, salt=epoch) < _TWINKLE_SHARE:
            return DOT if glyph == BRIGHT else BRIGHT
        return glyph

    def stars(self, tick: int = 0) -> dict[tuple[int, int], str]:
        """Every star as ``(row, col) → glyph``; empty when not visible."""
        if not self.visible:
            return {}
        found: dict[tuple[int, int], str] = {}
        for row in range(self.rows):
            for col in range(self.cols):
                glyph = self.glyph_at(row, col, tick)
                if glyph is not None:
                    found[(row, col)] = glyph
        return found

    def lines(self, tick: int = 0) -> list[str]:
        """The field alone, one full-width string per row."""
        return self.behind([""] * self.rows, tick)

    def behind(self, content: Sequence[str], tick: int = 0) -> list[str]:
        """Put the stars behind plain-text ``content``.

        A star shows only where the content has a space (or ends); content
        is never overwritten. Rows are padded to the screen width.
        """
        out: list[str] = []
        for row in range(self.rows):
            text = content[row] if row < len(content) else ""
            cells = list(text.ljust(self.cols))
            for col in range(self.cols):
                if cells[col] == " ":
                    cells[col] = self.glyph_at(row, col, tick) or " "
            out.append("".join(cells))
        return out
