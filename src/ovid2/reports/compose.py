"""Compose a layout + source + report theme into a resolved render model.

The render model is plain JSON. The Studio preview (browser), the
self-contained HTML export and the PDF / DOCX / XLSX / image exporters
all consume it, so every surface shows the same thing:

- hidden sections and blocks are dropped (never exported); ``export:
  false`` blocks (e.g. working notes) are dropped in ``mode="export"``;
- per-component ``style`` colour references are resolved against the
  report theme (``style_resolved``) and layered over chart configs;
- block filters, top-N and **small-cell suppression** are applied before
  anything is charted, tabulated or aggregated;
- charts become complete, themed Vega-Lite specs (inline data);
- KPI values are computed in Python (no raw rows are embedded);
- markdown is rendered with raw HTML disabled (safe to inject).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from markdown_it import MarkdownIt

from ovid2.reports.catalogue import ReportTheme, get_chart, get_theme
from ovid2.reports.charts import build_spec
from ovid2.reports.data import (
    SUPPRESSED,
    SUPPRESSED_KEY,
    aggregate,
    apply_filters,
    apply_top_n,
    count_columns,
    derived_columns,
    suppress_small_cells,
)

__all__ = ["format_number", "markdown_html", "render_model", "resolve_color", "resolve_style"]

_MD = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": True}).enable(
    "table"
)


def markdown_html(text: str) -> str:
    """Render markdown to HTML with raw HTML disabled (XSS-safe)."""
    html: str = _MD.render(text or "")
    return html


#: Formats with a fixed number of decimals (the value is shown as it is: a
#: percentage is already in percent).
_FIXED = {"decimals_1": 1, "decimals_2": 2}


def format_number(value: Any, fmt: str = "number") -> str:
    """Format a KPI / table number consistently across every renderer."""
    if value is None:
        return "—"
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "yes" if value else "no"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isnan(v) or math.isinf(v):
        return "—"
    if fmt == "raw":
        return str(value)
    if fmt in _FIXED:
        return f"{v:,.{_FIXED[fmt]}f}"
    if fmt == "percent":
        return f"{v:.1%}" if abs(v) <= 1.0 else f"{v:.1f}%"
    if fmt == "integer":
        return f"{round(v):,}"
    if fmt == "compact":
        for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
            if abs(v) >= div:
                return f"{v / div:.1f}{suffix}"
        return f"{v:,.0f}" if v == int(v) else f"{v:,.2f}"
    if v == int(v) and abs(v) < 1e15:
        return f"{int(v):,}"
    return f"{v:,.4g}" if abs(v) < 1e-3 or abs(v) >= 1e6 else f"{v:,.2f}"


def _block_rows(
    block: Mapping[str, Any], dataset: Mapping[str, Any], threshold: int
) -> tuple[list[dict[str, Any]], int]:
    rows = apply_filters(dataset.get("rows") or [], block.get("filters"))
    columns = dataset.get("columns") or []
    rows, hits = suppress_small_cells(
        rows, count_columns(columns), threshold, derived=derived_columns(columns)
    )
    rows = apply_top_n(rows, block.get("top_n"))
    return rows, hits


def _kpi(
    params: Mapping[str, Any], rows: list[dict[str, Any]], cols: Mapping[str, Any]
) -> dict[str, Any]:
    raw = aggregate(rows, params["value"], params.get("agg", "sum"))
    fmt = params.get("format", "number")
    label = params.get("label") or str(
        (cols.get(params["value"]) or {}).get("title") or params["value"]
    )
    status = None
    threshold = params.get("threshold")
    if isinstance(threshold, (int, float)) and isinstance(raw, (int, float)):
        above = raw >= threshold
        status = (
            "good"
            if (above if params.get("good_when", "above") == "above" else not above)
            else "bad"
        )
    return {
        "value": raw,
        "display": format_number(raw, fmt) + (params.get("suffix") or ""),
        "label": label,
        "status": status,
        "threshold": threshold,
    }


def _header_groups(params: Mapping[str, Any], chosen: list[str]) -> list[dict[str, Any]] | None:
    """Return the header row above the column titles as ``{title, span}`` cells."""
    over = {
        str(name): str(group.get("title") or "")
        for group in params.get("column_groups") or []
        for name in group.get("columns") or []
    }
    if not any(name in over for name in chosen):
        return None
    cells: list[dict[str, Any]] = []
    for name in chosen:
        title = over.get(name, "")
        if title and cells and cells[-1]["title"] == title:
            cells[-1]["span"] += 1
        else:
            cells.append({"title": title, "span": 1})
    return cells


def _only_first(row: Mapping[str, Any], chosen: list[str]) -> bool:
    """Return whether the first chosen column is the only one with a value."""
    return all(row.get(c) in (None, "") for c in chosen[1:])


def _table(
    params: Mapping[str, Any],
    rows: list[dict[str, Any]],
    columns: list[Mapping[str, Any]],
    hidden: list[list[str]],
) -> dict[str, Any]:
    """Return a table as display text plus what a renderer needs to draw it.

    ``levels`` holds the indent of each row's first cell and ``flags`` the
    ``[row, column, status]`` of the cells to highlight in that status colour.
    ``hidden`` names the suppressed columns of each row.
    """
    names = [str(c["name"]) for c in columns]
    chosen = [c for c in (params.get("columns") or names) if c in names][:20]
    meta = {str(c["name"]): c for c in columns}
    options = {str(o["column"]): o for o in params.get("column_options") or []}
    without = {
        c
        for c in chosen
        if (options.get(c) or {}).get("hide_empty")
        and all(
            row.get(c) in (None, "") and c not in gone
            for row, gone in zip(rows, hidden, strict=False)
        )
    }
    chosen = [c for c in chosen if c not in without]
    max_rows = int(params.get("max_rows", 200))
    fmt = params.get("number_format", "number")
    blank = str(params.get("blank") or "")
    level_by = params.get("level_by")
    out_rows, levels, flags = [], [], []
    for index, row in enumerate(rows[:max_rows]):
        cells = []
        # A group heading names its rows and has no values of its own.
        heading = bool(level_by) and not hidden[index] and _only_first(row, chosen)
        for position, c in enumerate(chosen):
            v = row.get(c)
            option = options.get(c) or {}
            if v is None and c in hidden[index]:
                cells.append(SUPPRESSED)
            elif heading and position:
                cells.append("")
            elif v is None or v == "":
                quantitative = meta[c].get("type") == "quantitative"
                shown = option.get("blank", blank)
                cells.append(shown or (format_number(None) if quantitative else ""))
            elif meta[c].get("type") == "quantitative":
                cells.append(format_number(v, option.get("format") or fmt))
            else:
                cells.append(str(v))
            flag = row.get(str(option.get("flag"))) if option.get("flag") else None
            if flag:
                flags.append([index, position, str(flag)])
        out_rows.append(cells)
        if level_by:
            level = row.get(str(level_by))
            levels.append(int(level) if isinstance(level, (int, float)) else 0)
    return {
        "columns": [
            {
                "name": c,
                "title": str((options.get(c) or {}).get("title") or meta[c].get("title") or c),
                "align": (options.get(c) or {}).get("align"),
                "width": (options.get(c) or {}).get("width"),
            }
            for c in chosen
        ],
        "header_groups": _header_groups(params, chosen),
        "rows": out_rows,
        "levels": levels if any(levels) else [],
        "flags": flags,
        "status_column": params.get("status_column")
        if params.get("status_column") in chosen
        else None,
        "zebra": bool(params.get("zebra", True)),
        "total_rows": len(rows),
        "truncated": len(rows) > max_rows,
    }


def resolve_color(ref: Any, theme: ReportTheme) -> str | None:
    """Resolve a style colour reference to ``#rrggbb`` in ``theme``.

    A reference is a theme role (``accent``, ``text``, ``muted``,
    ``surface``, ``background``, ``border``, ``grid``), ``palette:N``,
    ``status:<name>`` or a literal ``#rrggbb``. Unknown roles give ``None``
    (theme default).
    """
    if not isinstance(ref, str) or not ref:
        return None
    if ref.startswith("#"):
        return ref.lower()
    if ref.startswith("palette:"):
        try:
            idx = int(ref.split(":", 1)[1])
        except ValueError:
            return None
        pal = list(theme.palette)
        return pal[idx % len(pal)] if pal else None
    if ref.startswith("status:"):
        return theme.status.get(ref.split(":", 1)[1])
    return theme.colors.get(ref)


def resolve_style(style: Any, theme: ReportTheme) -> dict[str, str]:
    """Return a component's style with colour references resolved.

    Only keys that are set are returned; absent keys mean "theme default"
    so every renderer falls back to the theme on its own.
    """
    if not isinstance(style, Mapping):
        return {}
    out: dict[str, str] = {}
    for key in ("accent", "background", "text_color"):
        hex_ = resolve_color(style.get(key), theme)
        if hex_:
            out[key] = hex_
    for key in ("align", "emphasis", "font_scale", "border", "padding"):
        if isinstance(style.get(key), str):
            out[key] = str(style[key])
    return out


def _chart_overrides(spec: dict[str, Any], style: Mapping[str, str]) -> None:
    """Layer a block's resolved colours over the theme's Vega-Lite config."""
    cfg = spec.get("config")
    if not isinstance(cfg, dict) or not style:
        return
    accent = style.get("accent")
    if accent:
        for mark in ("mark", "bar", "line", "point", "area", "tick"):
            if isinstance(cfg.get(mark), dict):
                cfg[mark] = {**cfg[mark], "color": accent}
    if style.get("background"):
        cfg["background"] = style["background"]
        if isinstance(cfg.get("arc"), dict):
            cfg["arc"] = {**cfg["arc"], "stroke": style["background"]}
    text = style.get("text_color")
    if text:
        cfg["title"] = {**(cfg.get("title") or {}), "color": text}
        cfg["axis"] = {**(cfg.get("axis") or {}), "titleColor": text}
        cfg["legend"] = {**(cfg.get("legend") or {}), "labelColor": text, "titleColor": text}


def _free_block(block: Mapping[str, Any], base: dict[str, Any]) -> None:
    """Fill the render fields of a note / info / checklist / divider / spacer."""
    btype = block["type"]
    if btype == "note":
        text = str(block.get("text") or "")
        base.update(
            renderer="note",
            html=markdown_html(text),
            markdown=text,
            tone=block.get("tone", "note"),
            author=block.get("author") or "",
            updated_at=block.get("updated_at") or "",
        )
    elif btype == "info":
        base.update(
            renderer="info",
            rows=[
                {"key": str(r.get("key") or ""), "value": str(r.get("value") or "")}
                for r in block.get("rows") or []
            ],
        )
    elif btype == "checklist":
        base.update(
            renderer="checklist",
            items=[
                {"text": str(i.get("text") or ""), "done": bool(i.get("done"))}
                for i in block.get("items") or []
            ],
        )
    elif btype == "divider":
        base.update(renderer="divider")
    else:
        base.update(renderer="spacer", size=block.get("size", "md"))


def _render_block(
    block: Mapping[str, Any],
    source: Mapping[str, Any],
    theme: ReportTheme,
    threshold: int,
    width: int | str,
) -> dict[str, Any]:
    style = resolve_style(block.get("style"), theme)
    base: dict[str, Any] = {
        "id": block["id"],
        "type": block["type"],
        "title": block.get("title") or "",
        "caption": block.get("caption") or "",
        "width": block.get("width", "full"),
        "style": dict(block.get("style") or {}),
        "style_resolved": style,
        "export": block.get("export", True) is not False,
        "visible": block.get("visible", True) is not False,
    }
    btype = block["type"]
    if btype in ("note", "info", "checklist", "divider", "spacer"):
        _free_block(block, base)
        return base
    if btype in ("text", "callout"):
        text = block.get("text") or (source.get("texts") or {}).get(block.get("text_ref") or "", "")
        base.update(
            renderer=btype, html=markdown_html(text), markdown=text, tone=block.get("tone", "info")
        )
        return base
    kind = get_chart(str(block.get("chart")))
    dataset = (source.get("datasets") or {}).get(str(block.get("dataset")))
    if kind is None or not isinstance(dataset, Mapping):
        base.update(
            renderer="error",
            error=f"chart {block.get('chart')!r} / dataset {block.get('dataset')!r} unavailable",
        )
        return base
    columns = list(dataset.get("columns") or [])
    rows, hits = _block_rows(block, dataset, threshold)
    hidden = [row.pop(SUPPRESSED_KEY, []) for row in rows]
    params = dict(block.get("params") or {})
    base.update(
        chart=kind.name, dataset=block.get("dataset"), suppressed_cells=hits, row_count=len(rows)
    )
    base["data"] = {"columns": [dict(c) for c in columns], "rows": rows}
    cols = {str(c["name"]): c for c in columns}
    try:
        if kind.renderer == "kpi":
            base.update(renderer="kpi", kpi=_kpi(params, rows, cols))
        elif kind.renderer == "table":
            base.update(renderer="table", table=_table(params, rows, columns, hidden))
        else:
            spec = build_spec(kind.name, params, rows, columns, theme, width=width)
            _chart_overrides(spec, style)
            base.update(renderer="vega", spec=spec)
    except (KeyError, TypeError, ValueError) as exc:
        base.update(renderer="error", error=f"could not build {kind.name}: {exc}")
    return base


def _has_rows(blocks: list[dict[str, Any]]) -> bool:
    """Return whether any chart or table of a section has something to show."""
    return any(b.get("row_count") for b in blocks)


def render_model(
    layout: Mapping[str, Any],
    source: Mapping[str, Any],
    *,
    width: int | str = "container",
    meta: Mapping[str, Any] | None = None,
    mode: str = "view",
) -> dict[str, Any]:
    """Return the resolved, theme-applied render model for ``layout``.

    Args:
        layout: A validated layout document.
        source: The report source it references.
        width: ``"container"`` (browser) or a pixel width (exporters).
        meta: Optional report metadata (``report_id``, ``version``,
            ``owner``, ``updated_at``) stamped into the provenance block.
        mode: ``view`` (the canvas: hidden items dropped, not-exported
            blocks kept and flagged), ``edit`` (the Studio: hidden items
            kept and flagged ``visible: false`` so they can be shown
            again) or ``export`` (hidden *and* ``export: false`` blocks
            dropped — what every exporter uses).
    """
    if mode not in ("view", "edit", "export"):
        raise ValueError(f"unknown render mode {mode!r}")
    theme = get_theme(layout.get("theme"))
    options = dict(layout.get("options") or {})
    threshold = int(options.get("small_cell_threshold") or 0)
    sections: list[dict[str, Any]] = []
    suppressed = 0
    for section in layout.get("sections") or []:
        sec_visible = section.get("visible", True) is not False
        if not sec_visible and mode != "edit":
            continue
        blocks: list[dict[str, Any]] = []
        for block in section.get("blocks") or []:
            visible = block.get("visible", True) is not False
            if not visible and mode != "edit":
                continue
            if mode == "export" and block.get("export", True) is False:
                continue
            rendered = _render_block(block, source, theme, threshold, width)
            if visible and sec_visible:
                suppressed += int(rendered.get("suppressed_cells") or 0)
            blocks.append(rendered)
        if section.get("hide_when_empty") and mode != "edit" and not _has_rows(blocks):
            continue
        if (
            mode == "export"
            and section.get("kind") == "notes"
            and not blocks
            and not section.get("description")
        ):
            continue
        sections.append(
            {
                "id": section["id"],
                "title": section["title"],
                "description_html": markdown_html(section.get("description") or ""),
                "description": section.get("description") or "",
                "page_break_before": bool(section.get("page_break_before")),
                "hide_when_empty": bool(section.get("hide_when_empty")),
                "repeat_title": bool(section.get("repeat_title")),
                "kind": section.get("kind", "content"),
                "visible": sec_visible,
                "style": dict(section.get("style") or {}),
                "style_resolved": resolve_style(section.get("style"), theme),
                "blocks": blocks,
            }
        )
    provenance = {
        "source_id": source.get("source_id"),
        "source_kind": source.get("kind"),
        "source_title": source.get("title"),
        "instance_id": source.get("instance_id"),
        "pipeline": source.get("pipeline"),
        "batch_id": source.get("batch_id"),
        "cdm": source.get("cdm"),
        "source_generated_at": source.get("generated_at"),
        "small_cell_threshold": threshold,
        "suppressed_cells": suppressed,
    }
    provenance.update({k: v for k, v in (meta or {}).items() if v is not None})
    return {
        "v": 1,
        "title": layout.get("title") or "Report",
        "subtitle": layout.get("subtitle") or "",
        "description_html": markdown_html(layout.get("description") or ""),
        "description": layout.get("description") or "",
        "theme": theme.as_dict(),
        "page": {"size": "letter", "orientation": "portrait", **(layout.get("page") or {})},
        "options": {"show_provenance": True, "show_toc": False, **options},
        "provenance": provenance,
        "sections": sections,
    }


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("library module")
