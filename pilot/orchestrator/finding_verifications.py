"""CHG-1125: a later audit verifies an inherited finding as corrected.

Until now an audit DEFECT stayed open until the owner wrote a CORRECTED row in
pilot/registry/finding_closures.json, even when a later audit had already
measured the correction (req-1426 on req-1364, req-1226 on req-1005). The
auditor of a request that inherited open findings (its reuse_assessment.json
finding_policy.open_defects) now writes, next to its report,

    pilot/runs/<request>/audit/finding_verifications.json

    {"schema_version": "LF_AUDIT_FINDING_VERIFICATIONS_V1",
     "request": "<request>",
     "verifications": [{"finding": "<req>:F-...", "rule_code": "<rule>",
                        "verdict": "CORREGIDO" | "SIGUE_ABIERTO",
                        "task": "RULE:<rule>", "evidence_refs": ["EV-..."]}]}

A CORREGIDO verdict closes the finding in T7 only when it is backed by the
same report: the task RULE:<rule> is VERIFIED with a reason that starts with
"CUMPLE" (never "CUMPLE parcial"), and the cited evidence is evidence of that
task. The finding must be one the request inherited (its own policy) and come
from an earlier request. The newest verdict for a finding wins, so a later
SIGUE_ABIERTO reopens it. Everything is read from one commit, so a replay at an
old cutoff (no such file yet) gives the policy of before.

`check` is shared by validate_report.py (publication) and T7 (git objects);
an invalid file never closes anything in T7 (it stays open, as before).
"""
from __future__ import annotations

import re

SCHEMA = "LF_AUDIT_FINDING_VERIFICATIONS_V1"
FILE = "finding_verifications.json"
CORRECTED = "CORREGIDO"
STILL_OPEN = "SIGUE_ABIERTO"
VERDICTS = (CORRECTED, STILL_OPEN)
ROW_KEYS = {"finding", "rule_code", "verdict", "task", "evidence_refs"}
REQUEST = re.compile(r"req-([1-9][0-9]*)\Z")
FINDING = re.compile(r"(req-[1-9][0-9]*):F-[A-Z0-9][A-Z0-9_-]{0,127}\Z")
RULE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,127}\Z")
EVIDENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")


def request_number(request: str) -> int | None:
    match = REQUEST.fullmatch(request) if isinstance(request, str) else None
    return int(match.group(1)) if match else None


def inherited(reuse: dict | None) -> dict:
    """{finding: rule_code} of the open DEFECTs a request's T7 handed to it."""
    policy = (reuse or {}).get("finding_policy") if isinstance(reuse, dict) else None
    rows = policy.get("open_defects", []) if isinstance(policy, dict) else []
    return {d["finding"]: d["rule_code"] for d in rows
            if isinstance(d, dict) and isinstance(d.get("finding"), str)
            and isinstance(d.get("rule_code"), str)}


def _task_backs(task: dict | None, verdict: str, refs: list) -> str | None:
    if not isinstance(task, dict):
        return "TASK_MISSING"
    task_refs = task.get("evidence_refs") if isinstance(task.get("evidence_refs"), list) else []
    if not set(refs) <= set(task_refs):
        return "EVIDENCE_NOT_OF_TASK"
    if verdict != CORRECTED:
        return None
    reason = task.get("reason") if isinstance(task.get("reason"), str) else ""
    if (task.get("status") != "VERIFIED" or not reason.startswith("CUMPLE")
            or reason.startswith("CUMPLE parcial")):
        return "TASK_NOT_FULLY_COMPLIANT"
    return None


def check(data, request: str, report: dict | None, reuse: dict | None) -> tuple[list[dict], list[str]]:
    """(rows, errors) of one request's verifications file.

    `report` is the request's own report.json and `reuse` its
    reuse_assessment.json. Errors are codes `AUDIT_FINDING_VERIFICATION_*`.
    """
    number = request_number(request)
    if (not isinstance(data, dict) or set(data) != {"schema_version", "request", "verifications"}
            or data["schema_version"] != SCHEMA or data["request"] != request or number is None
            or not isinstance(data["verifications"], list)):
        return [], ["AUDIT_FINDING_VERIFICATION_INVALID:FORMAT"]
    if not isinstance(report, dict):
        return [], ["AUDIT_FINDING_VERIFICATION_INVALID:REPORT_MISSING"]
    tasks = {t.get("id"): t for t in report.get("audit_tasks", []) if isinstance(t, dict)}
    own = inherited(reuse)
    rows, errors, seen = [], [], set()
    for row in data["verifications"]:
        finding = row.get("finding") if isinstance(row, dict) else None
        label = finding if isinstance(finding, str) and FINDING.fullmatch(finding) else "?"
        if (not isinstance(row, dict) or set(row) != ROW_KEYS or label == "?"
                or not isinstance(row["rule_code"], str) or not RULE.fullmatch(row["rule_code"])
                or row["verdict"] not in VERDICTS or row["task"] != "RULE:" + row["rule_code"]
                or not isinstance(row["evidence_refs"], list) or not row["evidence_refs"]
                or any(not isinstance(e, str) or not EVIDENCE.fullmatch(e)
                       for e in row["evidence_refs"])):
            errors.append("AUDIT_FINDING_VERIFICATION_INVALID:ROW:" + label)
            continue
        if finding in seen:
            errors.append("AUDIT_FINDING_VERIFICATION_INVALID:DUPLICATE:" + finding)
            continue
        seen.add(finding)
        if request_number(FINDING.fullmatch(finding).group(1)) >= number:
            errors.append("AUDIT_FINDING_VERIFICATION_INVALID:NOT_EARLIER:" + finding)
            continue
        if own.get(finding) != row["rule_code"]:
            errors.append("AUDIT_FINDING_VERIFICATION_INVALID:NOT_INHERITED:" + finding)
            continue
        problem = _task_backs(tasks.get(row["task"]), row["verdict"], row["evidence_refs"])
        if problem:
            errors.append("AUDIT_FINDING_VERIFICATION_INVALID:" + problem + ":" + finding)
            continue
        rows.append({"finding": finding, "rule_code": row["rule_code"],
                     "verdict": row["verdict"], "verified_by": request})
    return rows, errors


def missing(data, reuse: dict | None) -> list[str]:
    """Inherited findings the file does not answer (informative for the auditor)."""
    answered = set()
    if isinstance(data, dict) and isinstance(data.get("verifications"), list):
        answered = {r.get("finding") for r in data["verifications"] if isinstance(r, dict)}
    return sorted(set(inherited(reuse)) - answered)


def latest(rows: list[dict]) -> dict:
    """{finding: row} keeping the verdict of the newest verifying request."""
    out = {}
    for row in sorted(rows, key=lambda r: request_number(r["verified_by"])):
        out[row["finding"]] = row
    return out
