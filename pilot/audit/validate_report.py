#!/usr/bin/env python3
"""T46: validate an audit report published by the route's audit stage.

Two layers, both deterministic:
1. the skill's own validator (validate_audit_v2.validate), taken from the
   pinned and hash-verified skill (skill_pin), against this repository;
2. route checks on top of the V2 format:
   * the report was produced from the route's input (audit_input_v2.json next to it);
   * audit_context.source_revision == input.base_commit (the request's closing merge);
   * promotion_authorized is false (the stage never authorizes effects);
   * one audit task "RULE:<code>" per acceptance criterion (inverse trace, H4);
   * every EKB code cited in the checklist exists in the live EKB (codes only);
   * CHG-0917: FICHA_BRECHA findings are well formed, and no DEFECT rests on
     a part of the ficha annotated as a gap.
   * CHG-1125: finding_verifications.json, when present, answers only findings
     the request inherited, each backed by its own RULE task and evidence.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from audit_config import AuditConfigError, load  # noqa: E402
from historical_evidence import evidence_view, EvidenceError  # noqa: E402


def route_checks(report: dict, audit_input: dict, ekb_codes: list[str] | None) -> list[str]:
    errors = []
    ctx = report.get("audit_context") or {}
    if ctx.get("source_revision") != audit_input.get("base_commit"):
        errors.append("AUDIT_REPORT_INVALID:SOURCE_REVISION_NOT_REQUEST_CLOSE")
    if ctx.get("promotion_authorized") is not False:
        errors.append("AUDIT_REPORT_INVALID:PROMOTION_NOT_ALLOWED")
    tasks = {t.get("id"): t for t in report.get("audit_tasks", []) if isinstance(t, dict)}
    for criterion in audit_input.get("acceptance_criteria", []):
        code = criterion.split(" :: ", 1)[0]
        task = tasks.get(code)
        if task is None:
            errors.append("AUDIT_CRITERIA_UNCOVERED:" + code)
        elif task.get("status") in ("NOT_APPLICABLE", "NOT_EXECUTED", "BLOCKED") \
                and not (task.get("reason") or "").strip():
            errors.append("AUDIT_CRITERIA_UNJUSTIFIED:" + code)
    if ekb_codes is not None:
        known = set(ekb_codes)
        for check in report.get("checklist", []):
            if isinstance(check, dict) and check.get("ekb_code") not in known:
                errors.append("AUDIT_EKB_CODE_UNKNOWN:" + str(check.get("ekb_code")))
    return errors


FICHA_TOKEN = re.compile(r"ficha:[A-Za-z0-9_./-]{1,200}")
FICHA_MARK = "[FICHA_BRECHA] "


def _cited(finding: dict) -> list[str]:
    """ficha:<path> tokens a finding cites (expected.behavior, correction.code)."""
    expected = finding.get("expected") if isinstance(finding.get("expected"), dict) else {}
    correction = finding.get("correction") if isinstance(finding.get("correction"), dict) else {}
    text = " ".join(str(x) for x in (expected.get("behavior", ""), correction.get("code", "")))
    return sorted({t.rstrip(".") for t in FICHA_TOKEN.findall(text)})


def ficha_checks(report: dict, gap_paths: list[str]) -> list[str]:
    """CHG-0917: a correction cites the part of the ficha that backs it, or the
    finding is a FICHA_BRECHA (never a new behavior presented as requirement).
    * F-FICHA-<slug>: kind GOVERNANCE_GAP, defect starting with
      "[FICHA_BRECHA] " and at least one ficha:<path> citation.
    * A DEFECT that cites a ficha path annotated as a gap of the request's
      ficha is a FICHA_BRECHA in disguise: AUDIT_FINDING_FICHA_BRECHA:<id>.
    Reports without ficha citations (every report before) are unchanged."""
    errors = []
    for finding in report.get("findings", []):
        if not isinstance(finding, dict) or not isinstance(finding.get("id"), str):
            continue
        cited = _cited(finding)
        if finding["id"].startswith("F-FICHA-"):
            if (finding.get("kind") != "GOVERNANCE_GAP"
                    or not str(finding.get("defect", "")).startswith(FICHA_MARK) or not cited):
                errors.append("AUDIT_FINDING_FICHA_BRECHA_INVALID:" + finding["id"])
        elif finding.get("kind") == "DEFECT" and any(
                path == gap or path.startswith(gap + "/") for path in cited for gap in gap_paths):
            errors.append("AUDIT_FINDING_FICHA_BRECHA:" + finding["id"])
    return errors


def request_gap_paths(report_file: Path, root: Path) -> list[str]:
    """Gap paths of the report's request (ficha_gaps.json stored by T7, or
    computed from its pinned analysis); none when it has no ficha."""
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from analysis.host import ficha_readiness
    doc = ficha_readiness.request_gaps(report_file.parent.parent)
    return [] if doc is None else [g["path"] for g in doc.get("gaps") or [] if isinstance(g.get("path"), str)]


def verification_checks(report: dict, report_file: Path) -> list[str]:
    """CHG-1125: the optional verifications file next to the report."""
    from pilot.orchestrator import finding_verifications as fv
    file = report_file.parent / fv.FILE
    if not file.exists():
        return []
    try:
        data = json.loads(file.read_text("utf-8"))
    except (OSError, ValueError):
        return ["AUDIT_FINDING_VERIFICATION_INVALID:UNREADABLE"]
    reuse_file = report_file.parent.parent / "reuse_assessment.json"
    try:
        reuse = json.loads(reuse_file.read_text("utf-8")) if reuse_file.exists() else None
    except (OSError, ValueError):
        return ["AUDIT_FINDING_VERIFICATION_INVALID:REUSE_UNREADABLE"]
    errors = fv.check(data, report_file.parent.parent.name, report, reuse)[1]
    return errors or _own_proof_pointers(data, report_file.parent)


def _own_proof_pointers(data: dict, audit_dir: Path) -> list[str]:
    """CHG-1237: in a finding closed on its own, the measured result and its
    control exist in the captured files (check already bound those files to the
    evidence of the row)."""
    errors = []
    for row in data["verifications"]:
        for key in ("evidence_ref", "control_ref"):
            ref = (row.get("defect_check") or {}).get(key)
            if ref is None:
                continue
            file, _, pointer = ref.partition("#")
            try:
                node = json.loads((audit_dir / "evidence" / file.split("/audit/evidence/", 1)[1])
                                  .read_text("utf-8"))
                for part in pointer[1:].split("/"):
                    part = part.replace("~1", "/").replace("~0", "~")
                    if isinstance(node, list) and not part.isdigit():
                        raise ValueError(part)
                    node = node[int(part)] if isinstance(node, list) else node[part]
            except (OSError, ValueError, KeyError, IndexError, TypeError):
                errors.append("AUDIT_FINDING_VERIFICATION_INVALID:DEFECT_CHECK_EVIDENCE:"
                              + row["finding"])
                break
    return errors


def skill_checks(report: dict, skill_dir: Path, root: Path) -> list[str]:
    sys.path.insert(0, str(skill_dir / "scripts"))
    sys.path.insert(0, str(skill_dir / "validators"))
    try:
        from validate_audit_v2 import validate
    except ImportError as exc:
        return ["AUDIT_SKILL_VALIDATOR_UNAVAILABLE:" + type(exc).__name__]
    return ["SKILL:" + e for e in validate(report, root)]


def validate(report_file: Path, skill_dir: Path, root: Path = ROOT,
             ekb_codes: list[str] | None = None) -> list[str]:
    try:
        report = json.loads(report_file.read_text("utf-8"))
        audit_input = json.loads((report_file.parent / "audit_input_v2.json").read_text("utf-8"))
    except (OSError, ValueError):
        return ["AUDIT_REPORT_INVALID:UNREADABLE"]
    if not isinstance(report, dict) or not isinstance(audit_input, dict):
        return ["AUDIT_REPORT_INVALID:NOT_OBJECT"]
    errors = route_checks(report, audit_input, ekb_codes)
    try:
        errors += ficha_checks(report, request_gap_paths(report_file, root))
    except Exception:
        errors.append("AUDIT_FICHA_GAPS_UNRESOLVED")
    errors += verification_checks(report, report_file)
    try:
        with evidence_view(root, report_file, report, audit_input) as view:
            return errors + skill_checks(report, skill_dir, view)
    except EvidenceError as exc:
        return errors + [str(exc)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return errors + ["AUDIT_PROVENANCE:UNRESOLVED"]


def rule_verdict_warnings(report_file: Path) -> list[str]:
    """CHG-1127: verdict per rule (rule_verdicts.py). Warnings only, unless
    --strict-rule-verdicts; never part of validate() (regla 8)."""
    import rule_verdicts
    try:
        return rule_verdicts.load(report_file.resolve().parent.parent)["warnings"]
    except (ValueError, KeyError, TypeError, AttributeError):
        return ["RULE_VERDICT_UNREADABLE"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--skill-dir", type=Path, required=True)
    ap.add_argument("--report", type=Path, action="append", default=[])
    ap.add_argument("--all", action="store_true", help="every pilot/runs/*/audit/report.json")
    ap.add_argument("--ekb", action="store_true", help="check EKB codes live (needs the secret)")
    ap.add_argument("--strict-rule-verdicts", action="store_true",
                    help="CHG-1127: the rule verdict warnings fail the report (off until rehearsed)")
    a = ap.parse_args()
    try:
        config = load(a.project)
    except AuditConfigError as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1
    reports = list(a.report) + (sorted(ROOT.glob("pilot/runs/*/audit/report.json")) if a.all else [])
    codes = None
    if a.ekb:
        from ekb_reader import EkbError, read_codes
        try:
            codes = read_codes(config)
        except EkbError as exc:
            print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
            return 1
    failed = False
    for file in reports:
        errors = validate(file, a.skill_dir, ROOT, codes)
        warnings = rule_verdict_warnings(file)
        if a.strict_rule_verdicts:
            errors, warnings = errors + warnings, []
        print(json.dumps({"report": str(file.relative_to(ROOT)) if file.is_absolute() else str(file),
                          "status": "AUDIT_REPORT_VALID" if not errors else "AUDIT_REPORT_INVALID",
                          "errors": errors[:50], "error_count": len(errors),
                          "rule_verdict_warnings": warnings[:50]}))
        failed |= bool(errors)
    if not reports:
        print(json.dumps({"status": "NO_AUDIT_REPORTS"}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
