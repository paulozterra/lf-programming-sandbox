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

CHG-1237: one defect is closed on its own. A rule may still be partly unmet
because of something else (req-1673: the null character was measured as
corrected, but another part of the same rule failed, so the finding stayed
open). With "schema_version": "LF_AUDIT_FINDING_VERIFICATIONS_V2" a CORREGIDO
row whose task is "CUMPLE parcial:" or "INCUMPLE:" carries two more fields:

    "defect_check": {"executed": true, "reproduced": false,
                     "evidence_ref": "pilot/runs/<request>/audit/evidence/<f>.json#/...",
                     "control_ref": "pilot/runs/<request>/audit/evidence/<f>.json#/..."},
    "rest_in": ["F-...", "<req>:F-..."]

* defect_check: the reproducer of that very finding was run again on the new
  code and did not reproduce, with its control. Both files are captures of the
  evidence the row cites.
* rest_in: where what the rule still lacks stays recorded. Each one is a
  CONFIRMED finding of the same rule in this report, or an inherited finding of
  the same rule answered SIGUE_ABIERTO in this file; an INCUMPLE needs a DEFECT
  among them. Every finding of this report the task's reason names for this
  rule must be listed. So closing one defect never hides the rest of its rule:
  those findings stay open in T7 by themselves.

A V1 file is read exactly as before.

`check` is shared by validate_report.py (publication) and T7 (git objects);
an invalid file never closes anything in T7 (it stays open, as before).
"""
from __future__ import annotations

import re

from pilot.config.project_config import storage
from pilot.orchestrator.visual_defects import is_visual

SCHEMA = "LF_AUDIT_FINDING_VERIFICATIONS_V1"
SCHEMA_V2 = "LF_AUDIT_FINDING_VERIFICATIONS_V2"   # CHG-1237
FILE = "finding_verifications.json"
CORRECTED = "CORREGIDO"
STILL_OPEN = "SIGUE_ABIERTO"
VERDICTS = (CORRECTED, STILL_OPEN)
ROW_KEYS = {"finding", "rule_code", "verdict", "task", "evidence_refs"}
OWN_PROOF_KEYS = {"defect_check", "rest_in"}   # CHG-1237, V2 only, both or none
CHECK_KEYS = {"executed", "reproduced", "evidence_ref", "control_ref"}
OWN_FINDING = re.compile(r"F-[A-Z0-9][A-Z0-9_-]{0,127}\Z")
MENTION = re.compile(r"(?<![A-Z0-9_-])F-[A-Z0-9][A-Z0-9_-]{0,127}")
PARTIAL = "CUMPLE parcial:"
UNMET = "INCUMPLE:"
REQUEST = re.compile(r"req-([1-9][0-9]*)\Z")
FINDING = re.compile(r"(req-[1-9][0-9]*):F-[A-Z0-9][A-Z0-9_-]{0,127}\Z")
RULE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,127}\Z")
EVIDENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")


def request_number(request: str) -> int | None:
    match = REQUEST.fullmatch(request) if isinstance(request, str) else None
    return int(match.group(1)) if match else None


def inherited(reuse: dict | None) -> dict:
    """{finding: rule_code} of the open DEFECTs a request's T7 handed to it.
    CHG-1247: not the UX review's, which its next review measures again."""
    policy = (reuse or {}).get("finding_policy") if isinstance(reuse, dict) else None
    rows = policy.get("open_defects", []) if isinstance(policy, dict) else []
    return {d["finding"]: d["rule_code"] for d in rows
            if isinstance(d, dict) and isinstance(d.get("finding"), str)
            and isinstance(d.get("rule_code"), str) and not is_visual(d["finding"])}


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


