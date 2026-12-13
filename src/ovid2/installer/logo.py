"""The Ovid sprout, drawn in braille cells for the terminal installer.

The geometry is read from ``resources/branding/ovid_sprout.svg`` (paths O, D,
I and stem) and rasterised in pure Python into braille cells (2 × 4 dots per
cell). Each part is its own layer so it takes its own colour. States, sizes
and motion follow the installer-theme-spec design note; key
frames are pinned by ``tests/unit/installer/test_logo_frames.py``.

This module is pure: :func:`render` returns a :class:`Frame`; only the
``python -m ovid2.installer.logo`` preview prints.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.resources import files
from itertools import pairwise
from typing import Final

from ovid2.installer import theme

__all__ = [
    "FPS",
    "MOODS",
    "SIZES",
    "Frame",
    "render",
    "render_size",
    "rows_for",
    "stroke_radius",
]

Point = tuple[float, float]
Segment = tuple[Point, ...]
Dots = set[tuple[int, int]]

FPS: Final = 8
MOODS: Final = ("idle", "asking", "working", "verifying", "success", "warning", "error")
SIZES: Final[Mapping[str, tuple[int, int]]] = {
    "L": (44, 18),
    "M": (28, 11),
    "M_header": (24, 10),
    "S": (16, 7),
    "S_sheet": (14, 6),
}
"""Size name → ``(cols, rows)``: welcome · apply column · header · question · sheet."""

_VIEW_X: Final = 0.0
_VIEW_Y: Final = 2.0
_VIEW_W: Final = 200.0
_VIEW_H: Final = 160.0
_ORBIT_PATH: Final = "M10.9 73.9 Q100 -55.3 189.1 73.9"
_V_JUNCTION: Final[Point] = (100.0, 131.8)
_STEM_FOOT: Final[Point] = (100.0, 152.0)
_I_BOTTOM: Final[Point] = (100.0, 104.2)
_I_TIP: Final[Point] = (100.0, 9.3)
_SVG_PART_ORDER: Final = ("o", "d", "i", "stem")
_PIVOTS: Final[Mapping[str, Point]] = {"o": _V_JUNCTION, "d": _V_JUNCTION, "i": _I_BOTTOM}
_COLOR_PRIORITY: Final = ("packet", "i", "o", "d", "stem", "orbit")
_SAMPLES_PER_SEGMENT: Final = 96
_WHITE: Final = "#FFFFFF"

_BREATHE_SECONDS: Final = 4.0
_BREATHE_SCALE: Final = 0.03
_ASK_PULSE_SECONDS: Final = 1.2
_WORK_LEAF_SECONDS: Final = 0.9
_WORK_ORDER: Final = (("o", "extract"), ("i", "transform"), ("d", "load"))
_ORBIT_DASH: Final = 8.0
_ORBIT_PERIOD: Final = 18.0
_ORBIT_DRIFT_PER_SECOND: Final = 15.0
_RUSTLE_DEGREES: Final = 8.0
_RUSTLE_SECONDS: Final = 1.6
_RUSTLE_SWING_SECONDS: Final = 0.8
_WARNING_PULSE_SECONDS: Final = 1.2
_SHAKE_SECONDS: Final = 0.5
_SHAKE_UNITS: Final = 6.0
_DROOP_DEGREES: Final = 20.0
_DROOP_SECONDS: Final = 0.6
_PACKET_UNITS: Final = 5.0

_BRAILLE_BASE: Final = 0x2800
_DOT_BITS: Final = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
_PATH_RE: Final = re.compile(r'<path\s+d="([^"]+)"')
_TOKEN_RE: Final = re.compile(r"[MCLQZ]|-?\d*\.?\d+")
_ARITY: Final[Mapping[str, int]] = {"L": 1, "Q": 2, "C": 3}


@dataclass(frozen=True)
class Frame:
    """One rendered frame of the sprout.

    Attributes:
        cols: Width in terminal cells.
        rows: Height in terminal cells.
        cells: ``rows`` × ``cols`` pairs of ``(character, #RRGGBB or None)``.
    """

    cols: int
    rows: int
    cells: tuple[tuple[tuple[str, str | None], ...], ...]

    def lines(self) -> list[str]:
        """The frame as uncoloured text, one full-width string per row."""
        return ["".join(char for char, _ in row) for row in self.cells]

    def plain(self) -> str:
        """The frame as uncoloured text."""
        return "\n".join(self.lines())

    def ansi(self, depth: theme.ColorDepth) -> str:
        """The frame with colour escapes for ``depth`` (plain at ``MONO``)."""
        out: list[str] = []
        for row in self.cells:
            run = ""
            run_color: str | None = None
            for char, cell_color in row:
                if cell_color != run_color and run:
                    out.append(theme.paint(run, depth, fg=run_color))
                    run = ""
                run_color = cell_color
                run += char
            out.append(theme.paint(run, depth, fg=run_color))
            out.append("\n")
        return "".join(out[:-1])


@dataclass
class _Pose:
    """What one frame draws: transforms, colours and extras."""

    colors: dict[str, str]
    scale: float = 1.0
    shift_x: float = 0.0
    rotation: dict[str, float] = field(default_factory=dict)
    packet: tuple[Point, float, str] | None = None
    orbit_offset: float | None = None


def rows_for(cols: int) -> int:
    """Rows of a sprout ``cols`` cells wide (``round(cols × 0.41)``)."""
    return max(1, round(cols * 0.41))


def stroke_radius(cols: int) -> float:
    """Stroke radius in dots for a sprout ``cols`` cells wide."""
    return max(0.55, 2.75 * (cols * 2) / 200)


def _parse_path(data: str) -> tuple[Segment, ...]:
    """Split SVG path data (absolute ``M C Q L Z``) into Bézier segments."""
    tokens = _TOKEN_RE.findall(data)
    segments: list[Segment] = []
    start: Point = (0.0, 0.0)
    here: Point = (0.0, 0.0)
    index = 0
    while index < len(tokens):
        command = tokens[index]
        index += 1
        if command == "Z":
            if here != start:
                segments.append((here, start))
            here = start
            continue
        arity = 1 if command == "M" else _ARITY[command]
        numbers = [float(value) for value in tokens[index : index + 2 * arity]]
        index += 2 * arity
        points = [(numbers[i], numbers[i + 1]) for i in range(0, len(numbers), 2)]
        if command == "M":
            start = here = points[0]
            continue
        segments.append((here, *points))
        here = points[-1]
    return tuple(segments)


def _at(segment: Segment, u: float) -> Point:
    """Point of a Bézier segment (any degree) at parameter ``u``."""
    points = list(segment)
    while len(points) > 1:
        points = [(a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u) for a, b in pairwise(points)]
    return points[0]


@lru_cache(maxsize=1)
def _geometry() -> Mapping[str, tuple[Segment, ...]]:
    """The four sprout paths of the bundled SVG, plus the orbit arc."""
    svg = files("ovid2.resources.branding").joinpath("ovid_sprout.svg").read_text("utf-8")
    paths = _PATH_RE.findall(svg)
    if len(paths) != len(_SVG_PART_ORDER):
        raise ValueError(f"ovid_sprout.svg: expected 4 paths, found {len(paths)}")
    parts = {name: _parse_path(data) for name, data in zip(_SVG_PART_ORDER, paths, strict=True)}
    parts["orbit"] = _parse_path(_ORBIT_PATH)
    return parts


def _rotate(point: Point, pivot: Point, degrees: float) -> Point:
    """Rotate about ``pivot`` with the SVG convention (positive = clockwise)."""
    angle = math.radians(degrees)
    dx, dy = point[0] - pivot[0], point[1] - pivot[1]
    return (
        pivot[0] + dx * math.cos(angle) - dy * math.sin(angle),
        pivot[1] + dx * math.sin(angle) + dy * math.cos(angle),
    )


def _wave(t: float, period: float) -> float:
    """Ease-in-out wave 0 → 1 → 0 over ``period`` seconds."""
    return 0.5 - 0.5 * math.cos(2 * math.pi * t / period)


def _pose(mood: str, t: float, motion: bool) -> _Pose:
    """Resolve a mood at time ``t`` (seconds since the state began)."""
    rest = dict(theme.LOGO_REST)
    if mood == "idle":
        return _Pose(rest, scale=1 + _BREATHE_SCALE * _wave(t, _BREATHE_SECONDS) if motion else 1)
    if mood == "asking":
        rest["i"] = theme.TOKENS["text_strong"]
        pulse = 0.8 + 0.6 * _wave(t, _ASK_PULSE_SECONDS) if motion else 1.0
        return _Pose(
            rest,
            scale=1 + _BREATHE_SCALE * _wave(t, _BREATHE_SECONDS) if motion else 1,
            packet=(_V_JUNCTION, pulse, theme.TOKENS["prompt"]),
        )
    if mood == "working":
        return _working_pose(t, motion)
    if mood == "verifying":
        return _Pose(rest, orbit_offset=t * _ORBIT_DRIFT_PER_SECOND if motion else 0.0)
    if mood == "success":
        pose = _Pose(dict(theme.LOGO_SUCCESS))
        if motion and t < _RUSTLE_SECONDS:
            swing = math.sin(2 * math.pi * t / _RUSTLE_SWING_SECONDS) * (1 - t / _RUSTLE_SECONDS)
            pose.rotation = {"o": -_RUSTLE_DEGREES * swing, "d": _RUSTLE_DEGREES * swing}
        return pose
    if mood == "warning":
        low = motion and (t % _WARNING_PULSE_SECONDS) >= _WARNING_PULSE_SECONDS / 2
        rest["stem"] = theme.TOKENS["warning_low" if low else "warning"]
        return _Pose(rest)
    if mood == "error":
        pose = _Pose(dict(theme.LOGO_ERROR))
        if motion and t < _SHAKE_SECONDS:
            side = 1 if int(t * FPS) % 2 == 0 else -1
            pose.shift_x = side * _SHAKE_UNITS * (1 - t / _SHAKE_SECONDS)
            return pose
        progress = min(1.0, (t - _SHAKE_SECONDS) / _DROOP_SECONDS) if motion else 1.0
        droop = _DROOP_DEGREES * progress * (2 - progress)
        pose.rotation = {"o": -droop, "d": droop, "i": droop / 3}
        return pose
    raise ValueError(f"unknown mood {mood!r}; expected one of {', '.join(MOODS)}")


def _working_pose(t: float, motion: bool) -> _Pose:
    """O → I → D light in turn; a white packet runs the lit leaf."""
    dim = theme.TOKENS["dim"]
    if not motion:
        colors = {part: theme.TOKENS[token] for part, token in _WORK_ORDER}
        return _Pose({**colors, "stem": dim})
    lit, token = _WORK_ORDER[int(t / _WORK_LEAF_SECONDS) % len(_WORK_ORDER)]
    colors = {"o": dim, "i": dim, "d": dim, "stem": dim, lit: theme.TOKENS[token]}
    along = (t % _WORK_LEAF_SECONDS) / _WORK_LEAF_SECONDS
    geometry = _geometry()
    if lit == "o":
        where = _at(geometry["o"][0], 1 - along)
    elif lit == "d":
        where = _at(geometry["d"][0], along)
    else:
        where = _at((_V_JUNCTION, _I_TIP), along)
    return _Pose(colors, packet=(where, 1.0, _WHITE))


def _stamp(dots: Dots, x: float, y: float, radius: float, wide: int, high: int) -> None:
    """Light every dot whose centre lies within ``radius`` of ``(x, y)``."""
    limit = radius * radius
    for j in range(max(0, math.floor(y - radius)), min(high, math.ceil(y + radius))):
        for i in range(max(0, math.floor(x - radius)), min(wide, math.ceil(x + radius))):
            if (i + 0.5 - x) ** 2 + (j + 0.5 - y) ** 2 <= limit:
                dots.add((i, j))


def _orbit_points(segment: Segment, offset: float) -> list[Point]:
    """Sample the orbit arc, keeping only the dashes (drifted by ``offset``)."""
    samples = [_at(segment, n / 400) for n in range(401)]
    kept: list[Point] = []
    travelled = 0.0
    for previous, current in pairwise(samples):
        travelled += math.dist(previous, current)
        if (travelled + offset) % _ORBIT_PERIOD < _ORBIT_DASH:
            kept.append(current)
    return kept


def _layers(pose: _Pose, cols: int, rows: int) -> dict[str, Dots]:
    """Rasterise every part of ``pose`` into its own set of lit dots."""
    wide, high = cols * 2, rows * 4
    scale_x, scale_y = wide / _VIEW_W, high / _VIEW_H
    radius = stroke_radius(cols)

    def to_dots(point: Point) -> Point:
        x = _STEM_FOOT[0] + (point[0] - _STEM_FOOT[0]) * pose.scale + pose.shift_x
        y = _STEM_FOOT[1] + (point[1] - _STEM_FOOT[1]) * pose.scale
        return (x - _VIEW_X) * scale_x, (y - _VIEW_Y) * scale_y

    def draw(name: str, points: list[Point], size: float) -> None:
        dots = layers.setdefault(name, set())
        for point in points:
            x, y = to_dots(point)
            _stamp(dots, x, y, size, wide, high)

    layers: dict[str, Dots] = {}
    geometry = _geometry()
    for name in _SVG_PART_ORDER:
        degrees = pose.rotation.get(name, 0.0)
        pivot = _PIVOTS.get(name, _V_JUNCTION)
        points = [
            _at(segment, n / _SAMPLES_PER_SEGMENT)
            for segment in geometry[name]
            for n in range(_SAMPLES_PER_SEGMENT + 1)
        ]
        if degrees:
            points = [_rotate(point, pivot, degrees) for point in points]
        draw(name, points, radius)
    if pose.orbit_offset is not None:
        orbit = _orbit_points(geometry["orbit"][0], pose.orbit_offset)
        draw("orbit", orbit, max(0.55, radius * 0.6))
    if pose.packet is not None:
        where, factor, _ = pose.packet
        draw("packet", [where], max(0.9, _PACKET_UNITS * scale_x * factor))
    return layers


def _compose(layers: Mapping[str, Dots], colors: Mapping[str, str], cols: int, rows: int) -> Frame:
    """Fold the dot layers into braille cells, one colour per cell."""
    grid: list[tuple[tuple[str, str | None], ...]] = []
    for row in range(rows):
        line: list[tuple[str, str | None]] = []
        for col in range(cols):
            bits = 0
            counts: dict[str, int] = {}
            for dy in range(4):
                for dx in range(2):
                    dot = (col * 2 + dx, row * 4 + dy)
                    for name, dots in layers.items():
                        if dot in dots:
                            bits |= _DOT_BITS[dy][dx]
                            counts[name] = counts.get(name, 0) + 1
            if not bits:
                line.append((" ", None))
                continue
            if "packet" in counts:
                owner = "packet"
            else:
                owner = max(_COLOR_PRIORITY, key=lambda name: counts.get(name, 0))
            line.append((chr(_BRAILLE_BASE + bits), colors[owner]))
        grid.append(tuple(line))
    return Frame(cols=cols, rows=rows, cells=tuple(grid))


@lru_cache(maxsize=256)
def _render_tick(mood: str, tick: int, cols: int, rows: int, motion: bool) -> Frame:
    pose = _pose(mood, tick / FPS, motion)
    colors = dict(pose.colors)
    colors["orbit"] = theme.TOKENS["orbit"]
    if pose.packet is not None:
        colors["packet"] = pose.packet[2]
    return _compose(_layers(pose, cols, rows), colors, cols, rows)


def render(
    mood: str,
    cols: int,
    rows: int | None = None,
    *,
    t: float = 0.0,
    motion: bool = True,
) -> Frame:
    """Render the sprout in a state.

    Args:
        mood: One of :data:`MOODS`.
        cols: Width in terminal cells.
        rows: Height in cells (defaults to :func:`rows_for`).
        t: Seconds since the state began; snapped to the 8 fps grid.
        motion: ``False`` gives the one still frame of the state.

    Returns:
        The frame to draw.

    Raises:
        ValueError: ``mood`` is unknown or ``cols`` is not positive.
    """
    if mood not in MOODS:
        raise ValueError(f"unknown mood {mood!r}; expected one of {', '.join(MOODS)}")
    if cols < 1:
        raise ValueError("cols must be positive")
    tick = int(t * FPS) if motion else 0
    return _render_tick(mood, tick, cols, rows_for(cols) if rows is None else rows, motion)


def render_size(mood: str, size: str, *, t: float = 0.0, motion: bool = True) -> Frame:
    """Render the sprout at a named size of :data:`SIZES`.

    Raises:
        KeyError: ``size`` is not a named size.
    """
    cols, rows = SIZES[size]
    return render(mood, cols, rows, t=t, motion=motion)


def _preview() -> None:
    """Print every state's still frame at each main size."""
    depth = theme.detect_depth()
    for size in ("L", "M", "S"):
        for mood in MOODS:
            print(f"{mood} · {size}")
            print(render_size(mood, size, motion=False).ansi(depth))
            print()


if __name__ == "__main__":
    _preview()
