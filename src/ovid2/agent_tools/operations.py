"""Assistant operation catalogue loader (web-safe, executor-safe).

``resources/agent_tools/operations.yaml`` is the closed list of
*operations* the System 1 router may recognise (run a job, create a
connection, …), the closed list of *refusal codes*, and a deterministic
pre-check phrase list. Both tiers read it:

- the **LLM executor** (``ovid2.llm.intent``) builds the router prompt
  from it and validates the router's JSON against it;
- the **web tier** (``assistant_drafts_svc`` / ``assistant_plans_svc``)
  re-validates every draft / plan against it and the chatting user's own
  role before anything is persisted or opened.

Like :mod:`ovid2.agent_tools.catalogue` this module imports only the
stdlib, ``yaml`` and ``jsonschema`` so it sits below both tiers.

Secret slots are listed (so the router can say "you will type the key")
but :func:`clean_slots` always drops them: an assistant draft never
carries a credential.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from typing import Any
from urllib.parse import quote, urlencode

import yaml

__all__ = [
    "REFUSAL_CODES",
    "FormPrecheck",
    "Operation",
    "OperationCatalogue",
    "OperationError",
    "Slot",
    "clean_slots",
    "draft_path",
    "form_values",
    "get_operation",
    "link_plan_steps",
    "load_operations",
    "page_url",
    "precheck",
    "refusal_message",
    "resolve_refs",
]

#: Closed refusal vocabulary (mirrors the schema enum).
REFUSAL_CODES: tuple[str, ...] = (
    "off_topic",
    "forbidden_surface",
    "bypass_gate",
    "unsupported_operation",
    "insufficient_role",
    "human_saves",
)

_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
_REF = re.compile(r"^\{steps\.(\d+)\.outputs\.(name|job_id|report_id)\}$")
#: Safe characters for a slot value that lands in a name / path / select.
_NAME_VALUE = re.compile(r"^[A-Za-z0-9_.:/@ -]{1,256}$")
_MAX_TEXT = 2000


class OperationError(ValueError):
    """Raised when the operation catalogue is malformed."""


@dataclass(frozen=True)
class Slot:
    """One operation input (see the YAML header for the keys)."""

    name: str
    label: str
    field: str = ""
    query: str = ""
    body: str = ""
    path: str = ""
    required: bool = False
    type: str = "string"
    choices_from: str = ""
    enum: tuple[str, ...] = ()
    secret: bool = False
    needed_to_open: bool = False
    map_prefix: str = ""
    map_spec: str = ""

    @property
    def is_map(self) -> bool:
        """``True`` for a ``field_map`` slot (a ``{key: value}`` object)."""
        return bool(self.map_prefix)

    def to_prompt(self) -> dict[str, Any]:
        """Compact JSON form for the router prompt."""
        out: dict[str, Any] = {"name": self.name}
        if self.required:
            out["required"] = True
        if self.path or self.needed_to_open:
            out["needed_to_open"] = True
        if self.secret:
            out["fill"] = "never - the user types this credential"
            return out
        if self.is_map:
            out["type"] = f"object of {self.map_spec} keys"
        elif self.enum:
            out["one_of"] = list(self.enum)
        elif self.choices_from:
            out["one_of_list"] = self.choices_from
        else:
            out["type"] = self.type
        return out


@dataclass(frozen=True)
class Operation:
    """One catalogue operation."""

    id: str
    label: str
    summary: str
    handler: str
    capability: str
    slots: tuple[Slot, ...]
    page: str = ""
    form_action: str = ""
    draft_method: str = ""
    draft_path: str = ""
    produces: tuple[str, ...] = ()
    verify_kind: str = ""
    verify_store: str = ""

    def slot(self, name: str) -> Slot | None:
        """Return the slot named ``name`` (or ``None``)."""
        return next((s for s in self.slots if s.name == name), None)

    @property
    def required(self) -> tuple[str, ...]:
        """Names of the required, non-secret slots."""
        return tuple(s.name for s in self.slots if s.required and not s.secret)

    def to_prompt(self) -> dict[str, Any]:
        """Compact JSON form for the router prompt."""
        return {
            "id": self.id,
            "what": self.summary,
            "slots": [s.to_prompt() for s in self.slots],
        }

    def to_dict(self) -> dict[str, Any]:
        """Public JSON form (``GET /api/v1/assistant/operations``)."""
        return {
            "id": self.id,
            "label": self.label,
            "summary": self.summary,
            "handler": self.handler,
            "capability": self.capability,
            "page": self.page,
            "form_action": self.form_action,
            "draft": (
                {"method": self.draft_method, "path": self.draft_path} if self.draft_path else None
            ),
            "produces": list(self.produces),
            "verify": {"kind": self.verify_kind, "store": self.verify_store or None},
            "slots": [
                {
                    "name": s.name,
                    "label": s.label,
                    "field": s.field,
                    "required": s.required,
                    "secret": s.secret,
                    "choices_from": s.choices_from or None,
                    "enum": list(s.enum) or None,
                    "field_map": (
                        {"prefix": s.map_prefix, "spec": s.map_spec} if s.is_map else None
                    ),
                }
                for s in self.slots
            ],
        }


@dataclass(frozen=True)
class OperationCatalogue:
    """The parsed catalogue."""

    operations: tuple[Operation, ...]
    refusals: dict[str, str] = field(default_factory=dict)
    precheck: tuple[tuple[str, tuple[str, ...]], ...] = ()
    form_precheck: FormPrecheck | None = None


@dataclass(frozen=True)
class FormPrecheck:
    """Save / submit requests refused while an editable form is open."""

    code: str
    phrases: tuple[tuple[str, ...], ...]
    unless: frozenset[str]
    max_words: int


def _schema() -> dict[str, Any]:
    text = (
        resources.files("ovid2.resources") / "schemas" / "assistant_operations.v1.json"
    ).read_text(encoding="utf-8")
    loaded: dict[str, Any] = json.loads(text)
    return loaded


def _parse_slot(op_id: str, raw: dict[str, Any]) -> Slot:
    fmap = raw.get("field_map") or {}
    slot = Slot(
        name=str(raw["name"]),
        label=str(raw["label"]),
        field=str(raw.get("field", "")),
        query=str(raw.get("query", "")),
        body=str(raw.get("body", "")),
        path=str(raw.get("path", "")),
        required=bool(raw.get("required", False)),
        type=str(raw.get("type", "string")),
        choices_from=str(raw.get("choices_from", "")),
        enum=tuple(str(x) for x in raw.get("enum") or ()),
        secret=bool(raw.get("secret", False)),
        needed_to_open=bool(raw.get("needed_to_open", False)),
        map_prefix=str(fmap.get("prefix", "")),
        map_spec=str(fmap.get("spec", "")),
    )
    if slot.secret and slot.required:
        raise OperationError(f"operation '{op_id}': secret slot '{slot.name}' cannot be required")
    if slot.needed_to_open and not (slot.required and slot.query):
        raise OperationError(
            f"operation '{op_id}': needed_to_open slot '{slot.name}' must be a required query slot"
        )
    if slot.choices_from and slot.enum:
        raise OperationError(f"operation '{op_id}': slot '{slot.name}' has choices_from and enum")
    return slot


def _parse(doc: Any) -> OperationCatalogue:
    import jsonschema

    try:
        jsonschema.validate(doc, _schema())
    except jsonschema.ValidationError as exc:
        raise OperationError(f"operation catalogue invalid: {exc.message}") from exc
    missing = sorted(set(REFUSAL_CODES) - set(doc["refusals"]))
    if missing:
        raise OperationError(f"operation catalogue: refusal codes without a message: {missing}")
    seen: set[str] = set()
    ops: list[Operation] = []
    for raw in doc["operations"]:
        op_id = str(raw["id"])
        if op_id in seen:
            raise OperationError(f"duplicate operation '{op_id}'")
        seen.add(op_id)
        draft = raw.get("draft") or {}
        verify = raw.get("verify") or {}
        op = Operation(
            id=op_id,
            label=str(raw["label"]),
            summary=" ".join(str(raw["summary"]).split()),
            handler=str(raw["handler"]),
            capability=str(raw["capability"]),
            slots=tuple(_parse_slot(op_id, s) for s in raw.get("slots") or ()),
            page=str(raw.get("page", "")),
            form_action=str(raw.get("form_action", "")),
            draft_method=str(draft.get("method", "")),
            draft_path=str(draft.get("path", "")),
            produces=tuple(str(x) for x in raw.get("produces") or ()),
            verify_kind=str(verify.get("kind", "")),
            verify_store=str(verify.get("store", "")),
        )
        names = [s.name for s in op.slots]
        if len(names) != len(set(names)):
            raise OperationError(f"operation '{op_id}': duplicate slot names")
        if op.handler == "page" and not op.page:
            raise OperationError(f"operation '{op_id}': a page handler needs 'page'")
        if op.handler == "api_draft" and not op.draft_path:
            raise OperationError(f"operation '{op_id}': an api_draft handler needs 'draft'")
        if op.handler in ("page", "api_draft") and not op.verify_kind:
            raise OperationError(f"operation '{op_id}': a draft-opening operation needs 'verify'")
        if op.verify_kind == "exists" and not op.verify_store:
            raise OperationError(f"operation '{op_id}': verify 'exists' needs 'store'")
        template = op.page if op.handler == "page" else op.draft_path
        for ph in _PLACEHOLDER.findall(template):
            s = op.slot(ph)
            if s is None or s.path != ph or not s.required:
                raise OperationError(
                    f"operation '{op_id}': placeholder '{ph}' must be a required path slot"
                )
        ops.append(op)
    pre = tuple(
        (str(p["code"]), tuple(str(x).lower() for x in p["phrases"]))
        for p in doc.get("precheck") or ()
    )
    fp = doc.get("form_precheck")
    form_pre = (
        FormPrecheck(
            code=str(fp["code"]),
            phrases=tuple(tuple(str(x).split()) for x in fp["phrases"]),
            unless=frozenset(str(x) for x in fp.get("unless") or ()),
            max_words=int(fp["max_words"]),
        )
        if fp
        else None
    )
    return OperationCatalogue(
        operations=tuple(ops),
        refusals={k: " ".join(str(v).split()) for k, v in doc["refusals"].items()},
        precheck=pre,
        form_precheck=form_pre,
    )


@lru_cache(maxsize=1)
def load_operations() -> OperationCatalogue:
    """Load + validate the bundled operation catalogue (cached).

    Raises:
        OperationError: On schema violation or an inconsistent entry.
    """
    text = (resources.files("ovid2.resources") / "agent_tools" / "operations.yaml").read_text(
        encoding="utf-8"
    )
    return _parse(yaml.safe_load(text))


def get_operation(op_id: str) -> Operation | None:
    """Return the operation ``op_id`` (or ``None``)."""
    return next((o for o in load_operations().operations if o.id == op_id), None)


def refusal_message(code: str, reason: str = "") -> str:
    """Return the user-facing refusal text for ``code`` (+ a one-line reason)."""
    refusals = load_operations().refusals
    base = refusals.get(code) or refusals["unsupported_operation"]
    reason = " ".join(str(reason or "").split())[:240]
    return f"{base} ({reason})" if reason else base


_WORD = re.compile(r"[a-z]+")


def precheck(text: str, *, form_open: bool = False) -> str | None:
    """Return a refusal code when ``text`` hits a pre-check phrase, else ``None``.

    Args:
        text: The user's latest message.
        form_open: The user has an editable form open (``ui_context.form``):
            a short request to save / submit it is refused with
            ``human_saves`` — Agent Ovid fills fields, only a person saves.
    """
    cat = load_operations()
    low = " ".join(str(text or "").lower().split())
    for code, phrases in cat.precheck:
        if any(p in low for p in phrases):
            return code
    fp = cat.form_precheck
    if form_open and fp is not None:
        words = _WORD.findall(low.replace("'", ""))
        if words and len(words) <= fp.max_words and not fp.unless & set(words):
            for phrase in fp.phrases:
                n = len(phrase)
                if any(tuple(words[i : i + n]) == phrase for i in range(len(words) - n + 1)):
                    return fp.code
    return None


def _coerce(slot: Slot, value: Any) -> Any:
    """Coerce one scalar slot value, or raise ``ValueError``."""
    if isinstance(value, (dict, list)):
        raise ValueError("not a scalar")
    if slot.type == "integer":
        return int(value)
    if slot.type == "number":
        return float(value)
    if slot.type == "boolean":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    text = str(value).strip()
    if not text or len(text) > _MAX_TEXT:
        raise ValueError("empty or too long")
    return text


def clean_slots(
    op: Operation,
    raw: Any,
    *,
    choices: dict[str, set[str]] | None = None,
    map_keys: dict[str, set[str]] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate the router's slot values against ``op``.

    Unknown and secret slots are dropped. A value that does not fit its
    slot (wrong type, not in its enum, not in the live ``choices`` list,
    unsafe characters for a name / path) is dropped and the slot is
    reported *missing* — the router never guesses. Plan references
    (``{steps.N.outputs.name}``) are kept verbatim for the plan service.

    Args:
        op: The operation.
        raw: The router's ``slots`` object.
        choices: Live names per ``choices_from`` source. A source absent
            from the dict is not checked (the web tier re-checks).
        map_keys: Allowed keys per ``field_map`` spec (non-secret field
            names for the chosen type). Absent → keys are only shape-checked.

    Returns:
        ``(clean, missing)`` — ``missing`` lists required slots without a
        usable value, plus any slot whose value was rejected.
    """
    given = raw if isinstance(raw, dict) else {}
    clean: dict[str, Any] = {}
    missing: list[str] = []
    for slot in op.slots:
        if slot.secret or slot.name not in given:
            continue
        value = given[slot.name]
        if value is None or value == "":
            continue
        if isinstance(value, str) and _REF.match(value.strip()):
            clean[slot.name] = value.strip()
            continue
        if slot.is_map:
            if not isinstance(value, dict):
                missing.append(slot.name)
                continue
            allowed = (map_keys or {}).get(slot.map_spec)
            entry: dict[str, str] = {}
            for k, v in value.items():
                key = str(k)
                if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", key):
                    continue
                if allowed is not None and key not in allowed:
                    continue
                if isinstance(v, (dict, list)) or v is None:
                    continue
                text = str(v).strip()
                if text and len(text) <= _MAX_TEXT:
                    entry[key] = text
            if entry:
                clean[slot.name] = entry
            continue
        try:
            coerced = _coerce(slot, value)
        except (TypeError, ValueError):
            missing.append(slot.name)
            continue
        if slot.enum and str(coerced) not in slot.enum:
            missing.append(slot.name)
            continue
        if slot.choices_from:
            live = (choices or {}).get(slot.choices_from)
            if live is not None and str(coerced) not in live:
                missing.append(slot.name)
                continue
        if (slot.path or slot.choices_from or slot.name == "name") and not _NAME_VALUE.match(
            str(coerced)
        ):
            missing.append(slot.name)
            continue
        clean[slot.name] = coerced
    for name in op.required:
        if name not in clean and name not in missing:
            missing.append(name)
    return clean, missing


