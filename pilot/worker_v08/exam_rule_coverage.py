"""Cut 2 of the rule compliance ledger (owner decision 16/12/2026).

Before an exam is published, every rule of its lot (``lot_rules``: its
``requirement_ids`` and, CHG-1112, its ``reexamined_requirement_ids``, or
``characterized_requirement_ids`` for a characterization lot) is either

* covered by at least one case of the exam: the case's public obligation (the
  S2 signal, ``REQ-<code>``) or one of its ``rule:<code>`` citations
  (``derived_from``) names it; or
* declared NOT EXAMINABLE by the examiner, with a reason from a closed
  catalogue.

A rule with neither stops the publication (EXAM_RULE_WITHOUT_CASE), and the
exam goes back to the examiner.

The declaration travels sealed inside the reference package
(LF_EXAM_REFERENCE_V4 = V3 plus ``rule_coverage``), bound to the exact oracle
by ``holdout_sha256``: which cases cover which rule is keyed by exit code and
never published. ``claude_meta`` carries only its fingerprint and the list of
rules declared not examinable with their reason: no case name, code or
content. The T40 rehearsal recomputes it from the sealed signal and
derivation with main's code (``verify``).

An exam published before this change (V1/V2/V3 reference, no fingerprint in
``claude_meta``) stays valid and is treated as before (rule 8).

Pure functions only: no I/O, no case content is read.
"""
from __future__ import annotations

import hashlib
import json

VERSION = "LF_EXAM_RULE_COVERAGE_V1"
DECLARATION_VERSION = "LF_EXAM_NOT_EXAMINABLE_V1"

# Closed catalogue. Adding a reason is a change of its own (CHG).
REASONS = {
    "REQUIERE_FALLA_INYECTADA":
        "solo se observa con una falla inyectada en la infraestructura (p. ej., la base caída)",
    "REQUIERE_CONFIGURACION_ALTERNATIVA":
        "solo se observa arrancando con otra configuración (p. ej., el coste del hash)",
    "SOLO_NAVEGADOR_REAL":
        "solo se observa en un navegador real (foco, gestores de contraseñas, temporizadores del cliente)",
    "TIEMPO_REAL":
        "depende de que pase tiempo real (ventanas, caducidades) más allá del presupuesto del examen",
}
NOTE_MAX = 500

PUBLIC_SHA = "rule_coverage_sha256"
PUBLIC_LIST = "not_examinable"

WITHOUT_CASE = "EXAM_RULE_WITHOUT_CASE"
INVALID = "EXAM_RULE_COVERAGE_INVALID"
REASON_INVALID = "EXAM_RULE_COVERAGE_REASON_INVALID"
NOT_IN_LOT = "EXAM_RULE_COVERAGE_NOT_IN_LOT"
CONTRADICTION = "EXAM_RULE_COVERAGE_CONTRADICTION"
# T40 only.
UNSEALED = "EXAM_RULE_COVERAGE_UNSEALED"
FINGERPRINT = "EXAM_RULE_COVERAGE_FINGERPRINT_MISMATCH"
PUBLIC_MISMATCH = "EXAM_RULE_COVERAGE_PUBLIC_MISMATCH"
RECOMPUTED = "EXAM_RULE_COVERAGE_RECOMPUTED_MISMATCH"


class CoverageError(ValueError):
    pass


def lot_rules(lot):
    """The rules a lot's exam is bound to: a characterization lot's pins;
    otherwise its requirement_ids and then, CHG-1112, the rules reused as is
    whose files the lot rewrites (``reexamined_requirement_ids``), each once.
    None when the lot or the CHG-1112 field is malformed (callers block)."""
    if not isinstance(lot, dict):
        return None
    if lot.get("lot_kind") == "CHARACTERIZATION":
        return lot.get("characterized_requirement_ids")
    own = lot.get("requirement_ids")
    if "reexamined_requirement_ids" not in lot:
        return own
    extra = lot["reexamined_requirement_ids"]
    if (not isinstance(own, list) or not isinstance(extra, list) or not extra
            or not all(_requirement(r) for r in extra) or len(set(extra)) != len(extra)
            or set(extra) & set(own)):
        return None
    return list(own) + list(extra)


def _requirement(value) -> bool:
    return isinstance(value, str) and value.startswith("REQ-") and len(value) > 4 and value.strip() == value


def declaration(value) -> dict[str, dict]:
    """The examiner's declaration file (``--not-examinable``):
    {"schema_version": LF_EXAM_NOT_EXAMINABLE_V1,
     "rules": {"REQ-<code>": {"reason": <catalogue>, "note": <optional, private>}}}.
    None (no file) is an empty declaration."""
    if value is None:
        return {}
    if (not isinstance(value, dict) or set(value) != {"schema_version", "rules"}
            or value["schema_version"] != DECLARATION_VERSION or not isinstance(value["rules"], dict)):
        raise CoverageError(INVALID)
    out = {}
    for rid, row in value["rules"].items():
        if not _requirement(rid) or not isinstance(row, dict) or not set(row) <= {"reason", "note"}:
            raise CoverageError(INVALID)
        if row.get("reason") not in REASONS:
            raise CoverageError(REASON_INVALID + ":" + str(rid))
        note = row.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > NOTE_MAX):
            raise CoverageError(INVALID)
        out[rid] = {"reason": row["reason"], **({"note": note} if note else {})}
    return out


