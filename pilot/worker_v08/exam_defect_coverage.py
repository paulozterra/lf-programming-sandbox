"""CHG-1239: every audit defect a lot inherited has a case of its exam, or a
declared reason why it cannot be tested.

The per-rule control (exam_rule_coverage, cut 2) is satisfied by any case of
the rule, so an inherited defect of that rule could go unexamined. Here:

* a case names the defect with one more citation of its ``derived_from``:
  ``defect:<request>:F-...``. It never justifies a case by itself: the case
  still cites the part of the ficha or the contract that defines what it asks
  (exam_derivation), so a defect cannot introduce a new requirement;
* or the examiner declares it NOT EXAMINABLE with a reason of a closed list
  (``--defects-not-examinable``).

``claude_meta`` publishes, per defect, only CASO, NO_EXAMINABLE with its reason
or SIN_CASO. The defect is public (its audit report); which case names it is
not published. The T40 recomputes the list from the sealed derivation.

SHADOW (the mode in the request's receipt): a defect with neither is a note,
the exam is published. ENFORCED: it is not (EXAM_DEFECT_WITHOUT_CASE).
Lots without inherited defects, and requests planned before, are untouched.
"""
from __future__ import annotations

import json
from pathlib import Path

from exam_rule_coverage import NOTE_MAX, REASONS as RULE_REASONS

DECLARATION_VERSION = "LF_EXAM_DEFECTS_NOT_EXAMINABLE_V1"
PUBLIC_KEY = "inherited_defects"
CASE, NOT_EXAMINABLE, WITHOUT = "CASO", "NO_EXAMINABLE", "SIN_CASO"
CITATION = "defect"
REASONS = {**RULE_REASONS,
           "SOLO_LECTURA_DE_CODIGO": ("solo se ve leyendo el código; el comportamiento es el mismo con el "
                                      "defecto y sin él")}

WITHOUT_CASE = "EXAM_DEFECT_WITHOUT_CASE"
INVALID = "EXAM_DEFECT_COVERAGE_INVALID"
NOT_IN_LOT = "EXAM_DEFECT_COVERAGE_NOT_IN_LOT"
CONTRADICTION = "EXAM_DEFECT_COVERAGE_CONTRADICTION"
MISMATCH = "EXAM_DEFECT_COVERAGE_MISMATCH"


class DefectCoverageError(ValueError):
    pass


def lot_defects(root: Path, request: str, lot: dict) -> tuple[list[str], str | None]:
    """(findings the lot inherited, mode of the request); ([], None) without the policy."""
    from pilot.config.project_config import storage_path
    from pilot.orchestrator import inherited_defects as ind
    file = storage_path("requests_root", root=Path(root)) / request / "reuse_assessment.json"
    if file.is_symlink() or not file.is_file():
        return [], None
    try:
        reuse = json.loads(file.read_text("utf-8"))
        policy = ind.of_receipt(reuse)
        if policy is None:
            return [], None
        rows = ind.examinable(ind.for_lot(   # CHG-1247: an exam does not measure the visual spec
            reuse, area=lot.get("area"), requirement_ids=lot.get("requirement_ids"),
            write_paths=lot.get("write_paths")))
    except (OSError, ValueError):
        raise DefectCoverageError(INVALID) from None
    return sorted(r["finding"] for r in rows), policy["mode"]


def declaration(value) -> dict[str, str]:
    """{finding: reason} of the examiner's file; None (no file) is empty."""
    if value is None:
        return {}
    if (not isinstance(value, dict) or set(value) != {"schema_version", "defects"}
            or value["schema_version"] != DECLARATION_VERSION or not isinstance(value["defects"], dict)):
        raise DefectCoverageError(INVALID)
    for row in value["defects"].values():
        if (not isinstance(row, dict) or not {"reason"} <= set(row) <= {"reason", "note"}
                or row["reason"] not in REASONS
                or not isinstance(row.get("note", ""), str) or len(row.get("note", "")) > NOTE_MAX):
            raise DefectCoverageError(INVALID)
    return {finding: row["reason"] for finding, row in value["defects"].items()}


def cited(derivation: dict | None) -> set[str]:
    """The defects the cases of an exam name (keys: case codes or exit codes)."""
    out = set()
    for row in (derivation or {}).values():
        for item in (row or {}).get("derived_from") or []:
            kind, _, value = str(item).partition(":")
            if kind == CITATION:
                out.add(value.strip())
    return out


def build(defects: list[str], named: set[str], declared: dict[str, str]) -> list[dict]:
    """The public row of each defect of the lot."""
    if set(declared) - set(defects):
        raise DefectCoverageError(NOT_IN_LOT + ":" + ",".join(sorted(set(declared) - set(defects))))
    if set(declared) & named:
        raise DefectCoverageError(CONTRADICTION + ":" + ",".join(sorted(set(declared) & named)))
    return [{"finding": d, "state": CASE} if d in named else
            {"finding": d, "state": NOT_EXAMINABLE, "reason": declared[d]} if d in declared else
            {"finding": d, "state": WITHOUT} for d in sorted(defects)]


def without_case(rows: list[dict]) -> list[str]:
    return [r["finding"] for r in rows if r["state"] == WITHOUT]


def public_rows(meta) -> list[dict] | None:
    """The published rows, or None when absent or malformed."""
    rows = meta.get(PUBLIC_KEY) if isinstance(meta, dict) else None
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("finding"), str):
            return None
        keys = {"finding", "state"} | ({"reason"} if row.get("state") == NOT_EXAMINABLE else set())
        if (set(row) != keys or row["state"] not in (CASE, NOT_EXAMINABLE, WITHOUT)
                or "reason" in keys and row["reason"] not in REASONS):
            return None
    return rows if len({r["finding"] for r in rows}) == len(rows) else None


def verify(defects: list[str], derivation: dict | None, meta) -> str | None:
    """T40: the published list against the sealed derivation and the lot."""
    if not defects:
        return MISMATCH if isinstance(meta, dict) and PUBLIC_KEY in meta else None
    rows = public_rows(meta)
    if rows is None:
        return MISMATCH
    try:
        expected = build(defects, cited(derivation),
                         {r["finding"]: r["reason"] for r in rows if r["state"] == NOT_EXAMINABLE})
    except DefectCoverageError:
        return MISMATCH
    return None if rows == expected else MISMATCH
