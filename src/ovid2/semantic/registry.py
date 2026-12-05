"""Semantic registry — one central, kind-keyed catalogue.

Any semantic handle Ovid2 knows about must call :func:`register` at
import time. Consumers read handles via :func:`get` (single lookup) or
:func:`registered` (list a kind).

The registry deliberately mirrors :mod:`ovid2.cdm.registry` so future
semantic kinds (metrics, catalog entries) reuse the same lifecycle,
CLI surface, and test scaffolding.

Column bindings live here too. A :class:`ColumnBinding` attaches a
vocabulary (or valueset) to a specific ``(cdm, table, column)`` tuple
without modifying :class:`ovid2.cdm.handle.CdmHandle`. Bindings are
registered separately so the CDM package stays free of vocabulary
imports (preserves P10 CDM/ETL independence).

A column may carry **several conditional bindings** ("legs"): PCORnet
``DIAGNOSIS.DX`` holds ICD-10-CM when ``DX_TYPE = '10'`` and ICD-9-CM
when ``DX_TYPE = '09'``. Each leg names a discriminator column and the
values that select it (:attr:`ColumnBinding.when_column` /
:attr:`ColumnBinding.when_values`). A column has either one
unconditional binding or any number of conditional legs on the same
discriminator with disjoint values — never a mix.
"""

from __future__ import annotations

from typing import Final

from ovid2.semantic.handle import SemanticHandle, VocabularyHandle

# ---------------------------------------------------------------------------
# Registries
# ---------------------------------------------------------------------------

#: kind -> name -> handle. Kind is the string discriminator on
#: :class:`~ovid2.semantic.handle.SemanticHandle` subclasses.
_REGISTRY: Final[dict[str, dict[str, SemanticHandle]]] = {}

#: (cdm_name, table, column) -> the column's binding legs (one unconditional
#: binding, or several conditional legs).
_BINDINGS: Final[dict[tuple[str, str, str], tuple[ColumnBinding, ...]]] = {}


# ---------------------------------------------------------------------------
# Column bindings
# ---------------------------------------------------------------------------


from dataclasses import dataclass  # noqa: E402  — kept local to make imports obvious.


@dataclass(frozen=True)
class ColumnBinding:
    """Attach a vocabulary or valueset to a CDM column.

    Bindings enable downstream tooling (``translate_by_concept`` mapper
    op, ``semantic_join`` adapter, ``SemanticCoverageTransformer``) to
    discover *what a column means* without hard-coding the mapping.

    Attributes:
        cdm: CDM name the binding applies to (e.g. ``'pcornet_7_0'``).
        table: Table name in the CDM (e.g. ``'diagnosis'``).
        column: Column name (uppercase per Ovid2 convention).
        vocabulary: Registered :class:`VocabularyHandle` name.
        role: Optional semantic role such as ``'diagnosis_code'`` or
            ``'lab_result_loinc'``. Analogous to
            :class:`ovid2.cdm.handle.IdColumn.role`.
        valueset: Optional named valueset within the vocabulary — reserved
            for a future :class:`ValueSetBinding` sibling.
        required: When ``True``, strict formatter validation (opt-in) fails
            if the column is not produced through a semantic-aware path.
            Default ``False`` keeps existing specs valid.
        when_column: Discriminator column (uppercase) in the same table
            that selects this leg, e.g. ``'DX_TYPE'``. ``None`` means the
            binding is unconditional.
        when_values: Discriminator values that select this leg, e.g.
            ``('10',)``. Empty exactly when ``when_column`` is ``None``.
    """

    cdm: str
    table: str
    column: str
    vocabulary: str
    role: str | None = None
    valueset: str | None = None
    required: bool = False
    when_column: str | None = None
    when_values: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.when_column is None and self.when_values:
            raise ValueError(
                f"ColumnBinding for {self.cdm}.{self.table}.{self.column}: "
                "'when_values' needs a 'when_column'."
            )
        if self.when_column is not None and not self.when_values:
            raise ValueError(
                f"ColumnBinding for {self.cdm}.{self.table}.{self.column}: "
                f"conditional on '{self.when_column}' but lists no values."
            )

    @property
    def conditional(self) -> bool:
        """Whether this binding is one conditional leg of a multi-legged column."""
        return self.when_column is not None


# ---------------------------------------------------------------------------
# Handle registration
# ---------------------------------------------------------------------------


def register(handle: SemanticHandle, *, overwrite: bool = False) -> None:
    """Register a semantic handle under ``(handle.kind, handle.name)``.

    Args:
        handle: The :class:`SemanticHandle` (or subclass) to register.
        overwrite: When ``True``, replaces any existing entry. Default
            ``False`` raises on collision.

    Raises:
        ValueError: If ``(kind, name)`` is already registered and
            ``overwrite`` is ``False``.
    """
    bucket = _REGISTRY.setdefault(handle.kind, {})
    if handle.name in bucket and not overwrite:
        raise ValueError(f"Semantic handle '{handle.kind}:{handle.name}' is already registered.")
    bucket[handle.name] = handle


def get(kind: str, name: str) -> SemanticHandle:
    """Return the handle for ``(kind, name)``.

    Raises:
        ValueError: If ``kind`` or ``name`` is not registered.
    """
    bucket = _REGISTRY.get(kind)
    if bucket is None or name not in bucket:
        known = sorted((_REGISTRY.get(kind) or {}).keys())
        raise ValueError(
            f"Unknown semantic handle '{kind}:{name}'. "
            f"Registered under kind '{kind}': {known or '(none)'}."
        )
    return bucket[name]


