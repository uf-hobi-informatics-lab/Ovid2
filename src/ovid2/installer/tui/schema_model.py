"""Pure helpers for drawing a form from a JSON schema.

The terminal twin of ``web/static/schema_form.js``: the same rules decide what
a schema node is (section, map, list, closed list, scalar), and an empty field
removes its key so a document only holds what was filled in.
"""

from __future__ import annotations

import copy
from typing import Any

__all__ = ["describe", "get_at", "kind_of", "parse_scalar", "pruned", "resolve", "set_at"]

Path = tuple[str, ...]


def resolve(schema: dict[str, Any] | None, root: dict[str, Any]) -> dict[str, Any]:
    """Follow ``$ref``, the non-null branch of ``anyOf`` and a single ``allOf``."""
    node = dict(schema or {})
    for _ in range(20):
        if "$ref" in node:
            target: Any = root
            for part in str(node["$ref"]).removeprefix("#/").split("/"):
                target = (target or {}).get(part)
            node = {**{k: v for k, v in node.items() if k != "$ref"}, **(target or {})}
        elif isinstance(node.get("anyOf"), list):
            real = [option for option in node["anyOf"] if option.get("type") != "null"]
            rest = {k: v for k, v in node.items() if k != "anyOf"}
            node = {**rest, **(real[0] if real else {})}
        elif isinstance(node.get("allOf"), list) and len(node["allOf"]) == 1:
            rest = {k: v for k, v in node.items() if k != "allOf"}
            node = {**rest, **node["allOf"][0]}
        else:
            break
    return node


def kind_of(schema: dict[str, Any]) -> str:
    """Classify a resolved node.

    Returns:
        ``section`` (an object with listed properties and / or named entries),
        ``freeform`` (an object with neither), ``list``, ``boolean``,
        ``integer``, ``number`` or ``string``.
    """
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((item for item in kind if item != "null"), None)
    if kind is None:
        if "enum" in schema or "const" in schema:
            return "string"
        kind = "object" if "properties" in schema or "additionalProperties" in schema else "string"
    if kind == "object":
        has_entries = isinstance(schema.get("additionalProperties"), dict)
        return "section" if schema.get("properties") or has_entries else "freeform"
    if kind == "array":
        return "list"
    return str(kind)


def describe(schema: dict[str, Any]) -> str:
    """Return the help text of a field: description, variable, restart, status."""
    parts = [str(schema.get("description") or "")]
    if schema.get("x-ovid2-env"):
        parts.append(f"Environment variable: {schema['x-ovid2-env']}.")
    if schema.get("x-ovid2-restart"):
        parts.append("Restart: " + ", ".join(schema["x-ovid2-restart"]) + ".")
    if schema.get("x-ovid2-status") == "inert":
        parts.append("Stored, but no service reads this setting yet.")
    return " ".join(part for part in parts if part)


def get_at(doc: dict[str, Any], path: Path) -> Any:
    """Return the value at ``path`` or ``None``."""
    node: Any = doc
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def set_at(doc: dict[str, Any], path: Path, value: Any) -> None:
    """Set the value at ``path``; ``None`` removes the key."""
    node = doc
    for part in path[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = node[part] = {}
        node = child
    if value is None:
        node.pop(path[-1], None)
    else:
        node[path[-1]] = value


def pruned(doc: Any) -> Any:
    """Return a copy without empty strings, ``None`` and empty mappings."""
    if not isinstance(doc, dict):
        return copy.deepcopy(doc)
    out: dict[str, Any] = {}
    for key, value in doc.items():
        kept = pruned(value)
        if kept is None or kept == "" or (isinstance(kept, dict) and not kept):
            continue
        out[key] = kept
    return out


def parse_scalar(text: str, kind: str) -> Any:
    """Turn typed text into a value of ``kind``; empty text is ``None``.

    Text that is not a number stays text, so the schema check reports it.
    """
    text = text.strip()
    if not text:
        return None
    if kind in {"integer", "number"}:
        try:
            return int(text) if kind == "integer" else float(text)
        except ValueError:
            return text
    return text
