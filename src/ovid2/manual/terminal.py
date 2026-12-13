"""The Ovid2 Manual for a terminal: text rendering, search and navigation.

The third surface of the manual, after the web panel and the static site. It
reads the same pages (:func:`ovid2.manual.loader.load_manual`) and the same
search index (:func:`ovid2.manual.search.build_search_index`), so nothing is
written twice.

Pure: every function returns data or text. The interactive loop that prints
and prompts lives in :mod:`ovid2.cli.manual`.

- :func:`to_terminal_markdown` rewrites a page for a terminal — links become
  numbered references, callouts and card grids become plain Markdown.
- :func:`render_page` turns that into wrapped, optionally coloured text.
- :func:`search` scores sections exactly like ``static/manual.js`` does.
- :func:`resolve_topic` maps what a person typed (a page, a title, any words)
  to the best page and section.
- :class:`Reader` is the navigation state machine: follow a link by number,
  search, contents, next / previous, back.
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ovid2.manual.loader import Manual, Page
from ovid2.manual.search import build_search_index

__all__ = [
    "Hit",
    "Link",
    "Reader",
    "View",
    "breadcrumbs",
    "render_page",
    "resolve_topic",
    "score_doc",
    "search",
    "to_terminal_markdown",
    "tokenize",
]

_TOKEN_SPLIT = re.compile(r"[^\w]+", re.UNICODE)
_LINK = re.compile(r"(!?)\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_CALLOUT = re.compile(r"^(\s*>\s*)\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", re.IGNORECASE)
_CARD = re.compile(
    r'<a class="card" href="([^"]+)">\s*<strong>(.*?)</strong>\s*(?:<span>(.*?)</span>)?\s*</a>',
    re.DOTALL,
)
_TAG = re.compile(r"</?[a-zA-Z][^>]*>")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SEP = " \u203a "
_CODE = re.compile(r"`[^`]*`")


@dataclass(frozen=True)
class Link:
    """One numbered reference of a rendered page.

    Attributes:
        number: The number shown as ``[n]``.
        label: The link text.
        key: Target manual page (``"<chapter>/<page>"``), or ``""`` for an
            external address.
        anchor: Target section within the page.
        url: External address (empty for a manual page).
    """

    number: int
    label: str
    key: str = ""
    anchor: str = ""
    url: str = ""


@dataclass(frozen=True)
class Hit:
    """One search result.

    Attributes:
        key: Page the section belongs to.
        anchor: Section anchor (empty = the page's opening).
        title: Page title.
        heading: Section heading (empty for the opening).
        chapter: Chapter title.
        score: Relevance; higher is better.
        snippet: Text around the first match.
    """

    key: str
    anchor: str
    title: str
    heading: str
    chapter: str
    score: float
    snippet: str


class _TerminalResolver:
    """Link resolver whose "URLs" are ``<page key>#<anchor>``."""

    def page_url(self, key: str, anchor: str = "") -> str:
        return f"{key}#{anchor}"

    def asset_url(self, relpath: str) -> str:
        return relpath


# ---------------------------------------------------------------------------
# Search (a port of ``scoreDoc`` in ``web/static/manual.js``)
# ---------------------------------------------------------------------------


def tokenize(query: str) -> list[str]:
    """Split a query into lower-case terms of two characters or more."""
    return [term for term in _TOKEN_SPLIT.split(query.lower()) if len(term) > 1]


def score_doc(doc: dict[str, str], terms: list[str]) -> float:
    """Score one index record against the query terms.

    Every term must appear somewhere (title 12, heading 8, body 2 plus 0.4 per
    occurrence up to five); a page's opening section gets a 1.5 bonus.
    """
    title, heading, text = doc["t"].lower(), doc["h"].lower(), doc["x"].lower()
    score = 0.0
    for term in terms:
        part = 0.0
        if term in title:
            part += 12
        if term in heading:
            part += 8
        position = text.find(term)
        if position != -1:
            part += 2
            hits = 0
            while position != -1 and hits < 5:
                hits += 1
                position = text.find(term, position + len(term))
            part += hits * 0.4
        if not part:
            return 0.0
        score += part
    if not doc["h"]:
        score += 1.5
    return score


def _snippet(text: str, terms: list[str]) -> str:
    lower = text.lower()
    at = next((lower.find(term) for term in terms if term in lower), -1)
    start = max(0, at - 50)
    cut = text[start : start + 160].strip()
    return ("… " if start else "") + cut + (" …" if len(text) > start + 160 else "")


def _index(manual: Manual) -> list[dict[str, str]]:
    built: dict[str, Any] = manual.cached(
        "terminal-search", lambda: build_search_index(manual, _TerminalResolver())
    )
    docs: list[dict[str, str]] = built["docs"]
    return docs


def search(manual: Manual, query: str, *, limit: int = 10) -> list[Hit]:
    """Return the best-matching sections for ``query``, best first."""
    terms = tokenize(query)
    if not terms:
        return []
    scored = [(score_doc(doc, terms), doc) for doc in _index(manual)]
    hits = []
    for score, doc in sorted((s for s in scored if s[0] > 0), key=lambda s: -s[0])[:limit]:
        key, _, anchor = doc["u"].partition("#")
        hits.append(
            Hit(key, anchor, doc["t"], doc["h"], doc["c"], score, _snippet(doc["x"], terms))
        )
    return hits


# ---------------------------------------------------------------------------
# Topics and breadcrumbs
# ---------------------------------------------------------------------------


def breadcrumbs(manual: Manual, page: Page) -> str:
    """Return ``Manual › Chapter › Page`` for ``page``."""
    chapter = manual.chapter(page.chapter_slug)
    parts = [manual.title, chapter.title if chapter else page.chapter_slug]
    if page.slug != "index":
        parts.append(page.title)
    return _SEP.join(parts)


def resolve_topic(manual: Manual, topic: str) -> tuple[Page | None, str, list[Hit]]:
    """Map what a person typed to a page and section.

    Tried in order: an exact page key (``08-operations/profiles``), a chapter
    slug, a page slug or title, then the best search hit.

    Returns:
        ``(page, anchor, hits)`` — ``hits`` holds the other search results
        when the match came from a search; ``page`` is ``None`` when nothing
        matched.
    """
    wanted = topic.strip().strip("/")
    if not wanted:
        return manual.page("00-welcome/index") or manual.ordered_pages()[0], "", []
    key, _, anchor = wanted.partition("#")
    key = key.removesuffix(".md")
    direct = manual.page(key)
    if direct is not None:
        return direct, anchor, []
    chapter = manual.chapter(key)
    if chapter is not None:
        return chapter.landing, "", []
    lowered = key.lower()
    for page in manual.ordered_pages():
        names = {page.slug.lower(), page.slug.lower().replace("-", " "), page.title.lower()}
        if lowered in names and page.slug != "index":
            return page, anchor, []
    hits = search(manual, wanted)
    if not hits:
        return None, "", []
    best = hits[0]
    # Words that are all in the page's title mean the page, not one section.
    in_title = all(term in best.title.lower() for term in tokenize(wanted))
    return manual.page(best.key), "" if in_title else best.anchor, hits


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _target(page: Page, href: str) -> tuple[str, str, str]:
    """Split a link target into ``(page key, anchor, external url)``."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", href):
        return "", "", href
    path, _, anchor = href.partition("#")
    if not path:
        return page.key, anchor, ""
    if not path.endswith(".md"):
        return "", "", href
    parts = [page.chapter_slug]
    for piece in path.removesuffix(".md").split("/"):
        if piece == "..":
            if parts:
                parts.pop()
        elif piece not in {"", "."}:
            parts.append(piece)
    return "/".join(parts), anchor, ""


def _strip_tags(text: str) -> str:
    return _TAG.sub("", text)


def _outside_code(line: str, change: Callable[[str], str], *, links: bool = False) -> str:
    """Apply ``change`` to the parts of ``line`` outside inline code.

    With ``links`` a code span that is a link's label (``[`cmd`](page.md)``)
    counts as outside, so the link is still found.
    """
    spans = [
        match.span()
        for match in _CODE.finditer(line)
        if not (links and line[: match.start()].endswith("[") and line[match.end() :][:2] == "](")
    ]
    out, at = [], 0
    for start, end in spans:
        out += [change(line[at:start]), line[start:end]]
        at = end
    return "".join([*out, change(line[at:])])


def to_terminal_markdown(page: Page) -> tuple[str, list[Link]]:
    """Rewrite a page's Markdown for a terminal.

    Links become ``text [n]`` with the targets returned as :class:`Link`
    records; callouts become bold labels; card grids become lists; other
    HTML is dropped. Code blocks and inline code are left untouched.

    Returns:
        ``(markdown, links)``.
    """
    links: list[Link] = []

    def number(label: str, href: str) -> int:
        key, anchor, url = _target(page, href)
        for known in links:
            if (known.key, known.anchor, known.url) == (key, anchor, url):
                return known.number
        links.append(Link(len(links) + 1, label, key, anchor, url))
        return len(links)

    def replace(match: re.Match[str]) -> str:
        image, label, href = match.groups()
        if image:
            return f"[image: {label}]"
        return f"{label} [{number(label, href)}]"

    body = _CARD.sub(
        lambda m: (
            f"\n- [{_TAG.sub('', m.group(2))}]({m.group(1)})"
            + (f" — {_TAG.sub('', m.group(3))}" if m.group(3) else "")
        ),
        page.body,
    )
    out: list[str] = []
    fenced = False
    for line in body.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            out.append(line)
            continue
        if fenced:
            out.append(line)
            continue
        callout = _CALLOUT.match(line)
        if callout:
            out.append(f"{callout.group(1)}**{callout.group(2).capitalize()}**")
            continue
        out.append(
            _outside_code(
                _outside_code(line, lambda t: _LINK.sub(replace, t), links=True), _strip_tags
            )
        )
    return "\n".join(out).strip() + "\n", links


def render_page(
    page: Page, manual: Manual, *, width: int = 88, color: bool = False
) -> tuple[list[str], list[Link]]:
    """Render a page as wrapped terminal lines.

    Args:
        page: The page.
        manual: The manual it belongs to (for the breadcrumb).
        width: Line width in cells.
        color: Emit colour escapes (off for pipes and ``NO_COLOR``).

    Returns:
        ``(lines, links)`` — the breadcrumb, the title, the body, then the
        numbered link list.
    """
    from rich.console import Console
    from rich.markdown import Markdown
    from rich.theme import Theme

    from ovid2.installer import theme as palette

    text, links = to_terminal_markdown(page)
    styles = Theme(
        {
            "markdown.h1": f"bold {palette.color('installer')}",
            "markdown.h2": f"bold {palette.color('installer')}",
            "markdown.h3": f"bold {palette.color('text_strong')}",
            "markdown.code": palette.color("prompt"),
            "markdown.block_quote": palette.color("muted"),
            "markdown.item.bullet": palette.color("installer"),
        }
    )
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        width=max(40, width),
        force_terminal=color,
        no_color=not color,
        color_system="truecolor" if color else None,
        theme=styles,
        highlight=False,
        soft_wrap=False,
    )
    console.print(breadcrumbs(manual, page), style=palette.color("muted") if color else None)
    console.print()
    console.print(Markdown(f"# {page.title}\n\n{text}", code_theme="ansi_dark", hyperlinks=False))
    if links:
        console.print()
        console.print("Links", style=f"bold {palette.color('installer')}" if color else None)
        for link in links:
            where = link.url or (link.key + (f"#{link.anchor}" if link.anchor else ""))
            console.print(
                f"  [{link.number}] {link.label} — {where}", markup=False, highlight=False
            )
    return [line.rstrip() for line in buffer.getvalue().rstrip("\n").split("\n")], links


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------


@dataclass
class View:
    """What the reader shows after a command.

    Attributes:
        lines: Text to print.
        message: A one-line notice (empty = none).
        done: The reader was asked to quit.
    """

    lines: list[str] = field(default_factory=list)
    message: str = ""
    done: bool = False


class Reader:
    """Navigate the manual: one command in, one view out.

    Commands: a number follows that link (or opens that search result /
    contents entry), ``/words`` searches, ``t`` lists the chapters, ``a`` the
    reading paths by audience, ``n`` / ``p`` the next / previous page, ``b``
    goes back, ``h`` lists the commands, ``q`` quits. Anything else is
    treated as a topic.

    Args:
        manual: The loaded manual.
        width: Line width.
        color: Emit colour escapes.
    """

    HELP = (
        "number  follow a link / open a result      /words  search",
        "t       contents          a  reading paths  n / p   next / previous page",
        "b       back              h  this list      q       quit",
    )

    def __init__(self, manual: Manual, *, width: int = 88, color: bool = False) -> None:
        self.manual = manual
        self.width = width
        self.color = color
        self.page: Page | None = None
        self._history: list[str] = []
        self._targets: dict[int, tuple[str, str]] = {}
        self._external: dict[int, str] = {}

    def _show(self, page: Page, anchor: str = "", *, remember: bool = True) -> View:
        if remember and self.page is not None and self.page.key != page.key:
            self._history.append(self.page.key)
        self.page = page
        lines, links = render_page(page, self.manual, width=self.width, color=self.color)
        self._targets = {link.number: (link.key, link.anchor) for link in links if link.key}
        self._external = {link.number: link.url for link in links if link.url}
        message = ""
        if anchor:
            heading = next(
                (entry.text for entry in self._toc(page) if entry.anchor == anchor),
                "",
            )
            start = next((i for i, line in enumerate(lines) if heading and heading in line), 0)
            if start:
                lines = [*lines[:2], f"… (section: {heading})", *lines[start:]]
                message = f"Opened at “{heading}”."
        return View(lines, message)

    def _toc(self, page: Page) -> list[Any]:
        from ovid2.manual.render import render_page as render_html

        return list(render_html(page, self.manual, _TerminalResolver()).toc)

    def open(self, topic: str) -> View:
        """Open the page that best matches ``topic``."""
        page, anchor, hits = resolve_topic(self.manual, topic)
        if page is None:
            return View(message=f"Nothing in the manual matches “{topic}”. Try /words or t.")
        view = self._show(page, anchor)
        if len(hits) > 1:
            view.message = (
                view.message + " " if view.message else ""
            ) + f"{len(hits) - 1} more match(es): /{topic}"
        return view

    def _listing(self, title: str, rows: list[tuple[str, str, str, str]]) -> View:
        """Show numbered rows of ``(label, detail, key, anchor)``."""
        self._targets = {n: (key, anchor) for n, (_l, _d, key, anchor) in enumerate(rows, 1)}
        self._external = {}
        lines = [title, ""]
        for number, (label, detail, _key, _anchor) in enumerate(rows, 1):
            lines.append(f"  [{number}] {label}")
            if detail:
                lines.append(f"       {detail}")
        return View(lines)

    def contents(self) -> View:
        """List every chapter and page."""
        rows = []
        for chapter in self.manual.chapters:
            for page in chapter.pages:
                indent = "" if page.slug == "index" else "   "
                label = f"{chapter.number}. {chapter.title}" if page.slug == "index" else page.title
                rows.append((indent + label, "", page.key, ""))
        return self._listing("Contents", rows)

    def audiences(self) -> View:
        """List the reading paths by audience."""
        rows = []
        for audience in self.manual.audiences.values():
            for key in audience.start:
                page = self.manual.page(key)
                if page is not None:
                    rows.append((f"{audience.label}: {page.title}", page.summary, key, ""))
        return self._listing("Where to start", rows)

    def find(self, query: str) -> View:
        """Search and list the results."""
        hits = search(self.manual, query)
        if not hits:
            return View(message=f"No match for “{query}”.")
        rows = [
            (
                f"{hit.title}" + (_SEP + hit.heading if hit.heading else ""),
                hit.snippet,
                hit.key,
                hit.anchor,
            )
            for hit in hits
        ]
        return self._listing(f"Search: {query}", rows)

    def command(self, raw: str) -> View:
        """Carry out one command and return what to show."""
        text = raw.strip()
        lowered = text.lower()
        if lowered in {"q", "quit", "exit"}:
            return View(done=True)
        if lowered in {"h", "?", "help"}:
            return View(list(self.HELP))
        if lowered == "t":
            return self.contents()
        if lowered == "a":
            return self.audiences()
        if text.startswith("/"):
            return self.find(text[1:]) if text[1:].strip() else View(message="Type words after /.")
        if lowered in {"n", "p"}:
            key = None
            if self.page is not None:
                key = self.page.next_key if lowered == "n" else self.page.prev_key
            page = self.manual.page(key) if key else None
            if page is None:
                return View(
                    message="This is the last page."
                    if lowered == "n"
                    else "This is the first page."
                )
            return self._show(page)
        if lowered == "b":
            if not self._history:
                return View(message="Nothing to go back to.")
            previous = self.manual.page(self._history.pop())
            return self._show(previous, remember=False) if previous else View()
        if text.isdigit():
            number = int(text)
            if number in self._targets:
                key, anchor = self._targets[number]
                page = self.manual.page(key)
                if page is not None:
                    return self._show(page, anchor)
            if number in self._external:
                return View(message=f"External address: {self._external[number]}")
            return View(message=f"There is no [{number}] here.")
        if not text:
            return View()
        return self.open(text)
