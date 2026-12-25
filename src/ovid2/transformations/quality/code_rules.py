"""Length and content rules for clinical codes (EDC data check 1.13).

Each rule answers "does this code look wrong for its terminology?", following
the heuristics of the PCORnet ``potential_code_errors`` program. They judge
the shape of a code, never whether the code exists. Pure Python: the checks
run them over the distinct codes of a table.
"""

from __future__ import annotations

from collections.abc import Callable

__all__ = ["CODE_RULES", "clean_code", "is_bad_code"]


def clean_code(code: str) -> str:
    """Return ``code`` upper-cased without periods, commas and spaces."""
    return code.upper().replace(".", "").replace(",", "").replace(" ", "")


def _has_alpha(code: str) -> bool:
    return any(c.isalpha() for c in code)


def _has_digit(code: str) -> bool:
    return any(c.isdigit() for c in code)


def _all_of(code: str, digit: str) -> bool:
    return bool(code) and set(code) == {digit}


def _icd9_dx(code: str) -> bool:
    return (
        (_has_alpha(code) and code[:1] not in ("E", "V"))
        or not 3 <= len(code) <= 5
        or code.startswith("000")
        or not _has_digit(code)
    )


def _icd10_dx(code: str) -> bool:
    return (
        code[:1].isdigit()
        or not 3 <= len(code) <= 7
        or code.startswith(("000", "999"))
        or not _has_digit(code)
    )


def _snomed(code: str) -> bool:
    return _has_alpha(code) or not 6 <= len(code) <= 18 or _all_of(code, "0") or _all_of(code, "9")


def _cpt(code: str) -> bool:
    # Modifiers may follow the five-character code.
    code = code[:5]
    return len(code) < 5 or code in ("00000", "99999") or not _has_digit(code)


def _icd9_px(code: str) -> bool:
    return not 3 <= len(code) <= 4 or _has_alpha(code) or code == "0000"


def _icd10_px(code: str) -> bool:
    return len(code) != 7 or code in ("0000000", "9999999")


def _ndc(code: str) -> bool:
    return _has_alpha(code) or len(code) != 11 or _all_of(code, "0") or _all_of(code, "9")


def _rxcui(code: str) -> bool:
    return _has_alpha(code) or not 2 <= len(code) <= 7


def _cvx(code: str) -> bool:
    return _has_alpha(code) or not 2 <= len(code) <= 3


def _loinc(code: str) -> bool:
    return _has_alpha(code) or not 3 <= len(code) <= 8 or code[-2:-1] != "-"


#: Rule name (used in a characterization spec) -> "is this code bad?".
CODE_RULES: dict[str, Callable[[str], bool]] = {
    "icd9dx": _icd9_dx,
    "icd10dx": _icd10_dx,
    "snomed": _snomed,
    "cpt": _cpt,
    "icd9px": _icd9_px,
    "icd10px": _icd10_px,
    "ndc": _ndc,
    "rxcui": _rxcui,
    "cvx": _cvx,
    "loinc": _loinc,
}


def is_bad_code(rule: str, code: str) -> bool:
    """Return whether ``code`` breaks ``rule``.

    Raises:
        KeyError: When ``rule`` is not in :data:`CODE_RULES`.
    """
    return CODE_RULES[rule](clean_code(code))