def _own_proof(row: dict, request: str, report: dict, task: dict | None,
               still_open: dict) -> str | None:
    """CHG-1237: a CORREGIDO of one finding while its rule is not fully met.

    `still_open` is {finding: rule_code} of the rows of this same file answered
    SIGUE_ABIERTO. Returns the problem, or None when the finding closes."""
    problem = _task_backs(task, STILL_OPEN, row["evidence_refs"])
    if problem:
        return problem
    reason = task.get("reason") if isinstance(task.get("reason"), str) else ""
    if task.get("status") != "VERIFIED" or not reason.startswith((PARTIAL, UNMET)):
        return "OWN_PROOF_TASK_NOT_PARTIAL"
    proof, rest = row["defect_check"], row["rest_in"]
    if (not isinstance(proof, dict) or set(proof) != CHECK_KEYS or proof["executed"] is not True
            or proof["reproduced"] is not False):
        return "DEFECT_CHECK_INVALID"
    captures = {e.get("capture_ref") for e in report.get("evidence_catalog") or []
                if isinstance(e, dict) and e.get("id") in row["evidence_refs"]}
    folder = f"{storage()['requests_root'].rstrip('/')}/{request}/audit/evidence/"
    for key in ("evidence_ref", "control_ref"):
        ref = proof[key]
        file, _, pointer = ref.partition("#") if isinstance(ref, str) else ("", "", "")
        if not file.startswith(folder) or ".." in file or not pointer.startswith("/") or file not in captures:
            return "DEFECT_CHECK_EVIDENCE"
    if (not isinstance(rest, list) or not rest or any(not isinstance(r, str) for r in rest)
            or len(set(rest)) != len(rest)):
        return "REST_MISSING"
    own = {f["id"]: f.get("kind") for f in report.get("findings") or []
           if isinstance(f, dict) and isinstance(f.get("id"), str)
           and f.get("status") == "CONFIRMED" and f.get("code") == row["task"]
           and f.get("kind") in ("DEFECT", "GOVERNANCE_GAP")}
    kinds = set()
    for item in rest:
        if OWN_FINDING.fullmatch(item) and item in own:
            kinds.add(own[item])
        elif item != row["finding"] and still_open.get(item) == row["rule_code"]:
            kinds.add("DEFECT")   # only an open DEFECT is inherited
        else:
            return "REST_NOT_OPEN"
    if reason.startswith(UNMET) and "DEFECT" not in kinds:
        return "REST_WITHOUT_DEFECT"
    if (set(MENTION.findall(reason)) & set(own)) - set(rest):
        return "REST_INCOMPLETE"
    return None


def check(data, request: str, report: dict | None, reuse: dict | None) -> tuple[list[dict], list[str]]:
    """(rows, errors) of one request's verifications file.

    `report` is the request's own report.json and `reuse` its
    reuse_assessment.json. Errors are codes `AUDIT_FINDING_VERIFICATION_*`.
    """
    number = request_number(request)
    if (not isinstance(data, dict) or set(data) != {"schema_version", "request", "verifications"}
            or data["schema_version"] not in (SCHEMA, SCHEMA_V2) or data["request"] != request or number is None
            or not isinstance(data["verifications"], list)):
        return [], ["AUDIT_FINDING_VERIFICATION_INVALID:FORMAT"]
    if not isinstance(report, dict):
        return [], ["AUDIT_FINDING_VERIFICATION_INVALID:REPORT_MISSING"]
    tasks = {t.get("id"): t for t in report.get("audit_tasks", []) if isinstance(t, dict)}
    own = inherited(reuse)
    rows, errors, seen = [], [], set()
    own_proof = []   # CHG-1237: checked once every SIGUE_ABIERTO row is known
    v2 = data["schema_version"] == SCHEMA_V2
    for row in data["verifications"]:
        finding = row.get("finding") if isinstance(row, dict) else None
        label = finding if isinstance(finding, str) and FINDING.fullmatch(finding) else "?"
        extra = set(row) - ROW_KEYS if isinstance(row, dict) else set()
        if (not isinstance(row, dict) or not ROW_KEYS <= set(row)
                or extra and (not v2 or extra != OWN_PROOF_KEYS or row["verdict"] != CORRECTED)
                or label == "?"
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
        if extra:
            own_proof.append(row)
            continue
        problem = _task_backs(tasks.get(row["task"]), row["verdict"], row["evidence_refs"])
        if problem:
            errors.append("AUDIT_FINDING_VERIFICATION_INVALID:" + problem + ":" + finding)
            continue
        rows.append({"finding": finding, "rule_code": row["rule_code"],
                     "verdict": row["verdict"], "verified_by": request})
    still_open = {r["finding"]: r["rule_code"] for r in rows if r["verdict"] == STILL_OPEN}
    for row in own_proof:
        problem = _own_proof(row, request, report, tasks.get(row["task"]), still_open)
        if problem:
            errors.append("AUDIT_FINDING_VERIFICATION_INVALID:" + problem + ":" + row["finding"])
            continue
        rows.append({"finding": row["finding"], "rule_code": row["rule_code"],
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