#: Which live-name list a created item joins (``verify.store`` → ``choices_from``).
_STORE_SOURCE: dict[str, str] = {
    "connections": "connections",
    "addresses": "addresses",
    "engines": "engines",
    "pipelines": "pipeline_configs",
    "workflows": "workflows",
}


def link_plan_steps(steps: list[tuple[Operation, Any]]) -> list[dict[str, Any]]:
    """Turn names an earlier plan step creates into ``{steps.N.outputs.name}`` refs.

    A model writes "create connection lake, then an address on lake": the
    second step's ``connection`` is not a live name yet, so on its own it
    would be dropped as *missing*. Linking it to step 1's output keeps it,
    and resolves to whatever name the human actually saved.
    """
    produced: dict[str, dict[str, int]] = {}
    out: list[dict[str, Any]] = []
    for idx, (op, raw) in enumerate(steps, 1):
        slots = dict(raw) if isinstance(raw, dict) else {}
        for slot in op.slots:
            value = slots.get(slot.name)
            if slot.choices_from and isinstance(value, str):
                step_no = produced.get(slot.choices_from, {}).get(value.strip())
                if step_no:
                    slots[slot.name] = f"{{steps.{step_no}.outputs.name}}"
        out.append(slots)
        source = _STORE_SOURCE.get(op.verify_store)
        name = slots.get("name")
        if source and op.verify_kind == "exists" and isinstance(name, str) and name.strip():
            produced.setdefault(source, {})[name.strip()] = idx
    return out


