"""Measure the pages of a running panel in every theme (UI rule U4).

Opens each page in a real browser, switches through the themes and reports
what makes pages look unlike each other:

- the height the title sits at, and pages without exactly one title;
- how many text sizes, button, field and badge styles are in use;
- text that is hard to read (WCAG AA: 4.5:1, or 3:1 for large text);
- labels that are cut off, and pages wider than the window.

The tool never changes anything: it only opens pages (GET). Run it against
a development panel without sign-in, or pass ``--state`` with a saved
Playwright sign-in::

    python scripts/ui/page_audit.py --base http://127.0.0.1:8112
    python scripts/ui/page_audit.py --base http://127.0.0.1:8112 \\
        --pages /pipelines,/runs --themes data-factory --details

Without ``--pages`` it follows the panel's own links and keeps one page of
each kind (one pipeline, one run, …).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext

THEMES: tuple[str, ...] = (
    "clinical",
    "data-factory",
    "dune",
    "financial",
    "lego",
    "matrix",
    "spaceship",
    "super-mario-world",
)

#: Surfaces that keep a look of their own in every theme (dark boards,
#: canvases, rendered reports). Sizes and styles are not counted in there.
SURFACES: str = ", ".join(
    (
        ".terminal-pane",
        ".atl-app",
        ".wf-canvas",
        ".rs-canvas",
        ".report-render",
        ".manual-article",
        "svg",
    )
)

#: Path words that name a page rather than an item.
_WORDS = frozenset(
    [
        "new",
        "edit",
        "builder",
        "report",
        "build",
        "files",
        "formatters",
        "mappers",
        "preview",
        "members",
        "checks",
        "udfs",
    ]
)
#: Links that are not pages of the panel.
_SKIP = re.compile(r"^/(api|static|docs|redoc|openapi|auth|logout|login|partials)\b|\.\w+$")

_MEASURE = r"""
(surfaces) => {
  const main = document.querySelector("main") || document.body;
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1 && el.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  };
  const px = (v) => Math.round(parseFloat(v) * 10) / 10;
  // Any CSS colour as [r, g, b, a].
  const cv = document.createElement("canvas");
  cv.width = cv.height = 1;
  const g = cv.getContext("2d", { willReadFrequently: true });
  const seen = new Map();
  const rgba = (c) => {
    if (seen.has(c)) return seen.get(c);
    g.clearRect(0, 0, 1, 1);
    g.fillStyle = "#000";
    g.fillStyle = c;
    g.fillRect(0, 0, 1, 1);
    const d = g.getImageData(0, 0, 1, 1).data;
    const out = [d[0], d[1], d[2], d[3] / 255];
    seen.set(c, out);
    return out;
  };
  const over = (top, bottom, k = 1) => {
    const a = top[3] * k;
    return [0, 1, 2].map((i) => top[i] * a + bottom[i] * (1 - a)).concat(1);
  };
  const lum = (c) => {
    const f = (v) => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
  };
  const ratio = (a, b) => {
    const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m);
    return (x + 0.05) / (y + 0.05);
  };
  // What is painted behind an element; null when a picture or gradient is.
  const behind = (el) => {
    const layers = [];
    for (let e = el; e; e = e.parentElement) {
      const s = getComputedStyle(e);
      const c = rgba(s.backgroundColor);
      if (s.backgroundImage !== "none" && c[3] < 1) return null;
      if (c[3] > 0) layers.push(c);
      if (c[3] === 1) break;
    }
    let out = [255, 255, 255, 1];
    for (const c of layers.reverse()) out = over(c, out);
    return out;
  };
  const fade = (el) => {
    let k = 1;
    for (let e = el; e; e = e.parentElement) k *= parseFloat(getComputedStyle(e).opacity);
    return k;
  };
  const name = (el) => {
    const part = (e) => e.tagName.toLowerCase() + (typeof e.className === "string" && e.className.trim()
      ? "." + e.className.trim().split(/\s+/).slice(0, 3).join(".") : "");
    return (el.parentElement && el.parentElement !== main ? part(el.parentElement) + " > " : "") + part(el);
  };

  const h1 = [...main.querySelectorAll("h1")].filter(visible);
  const out = {
    titles: h1.length,
    titleTop: h1.length ? Math.round(h1[0].getBoundingClientRect().top + scrollY) : null,
    sizes: {}, buttons: {}, badges: {}, fields: {}, faint: [], cut: [], unsure: 0,
    wide: Math.max(0, document.documentElement.scrollWidth - innerWidth),
  };
  const face = (s) => s.fontFamily.split(",")[0];
  const text_face = face(getComputedStyle(document.body));
  const add = (box, key, el) => { (box[key] = box[key] || { n: 0, at: name(el) }).n += 1; };

  const walker = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
  const done = new Set();
  for (let t = walker.nextNode(); t; t = walker.nextNode()) {
    const el = t.parentElement;
    const text = t.textContent.trim();
    if (!text || done.has(el) || !visible(el) || el.closest("script, style, noscript, .sr-only, option")) continue;
    done.add(el);
    const s = getComputedStyle(el);
    const own = el.closest(surfaces);
    // The code font is a size of its own, unless the theme writes everything in it.
    const code = el.closest("code, pre, kbd, .mono") || (/mono|courier/i.test(face(s)) && face(s) !== text_face);
    if (!own && !code) add(out.sizes, px(s.fontSize), el);
    if (el.closest(":disabled, [aria-disabled=true]")) continue;
    const bg = behind(el);
    if (!bg) { out.unsure += 1; continue; }
    const seenAs = over(rgba(s.color), bg, fade(el));
    const big = parseFloat(s.fontSize) >= 24 || (parseFloat(s.fontSize) >= 18.66 && parseInt(s.fontWeight, 10) >= 700);
    const r = ratio(seenAs, bg);
    if (r < (big ? 3 : 4.5) - 0.05) out.faint.push({ at: name(el), text: text.slice(0, 40), ratio: Math.round(r * 100) / 100 });
  }
  for (const el of main.querySelectorAll("*")) {
    if (el.closest(surfaces) || !el.textContent.trim() || !visible(el)) continue;
    const s = getComputedStyle(el);
    if (s.overflowX !== "hidden" && s.overflowX !== "clip") continue;
    if (s.textOverflow !== "ellipsis" && s.whiteSpace !== "nowrap") continue;
    if (el.scrollWidth > el.clientWidth + 1) out.cut.push({ at: name(el), text: el.textContent.trim().slice(0, 60) });
  }
  const style = (el, keys) => { const s = getComputedStyle(el); return keys.map((k) => s[k]).join(" | "); };
  const look = ["fontSize", "fontWeight", "textTransform", "borderRadius", "borderTopWidth", "backgroundColor", "color"];
  for (const el of main.querySelectorAll("button, a.button, summary.button, input[type=submit]")) {
    if (el.closest(surfaces) || !visible(el)) continue;
    add(out.buttons, Math.round(el.getBoundingClientRect().height) + "px | " + style(el, look), el);
  }
  for (const el of main.querySelectorAll("select, input:not([type=checkbox]):not([type=radio]):not([type=hidden]), .pg-pick")) {
    if (el.closest(surfaces) || !visible(el)) continue;
    add(out.fields, Math.round(el.getBoundingClientRect().height) + "px | " + style(el, ["fontSize"]), el);
  }
  for (const el of main.querySelectorAll(".badge")) {
    if (!el.closest(surfaces) && visible(el)) add(out.badges, style(el, look.slice(0, 5)), el);
  }
  return out;
}
"""


def shape(path: str) -> str:
    """Return the kind of page behind a path (``/pipelines/x/edit`` → ``/pipelines/*/edit``)."""
    parts = path.strip("/").split("/")
    return "/" + "/".join(p if i == 0 or p in _WORDS else "*" for i, p in enumerate(parts))


async def _links(context: BrowserContext, base: str, path: str) -> list[str]:
    """Return the panel paths a page links to."""
    page = await context.new_page()
    try:
        await page.goto(base + path, wait_until="load")
        hrefs: list[str] = await page.evaluate(
            "() => [...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))"
        )
    finally:
        await page.close()
    out = []
    for href in hrefs:
        parts = urlsplit(href)
        if not parts.netloc and parts.path.startswith("/") and not _SKIP.search(parts.path):
            out.append(parts.path)
    return out


async def crawl(browser: Browser, base: str, state: str | None) -> list[str]:
    """Return one path for every kind of page reachable from the menu."""
    context = await browser.new_context(storage_state=state)
    found: dict[str, str] = {}
    queue = ["/"]
    while queue:
        batch, queue = queue[:12], queue[12:]
        for links in await asyncio.gather(*(_links(context, base, p) for p in batch)):
            for path in links:
                if shape(path) not in found and path != "/":
                    found[shape(path)] = path
                    queue.append(path)
    await context.close()
    return sorted(found.values())


async def measure(
    browser: Browser,
    base: str,
    path: str,
    *,
    themes: list[str],
    width: int,
    state: str | None,
) -> dict[str, Any]:
    """Return ``{theme: measurements}`` of one page at one window width."""
    context = await browser.new_context(
        viewport={"width": width, "height": 900}, storage_state=state, reduced_motion="reduce"
    )
    page = await context.new_page()
    try:
        answer = await page.goto(base + path, wait_until="load")
        if answer is None or answer.status >= 400:
            return {"error": f"HTTP {answer.status if answer else '?'}"}
        await page.wait_for_timeout(700)
        out: dict[str, Any] = {}
        for theme in themes:
            await page.evaluate(
                """async (theme) => {
                  document.documentElement.setAttribute("data-theme", theme);
                  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
                  await document.fonts.ready;
                }""",
                theme,
            )
            await page.wait_for_timeout(250)
            out[theme] = await page.evaluate(_MEASURE, SURFACES)
        return out
    finally:
        await context.close()


def report(results: dict[tuple[str, int], dict[str, Any]], *, details: bool) -> None:
    """Print one line per theme and width, then the pages behind each finding."""
    by_theme: dict[tuple[int, str], list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for (path, width), themes in results.items():
        if "error" in themes:
            print(f"! {path}: {themes['error']}")
            continue
        for theme, found in themes.items():
            by_theme[(width, theme)].append((path, found))
    head = ["theme", "titles at", "sizes", "buttons", "fields", "badges"]
    head += ["faint", "cut off", "too wide"]
    print(("{:>5}  {:<18}" + "{:>10}" * 8).format("width", *head))
    for (width, theme), pages in sorted(by_theme.items()):
        tops = {f["titleTop"] for _, f in pages if f["titleTop"] is not None}
        boxes = ("sizes", "buttons", "fields", "badges")
        kinds = [len({k for _, f in pages for k in f[box]}) for box in boxes]
        row = [len(tops), *kinds, sum(len(f["faint"]) for _, f in pages)]
        row += [sum(len(f["cut"]) for _, f in pages), sum(1 for _, f in pages if f["wide"] > 1)]
        print(("{:>5}  {:<18}" + "{:>10}" * 8).format(width, theme, *row))
    odd = sorted({p for pages in by_theme.values() for p, f in pages if f["titles"] != 1})
    if odd:
        print("\nPages without exactly one title:", ", ".join(odd))
    if not details:
        return
    for (width, theme), pages in sorted(by_theme.items()):
        lines: list[str] = []
        for box in ("sizes", "buttons", "fields"):
            uses: Counter[str] = Counter()
            where: dict[str, str] = {}
            for path, found in pages:
                for key, hit in found[box].items():
                    uses[key] += hit["n"]
                    where.setdefault(key, f"{path}  {hit['at']}")
            lines += [f"  {box[:-1]} {k}  {n}x  e.g. {where[k]}" for k, n in uses.most_common()]
        for path, found in pages:
            lines += [
                f"  faint {f['ratio']}:1  {path}  {f['at']}  “{f['text']}”" for f in found["faint"]
            ]
            lines += [f"  cut off  {path}  {f['at']}  “{f['text']}”" for f in found["cut"]]
            if found["wide"] > 1:
                lines.append(f"  {found['wide']}px too wide  {path}")
        print(f"\n== {theme}, {width}px")
        print("\n".join(lines))


async def main(args: argparse.Namespace) -> int:
    """Run the audit; return the process exit code."""
    from playwright.async_api import async_playwright

    base = args.base.rstrip("/")
    themes = list(THEMES) if args.themes == "all" else args.themes.split(",")
    widths = [int(w) for w in args.widths.split(",")]
    async with async_playwright() as p:
        browser = await (p.chromium.connect(args.browser) if args.browser else p.chromium.launch())
        paths = args.pages.split(",") if args.pages else await crawl(browser, base, args.state)
        gate = asyncio.Semaphore(args.jobs)

        async def one(path: str, width: int) -> tuple[tuple[str, int], dict[str, Any]]:
            async with gate:
                found = await measure(
                    browser, base, path, themes=themes, width=width, state=args.state
                )
                return (path, width), found

        results = dict(await asyncio.gather(*(one(p_, w) for p_ in paths for w in widths)))
        await browser.close()
    print(f"{len(paths)} pages, {len(themes)} themes, widths {args.widths}\n")
    report(results, details=args.details)
    if args.json:
        data = [{"page": p_, "width": w, "themes": found} for (p_, w), found in results.items()]
        Path(args.json).write_text(json.dumps(data, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    cli.add_argument("--base", required=True, help="address of the panel")
    cli.add_argument("--pages", help="comma-separated paths (default: follow the panel's links)")
    cli.add_argument("--themes", default="all", help="comma-separated themes (default: all)")
    cli.add_argument("--widths", default="1440", help="window widths in px, e.g. 390,1440,1920")
    cli.add_argument("--details", action="store_true", help="list every finding")
    cli.add_argument("--json", help="also write the measurements to this file")
    cli.add_argument("--state", help="Playwright storage state of a signed-in session")
    cli.add_argument("--browser", help="ws:// address of a running Playwright browser server")
    cli.add_argument("--jobs", type=int, default=8, help="pages open at the same time")
    sys.exit(asyncio.run(main(cli.parse_args())))
