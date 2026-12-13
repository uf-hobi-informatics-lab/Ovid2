"""Pins the key frames of the braille sprout and the starfield rules."""

from __future__ import annotations

import pytest

from ovid2.installer import logo, starfield, theme
from ovid2.installer.theme import ColorDepth

IDLE_M = [
    "            ⢀⡴⢦⡀            ",
    "           ⣴⠋  ⠙⣦           ",
    "          ⣼⠁    ⠈⣧          ",
    "         ⢠⡇      ⢸⡄         ",
    " ⣀⣤⠤⠤⣤⣄⡀ ⠈⣇      ⣸⠁ ⢀⣠⣤⠤⠤⣤⣀ ",
    " ⢿     ⠙⠳⣄⡘⣆    ⣰⢃⣠⠞⠋     ⡿ ",
    " ⠘⣧      ⠈⠻⣌⠳⣄⣠⠞⣡⠟⠁      ⣼⠃ ",
    "  ⠈⠳⣄      ⠈⢧⡈⢁⡼⠁      ⣠⠞⠁  ",
    "    ⠈⠙⠲⠤⣤⣤⣤⡄ ⢳⡞ ⢠⣤⣤⣤⠤⠖⠋⠁    ",
    "             ⢸⡇             ",
    "             ⠘⠃             ",
]

IDLE_S = [
    "      ⢀⡔⢢⡀      ",
    "     ⢀⠏  ⠹⡀     ",
    " ⢀⣀  ⢸    ⡇  ⣀⡀ ",
    "⠸⡉ ⠉⠓⢌⢧  ⡼⡡⠚⠉ ⢉⠇",
    " ⠳⡀   ⠱⡑⢊⠎   ⢀⠞ ",
    "  ⠈⠓⠦⠤⠄⢹⡏⠠⠤⠴⠚⠁  ",
    "       ⠘⠃       ",
]


def _colors(frame: logo.Frame) -> set[str]:
    return {color for row in frame.cells for _, color in row if color is not None}


@pytest.mark.unit
def test_sizes_follow_the_row_rule() -> None:
    """Rows are ``round(cols × 0.41)`` at every size of the spec."""
    assert dict(logo.SIZES) == {
        "L": (44, 18),
        "M": (28, 11),
        "M_header": (24, 10),
        "S": (16, 7),
        "S_sheet": (14, 6),
    }
    for cols, rows in logo.SIZES.values():
        assert logo.rows_for(cols) == rows
    assert logo.stroke_radius(44) == pytest.approx(1.21)
    assert logo.stroke_radius(14) == 0.55
    assert logo.FPS == 8


@pytest.mark.unit
@pytest.mark.parametrize(("size", "golden"), [("M", IDLE_M), ("S", IDLE_S)])
def test_idle_still_frame_is_pinned(size: str, golden: list[str]) -> None:
    """The resting sprout draws exactly the approved cells."""
    assert logo.render_size("idle", size, motion=False).lines() == golden


@pytest.mark.unit
@pytest.mark.parametrize("size", list(logo.SIZES))
def test_sprout_is_mirror_symmetric_and_fills_its_box(size: str) -> None:
    """Left and right halves light the same cells; no row or column overflow."""
    frame = logo.render_size("idle", size, motion=False)
    cols, rows = logo.SIZES[size]
    lines = frame.lines()
    assert len(lines) == rows
    assert all(len(line) == cols for line in lines)
    for line in lines:
        lit = [char != " " for char in line]
        assert lit == lit[::-1]


@pytest.mark.unit
def test_each_part_takes_its_own_colour_at_rest() -> None:
    """Idle uses the rest gradient, left → right: O, I, D."""
    frame = logo.render_size("idle", "L", motion=False)
    assert _colors(frame) == set(theme.LOGO_REST.values())
    tip_row = frame.cells[8]
    assert tip_row[2][1] == theme.LOGO_REST["o"]
    assert tip_row[-3][1] == theme.LOGO_REST["d"]
    assert frame.cells[0][21][1] == theme.LOGO_REST["i"]
    assert frame.cells[-2][21][1] == theme.LOGO_REST["stem"]


@pytest.mark.unit
def test_asking_whitens_the_i_leaf_and_pulses_a_green_packet() -> None:
    """Installer-only state: white I, prompt-green packet at the V."""
    frame = logo.render_size("asking", "L", motion=False)
    colors = _colors(frame)
    assert theme.TOKENS["text_strong"] in colors
    assert theme.TOKENS["prompt"] in colors
    assert theme.LOGO_REST["i"] not in colors


@pytest.mark.unit
@pytest.mark.parametrize(
    ("seconds", "lit"), [(0.0, "extract"), (0.9, "transform"), (1.8, "load"), (2.7, "extract")]
)
def test_working_lights_o_i_d_in_turn(seconds: float, lit: str) -> None:
    """One leaf is lit per 0.9 s, the others dim, with a white packet."""
    frame = logo.render_size("working", "L", t=seconds + 0.3)
    stage_colors = {theme.TOKENS[name] for name in ("extract", "transform", "load")}
    assert _colors(frame) & stage_colors == {theme.TOKENS[lit]}
    assert theme.TOKENS["dim"] in _colors(frame)
    assert "#FFFFFF" in _colors(frame)