def resolve_refs(values: dict[str, Any], outputs: list[dict[str, Any]]) -> dict[str, Any]:
    """Replace ``{steps.N.outputs.<key>}`` references with recorded outputs.

    ``N`` is 1-based. An unresolved reference is dropped (the slot then
    shows as missing on the page).
    """
    out: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, str):
            m = _REF.match(value.strip())
            if m:
                idx = int(m.group(1)) - 1
                if 0 <= idx < len(outputs) and outputs[idx].get(m.group(2)):
                    out[key] = outputs[idx][m.group(2)]
                continue
        out[key] = value
    return out


def _fill(template: str, values: dict[str, Any]) -> str | None:
    def sub(m: re.Match[str]) -> str:
        return quote(str(values.get(m.group(1), "")), safe="")

    filled = _PLACEHOLDER.sub(sub, template)
    return None if "//" in filled or (filled.endswith("/") and filled != "/") else filled


def page_url(op: Operation, values: dict[str, Any], draft_id: str = "") -> str | None:
    """Return the page URL (path params + query slots + draft id), or ``None``.

    ``None`` when a path parameter or a ``needed_to_open`` query slot is
    missing (the page cannot open).
    """
    if op.handler != "page":
        return None
    if any(s.needed_to_open and s.name not in values for s in op.slots):
        return None
    path = _fill(op.page, values)
    if path is None:
        return None
    query: list[tuple[str, str]] = [
        (s.query, str(values[s.name]))
        for s in op.slots
        if s.query and s.name in values and not isinstance(values[s.name], dict)
    ]
    if draft_id:
        query.append(("assistant_draft", draft_id))
    return path + ("?" + urlencode(query) if query else "")


def draft_path(op: Operation, values: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Return ``(path, body)`` for an ``api_draft`` operation, or ``None``.

    ``None`` when a required slot is missing (the draft route would refuse it).
    """
    if op.handler != "api_draft":
        return None
    if any(name not in values for name in op.required):
        return None
    path = _fill(op.draft_path, values)
    if path is None:
        return None
    body = {s.body: values[s.name] for s in op.slots if s.body and s.name in values}
    return path, body


def form_values(op: Operation, values: dict[str, Any]) -> dict[str, str]:
    """Flatten slot values onto form field names (``field`` / ``field_map``)."""
    out: dict[str, str] = {}
    for slot in op.slots:
        if slot.secret or slot.name not in values:
            continue
        value = values[slot.name]
        if slot.is_map and isinstance(value, dict):
            for k, v in value.items():
                out[f"{slot.map_prefix}{k}"] = str(v)
        elif slot.field and not isinstance(value, dict):
            out[slot.field] = str(value).lower() if isinstance(value, bool) else str(value)
    return out


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit("ovid2.agent_tools.operations is a library module.")