def get_vocabulary(name: str) -> VocabularyHandle:
    """Return the :class:`VocabularyHandle` for ``name``.

    Type-narrowing shortcut around :func:`get` for the phase-S1 kind.

    Raises:
        ValueError: If ``name`` is not registered as a vocabulary.
    """
    handle = get("vocabulary", name)
    if not isinstance(handle, VocabularyHandle):
        raise ValueError(
            f"Semantic handle 'vocabulary:{name}' is not a VocabularyHandle "
            f"(got {type(handle).__name__})."
        )
    return handle


def registered(kind: str) -> list[str]:
    """Return the sorted list of registered names for ``kind``.

    Unknown kinds return ``[]`` — the registry is open-ended by design.
    """
    return sorted((_REGISTRY.get(kind) or {}).keys())


def registered_kinds() -> list[str]:
    """Return the sorted list of kinds that have at least one registration."""
    return sorted(_REGISTRY.keys())


# ---------------------------------------------------------------------------
# Binding registration
# ---------------------------------------------------------------------------


def bind_column(binding: ColumnBinding, *, overwrite: bool = False) -> None:
    """Register a :class:`ColumnBinding`.

    A column holds either one unconditional binding or several conditional
    legs that share a discriminator column and have disjoint values.

    Args:
        binding: The binding to register.
        overwrite: When ``True``, the binding replaces whatever it conflicts
            with: an unconditional binding replaces every leg of the column;
            a conditional leg replaces an unconditional binding, legs on
            another discriminator, and legs that share one of its values.

    Raises:
        ValueError: If the binding conflicts with a registered one and
            ``overwrite`` is ``False``, or if the referenced vocabulary is
            not registered.
    """
    # Referential integrity check — cheap and catches typos early.
    if binding.vocabulary not in (_REGISTRY.get("vocabulary") or {}):
        raise ValueError(
            f"ColumnBinding for {binding.cdm}.{binding.table}.{binding.column} "
            f"references unknown vocabulary '{binding.vocabulary}'. "
            f"Registered vocabularies: {registered('vocabulary') or '(none)'}."
        )
    key = (binding.cdm, binding.table, binding.column)
    existing = _BINDINGS.get(key, ())
    conflicts = tuple(leg for leg in existing if _legs_conflict(leg, binding))
    if conflicts and not overwrite:
        raise ValueError(
            f"ColumnBinding for {binding.cdm}.{binding.table}.{binding.column} "
            f"is already registered ({_conflict_reason(conflicts[0], binding)})."
        )
    kept = tuple(leg for leg in existing if leg not in conflicts)
    _BINDINGS[key] = (*kept, binding)


def _legs_conflict(existing: ColumnBinding, new: ColumnBinding) -> bool:
    """Return whether two bindings of one column cannot coexist."""
    if not existing.conditional or not new.conditional:
        return True
    if existing.when_column != new.when_column:
        return True
    return bool(set(existing.when_values) & set(new.when_values))


def _conflict_reason(existing: ColumnBinding, new: ColumnBinding) -> str:
    """Return a short reason two bindings of one column conflict."""
    if not existing.conditional and not new.conditional:
        return f"bound to '{existing.vocabulary}'"
    if not existing.conditional or not new.conditional:
        return "a column takes one unconditional binding or conditional legs, not both"
    if existing.when_column != new.when_column:
        return (
            f"legs must share one discriminator column: '{existing.when_column}' "
            f"vs '{new.when_column}'"
        )
    shared = sorted(set(existing.when_values) & set(new.when_values))
    return f"{existing.when_column} value(s) {shared} are already bound to '{existing.vocabulary}'"


def _leg_order(binding: ColumnBinding) -> tuple[str, str, str, tuple[str, ...]]:
    """Sort key: ``(cdm, table, column, when_values)``."""
    return (binding.cdm, binding.table, binding.column, binding.when_values)


def binding_for(cdm: str, table: str, column: str) -> ColumnBinding | None:
    """Return the *unconditional* binding for ``(cdm, table, column)``.

    Returns ``None`` when the column is unbound **or** bound through
    conditional legs — use :func:`bindings_for_column` to read those.
    """
    legs = _BINDINGS.get((cdm, table, column), ())
    if len(legs) == 1 and not legs[0].conditional:
        return legs[0]
    return None


def bindings_for_column(cdm: str, table: str, column: str) -> tuple[ColumnBinding, ...]:
    """Return every binding leg of ``(cdm, table, column)``.

    One element for an unconditional binding, one per leg for a
    multi-legged column, empty when the column is unbound. Legs are sorted
    by their discriminator values.
    """
    return tuple(sorted(_BINDINGS.get((cdm, table, column), ()), key=_leg_order))


def bindings_for(cdm: str, table: str | None = None) -> tuple[ColumnBinding, ...]:
    """Return every binding leg for ``cdm`` (optionally filtered to one ``table``)."""
    result = [
        leg
        for (c, t, _col), legs in _BINDINGS.items()
        if c == cdm and (table is None or t == table)
        for leg in legs
    ]
    return tuple(sorted(result, key=_leg_order))


def all_bindings() -> tuple[ColumnBinding, ...]:
    """Return every registered binding leg, sorted by ``(cdm, table, column)``."""
    return tuple(sorted((leg for legs in _BINDINGS.values() for leg in legs), key=_leg_order))


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


def _clear() -> None:
    """Drop every registration and binding. Test-only."""
    _REGISTRY.clear()
    _BINDINGS.clear()
