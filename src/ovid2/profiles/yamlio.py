"""Read and write profile YAML text."""

from __future__ import annotations

from typing import Any

import yaml

from ovid2.profiles.model import Issue

_HEADER = (
    "# Ovid2 settings profile — one document for the whole installation.\n"
    "# Secrets are never stored here: resources name a secrets file (secret_ref).\n"
    "# Check it:  ovid2 profile validate <name>     Apply it:  ovid2 profile apply <name>\n"
)

#: Key order of a dumped profile (unknown keys follow, alphabetically).
_ORDER = (
    "ovid2_profile",
    "name",
    "description",
    "install",
    "runtime",
    "settings",
    "packs",
    "workspaces",
)


def parse(text: str) -> tuple[dict[str, Any] | None, list[Issue]]:
    """Parse YAML text into a profile mapping.

    Returns:
        ``(doc, issues)``; ``doc`` is ``None`` when the text is not a mapping.
    """
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"line {mark.line + 1}" if mark is not None else "<root>"
        return None, [Issue(where, f"Not valid YAML: {getattr(exc, 'problem', None) or exc}")]
    if loaded is None:
        return None, [Issue("<root>", "The document is empty.")]
    if not isinstance(loaded, dict):
        return None, [Issue("<root>", "A profile is a YAML mapping.")]
    return loaded, []


def dump(doc: dict[str, Any]) -> str:
    """Serialise a profile mapping to commented, stably-ordered YAML."""
    ordered: dict[str, Any] = {k: doc[k] for k in _ORDER if k in doc}
    ordered.update({k: doc[k] for k in sorted(doc) if k not in ordered})
    body = yaml.safe_dump(ordered, sort_keys=False, default_flow_style=False, allow_unicode=True)
    return _HEADER + body


def patch(text: str, doc: dict[str, Any]) -> tuple[str, bool]:
    """Rewrite ``text`` so it holds ``doc``, keeping comments when possible.

    Uses ``ruamel.yaml`` (shipped with the ``[web]`` extra) for a
    comment-preserving round trip; without it the document is re-serialised.

    Returns:
        ``(new_text, comments_lost)``.
    """
    try:
        from io import StringIO

        from ruamel.yaml import YAML
    except ImportError:
        return dump(doc), True
    rt = YAML()
    rt.preserve_quotes = True
    try:
        tree = rt.load(text)
    except Exception:
        return dump(doc), True
    if not hasattr(tree, "keys"):
        return dump(doc), True
    _merge(tree, doc)
    out = StringIO()
    rt.dump(tree, out)
    return out.getvalue(), False


def _merge(tree: Any, doc: dict[str, Any]) -> None:
    for key in [k for k in tree if k not in doc]:
        del tree[key]
    for key, value in doc.items():
        if isinstance(value, dict) and key in tree and hasattr(tree[key], "keys"):
            _merge(tree[key], value)
        else:
            tree[key] = value