def covered(signal: dict | None, derivation: dict | None, lot_rules) -> dict[str, list[str]]:
    """{REQ: [exit codes]}: the lot rules each case of the exam names, by its
    public obligation or by a ``rule:`` citation of its derivation."""
    rules = set(lot_rules or [])
    out: dict[str, set[str]] = {}
    for exit_code, obligation in (signal or {}).items():
        if obligation in rules:
            out.setdefault(obligation, set()).add(str(exit_code))
    for exit_code, row in (derivation or {}).items():
        for item in (row or {}).get("derived_from") or []:
            kind, _, value = str(item).partition(":")
            requirement = "REQ-" + value.strip()
            if kind == "rule" and requirement in rules:
                out.setdefault(requirement, set()).add(str(exit_code))
    return {rid: sorted(codes, key=lambda c: (len(c), c)) for rid, codes in sorted(out.items())}


def build(lot_rules, cases: dict[str, list[str]], declared: dict[str, dict]) -> dict:
    """The sealed value, or CoverageError with the first problem found. Every
    rule without a case or declaration is named (all of them)."""
    rules = sorted(set(lot_rules or []))
    foreign = sorted(set(declared) - set(rules))
    if foreign:
        raise CoverageError(NOT_IN_LOT + ":" + ",".join(foreign))
    both = sorted(set(declared) & set(cases))
    if both:
        raise CoverageError(CONTRADICTION + ":" + ",".join(both))
    missing = [rid for rid in rules if rid not in cases and rid not in declared]
    if missing:
        raise CoverageError(WITHOUT_CASE + ":" + ",".join(missing))
    return {"schema_version": VERSION, "lot_rules": rules,
            "covered": {rid: list(cases[rid]) for rid in sorted(cases)},
            "not_examinable": {rid: dict(declared[rid]) for rid in sorted(declared)}}


def valid_sealed(value) -> bool:
    if (not isinstance(value, dict) or set(value) != {"schema_version", "lot_rules", "covered", "not_examinable"}
            or value["schema_version"] != VERSION or not isinstance(value["lot_rules"], list)
            or not all(_requirement(r) for r in value["lot_rules"])
            or not isinstance(value["covered"], dict) or not isinstance(value["not_examinable"], dict)):
        return False
    for rid, codes in value["covered"].items():
        if (not _requirement(rid) or not isinstance(codes, list) or not codes
                or not all(isinstance(c, str) and c.isdigit() for c in codes)):
            return False
    try:
        declaration({"schema_version": DECLARATION_VERSION, "rules": value["not_examinable"]})
        build(value["lot_rules"], value["covered"], value["not_examinable"])
    except CoverageError:
        return False
    return True


def fingerprint(sealed: dict) -> str:
    return hashlib.sha256(json.dumps(sealed, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def public(sealed: dict) -> dict:
    """What ``claude_meta`` carries: the fingerprint and the rules declared
    not examinable with their reason (never the private note, never a case)."""
    return {PUBLIC_SHA: fingerprint(sealed),
            PUBLIC_LIST: [{"requirement_id": rid, "reason": row["reason"]}
                          for rid, row in sorted(sealed["not_examinable"].items())]}


def valid_public(meta: dict) -> bool:
    sha, rows = meta.get(PUBLIC_SHA), meta.get(PUBLIC_LIST)
    return (isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)
            and isinstance(rows, list)
            and all(isinstance(r, dict) and set(r) == {"requirement_id", "reason"}
                    and _requirement(r["requirement_id"]) and r["reason"] in REASONS for r in rows))


def declared_in_meta(meta) -> bool:
    """An exam published with the cut-2 declaration (either public key)."""
    return isinstance(meta, dict) and (PUBLIC_SHA in meta or PUBLIC_LIST in meta)


def verify(sealed, signal: dict | None, derivation: dict | None, lot_rules, meta: dict) -> str | None:
    """T40: the sealed declaration of a V4 reference against the exam's own
    signal and derivation, the lot and the public metadata. None if it holds,
    else a fixed code (never a case)."""
    if not valid_sealed(sealed) or not isinstance(meta, dict) or not valid_public(meta):
        return INVALID
    if fingerprint(sealed) != meta[PUBLIC_SHA]:
        return FINGERPRINT
    if public(sealed)[PUBLIC_LIST] != meta[PUBLIC_LIST]:
        return PUBLIC_MISMATCH
    if sorted(set(lot_rules or [])) != sealed["lot_rules"] or covered(signal, derivation, lot_rules) != sealed["covered"]:
        return RECOMPUTED
    return None