@pytest.mark.unit
def test_verifying_draws_a_drifting_dashed_orbit() -> None:
    """The orbit arc appears over the tips and moves between frames."""
    first = logo.render_size("verifying", "L", t=0.0)
    later = logo.render_size("verifying", "L", t=0.5)
    assert theme.TOKENS["orbit"] in _colors(first)
    assert first.lines() != later.lines()
    assert first.lines()[10:] == logo.render_size("idle", "L", motion=False).lines()[10:]


@pytest.mark.unit
def test_success_is_green_and_rustles_once() -> None:
    """All green; the leaves move for 1.6 s and then rest."""
    rest = logo.render_size("success", "L", t=2.0)
    assert _colors(rest) == set(theme.LOGO_SUCCESS.values())
    assert logo.render_size("success", "L", t=0.25).lines() != rest.lines()
    assert rest.lines() == logo.render_size("idle", "L", motion=False).lines()


@pytest.mark.unit
def test_warning_pulses_only_the_stem() -> None:
    """Leaves keep the rest gradient; the stem alternates amber high / low."""
    high = logo.render_size("warning", "L", t=0.0)
    low = logo.render_size("warning", "L", t=0.75)
    assert theme.TOKENS["warning"] in _colors(high)
    assert theme.TOKENS["warning_low"] in _colors(low)
    assert high.lines() == low.lines()
    assert theme.LOGO_REST["o"] in _colors(high)


@pytest.mark.unit
def test_error_shakes_then_droops_and_stays() -> None:
    """Red; a 0.5 s shake, then a droop that is held."""
    idle = logo.render_size("idle", "L", motion=False).lines()
    drooped = logo.render_size("error", "L", t=3.0)
    assert _colors(drooped) == set(theme.LOGO_ERROR.values())
    assert drooped.lines() != idle
    assert drooped.lines() == logo.render_size("error", "L", t=30.0).lines()
    left = logo.render_size("error", "L", t=0.0).lines()
    right = logo.render_size("error", "L", t=0.125).lines()
    assert left != right


@pytest.mark.unit
@pytest.mark.parametrize("mood", logo.MOODS)
def test_motion_off_gives_one_still_frame_per_state(mood: str) -> None:
    """With motion off the frame does not depend on time."""
    still = logo.render_size(mood, "M", t=0.0, motion=False)
    assert still == logo.render_size(mood, "M", t=7.3, motion=False)
    assert still.ansi(ColorDepth.MONO) == still.plain()
    assert "\x1b[38;2;" in still.ansi(ColorDepth.TRUECOLOR)


@pytest.mark.unit
def test_unknown_mood_is_refused() -> None:
    """Only the seven moods of the spec exist."""
    assert logo.MOODS == (
        "idle",
        "asking",
        "working",
        "verifying",
        "success",
        "warning",
        "error",
    )
    with pytest.raises(ValueError, match="unknown mood"):
        logo.render("sync", 16)


@pytest.mark.unit
def test_starfield_is_seeded_and_sparse() -> None:
    """Same seed, same sky; about 0.8 % dots and 0.15 % bright stars."""
    field = starfield.Starfield(400, 250, motion=False)
    stars = field.stars()
    assert stars == starfield.Starfield(400, 250, motion=False).stars()
    assert stars != starfield.Starfield(400, 250, seed=7, motion=False).stars()
    cells = 400 * 250
    dots = sum(1 for glyph in stars.values() if glyph == starfield.DOT)
    bright = sum(1 for glyph in stars.values() if glyph == starfield.BRIGHT)
    assert dots / cells == pytest.approx(0.008, rel=0.15)
    assert bright / cells == pytest.approx(0.0015, rel=0.3)
    assert starfield.STAR_COLOR == "star"


@pytest.mark.unit
def test_starfield_is_off_on_small_terminals() -> None:
    """Below 100 × 30 there is no field at all."""
    assert not starfield.Starfield(99, 40).visible
    assert not starfield.Starfield(120, 29).visible
    assert starfield.Starfield(99, 40).stars() == {}
    assert starfield.Starfield(100, 30).visible
    assert starfield.Starfield(100, 30).stars()


@pytest.mark.unit
def test_starfield_twinkles_slowly_and_only_with_motion() -> None:
    """A few stars change every half second; none do with motion off."""
    moving = starfield.Starfield(100, 30)
    assert moving.stars(0) == moving.stars(3)
    changed = [cell for cell, glyph in moving.stars(0).items() if moving.stars(4)[cell] != glyph]
    assert 0 < len(changed) <= len(moving.stars(0)) // 2
    assert set(moving.stars(0)) == set(moving.stars(4))
    still = starfield.Starfield(100, 30, motion=False)
    assert still.stars(0) == still.stars(4) == still.stars(400)
    assert set(still.stars()) == set(moving.stars())


@pytest.mark.unit
def test_starfield_stays_behind_content() -> None:
    """Stars show only in blank cells; content is never overwritten."""
    field = starfield.Starfield(100, 30, motion=False)
    (row, col), glyph = next(iter(field.stars().items()))
    content = [""] * 30
    assert field.behind(content)[row][col] == glyph
    content[row] = "x" * 100
    covered = field.behind(content)
    assert covered[row] == "x" * 100
    assert all(len(line) == 100 for line in covered)
    assert field.lines() == field.behind([])
