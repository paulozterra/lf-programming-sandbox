"""CHG-1238: the audit defects a request inherited, one by one.

T7 already hands the open DEFECTs of earlier audits to a request
(reuse_assessment.json finding_policy.open_defects), but only as identifiers:
req-1673 inherited 8 and its lots read "req-1571:F-..." without what happens,
what is expected or how the auditor measured it. This module is the one place
that answers, for a NEW request:

* policy: whether the request was planned with this treatment and its mode
  (``inherited_defects`` in its receipt). T7 writes it only when the request
  has inherited audit defects; a receipt without it is replayed as it was.
* for_lot: which inherited defects belong to a lot (its area, its rule and
  the defect's file among the files the lot writes).
* outside_scope (CHG-1241): the files a proposed correction needs and its lot
  may not write, once the plan is final. Only reported, in both modes.
* correction_files (CHG-1328): the files the auditor proposed to change, which
  reuse_assessment opens only when the registry attributes them to that rule.
* detail: the auditor's own text of a defect. The report is identified by the
  git blob the policy recorded, so the same receipt always gives the same text.

SHADOW reports only. ENFORCED is written by no request until the owner changes
inherited_defects_v1.json. Rollback debts (rollback-debt:F-...) come from the
CI cycle, not from an audit, and are left out. No GitHub call, no exam read.

CHG-1247: the defects of the UX review (visual_defects) come the same way. Their
text reaches the lot; ``examinable`` leaves them out of the exam and the closure.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import subprocess

from pilot.orchestrator import visual_defects

CONFIG = Path(__file__).with_name("inherited_defects_v1.json")
CONFIG_VERSION = "SBX_INHERITED_DEFECTS_STAGE_V1"
VERSION = "SBX_INHERITED_DEFECTS_V1"
KEY = "inherited_defects"
SHADOW, ENFORCED = "SHADOW", "ENFORCED"
MODES = (SHADOW, ENFORCED)
AUDIT_FINDING = re.compile(r"(req-[1-9][0-9]*):(F-[A-Z0-9][A-Z0-9_-]{0,127})\Z")
AREA_SUFFIX = re.compile(r"-(BACKEND|FRONTEND|DATA|CONTRATO|INFRA)\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")


class InheritedDefectsInvalid(ValueError):
    pass


def mode(path: Path | None = None) -> tuple[str, str | None]:
    """(mode, problem). An unreadable or invalid config only reports."""
    try:
        data = json.loads(Path(path or CONFIG).read_text("utf-8"))
    except (OSError, ValueError):
        return SHADOW, "CONFIG_ILEGIBLE"
    if (not isinstance(data, dict) or data.get("schema_version") != CONFIG_VERSION
            or data.get("mode") not in MODES):
        return SHADOW, "CONFIG_INVALIDA"
    return data["mode"], None


def policy_valid(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"version", "mode"}
            and value["version"] == VERSION and value["mode"] in MODES)


def audit_defects(finding_policy) -> list[dict]:
    """The inherited DEFECTs that come from an audit, as T7 recorded them."""
    rows = finding_policy.get("open_defects", []) if isinstance(finding_policy, dict) else []
    return [d for d in rows if isinstance(d, dict) and AUDIT_FINDING.fullmatch(str(d.get("finding")))]


def examinable(rows) -> list[dict]:
    """CHG-1247: without the UX review's: its next review measures them, not an exam."""
    return [d for d in rows if not visual_defects.is_visual(d["finding"])]


def new_policy(finding_policy) -> dict | None:
    """What a new request records: None when it inherited no audit defect."""
    return {"version": VERSION, "mode": mode()[0]} if audit_defects(finding_policy) else None


def of_receipt(reuse) -> dict | None:
    """The policy a receipt recorded; None for a receipt without it."""
    value = reuse.get(KEY) if isinstance(reuse, dict) else None
    if value is None:
        return None
    if not policy_valid(value):
        raise InheritedDefectsInvalid("DEFECTOS_HEREDADOS_POLITICA_INVALIDA")
    return dict(value)


def rule_of(requirement_id) -> str | None:
    if not isinstance(requirement_id, str) or not requirement_id.startswith("REQ-"):
        return None
    return requirement_id[4:]


def for_lot(reuse, *, area: str, requirement_ids, write_paths) -> list[dict]:
    """The inherited audit defects a lot must correct ([] without the policy)."""
    if of_receipt(reuse) is None:
        return []
    rules = set()
    for rid in requirement_ids or []:
        code = rule_of(rid)
        if code:
            rules |= {code, AREA_SUFFIX.sub("", code)}
    writes = set(write_paths or [])
    return [d for d in audit_defects(reuse.get("finding_policy"))
            if d.get("area") == area and d.get("rule_code") in rules and d.get("file") in writes]


def _report(root: Path, path: str, blob: str) -> dict:
    """The audit report the policy recorded, by its git blob."""
    if not isinstance(blob, str) or not SHA40.fullmatch(blob) or ".." in Path(path).parts:
        raise InheritedDefectsInvalid("DEFECTOS_HEREDADOS_INFORME_INVALIDO")
    file = Path(root) / path
    raw = file.read_bytes() if file.is_file() and not file.is_symlink() else None
    if raw is None or hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() != blob:
        # The report changed or is not in this tree: the recorded one, from git.
        shown = subprocess.run(["git", "-C", str(root), "cat-file", "blob", blob],
                               capture_output=True, timeout=60)
        if shown.returncode:
            raise InheritedDefectsInvalid("DEFECTOS_HEREDADOS_INFORME_AUSENTE")
        raw = shown.stdout
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        raise InheritedDefectsInvalid("DEFECTOS_HEREDADOS_INFORME_INVALIDO")
    return data


def _text(value) -> str | None:
    return " ".join(value.split()) if isinstance(value, str) and value.strip() else None


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


def detail(root: Path, reuse, defect: dict) -> dict:
    """What the auditor wrote of one defect: what happens, what is expected,
    the proposed correction and how it was measured. Copied, never invented."""
    request, own = AUDIT_FINDING.fullmatch(defect["finding"]).groups()
    reports = _dict(_dict(_dict(reuse).get("finding_policy")).get("reports"))
    path = next((p for p in reports if (p == visual_defects.record_path(request)
                 if visual_defects.is_visual(defect["finding"])
                 else p.endswith(f"/{request}/audit/report.json"))), None)
    if path is None:
        raise InheritedDefectsInvalid("DEFECTOS_HEREDADOS_INFORME_AUSENTE")
    row = next((f for f in _report(Path(root), path, reports[path])["findings"]
                if isinstance(f, dict) and f.get("id") == own), None)
    if row is None:
        raise InheritedDefectsInvalid("DEFECTOS_HEREDADOS_HALLAZGO_AUSENTE:" + defect["finding"])
    location, expected = _dict(row.get("location")), _dict(row.get("expected"))
    correction = _dict(row.get("correction"))
    return {"finding": defect["finding"], "rule_code": defect["rule_code"], "file": defect["file"],
            "report": path,
            "location": {k: location.get(k) for k in ("function", "start_line", "end_line", "commit")},
            "defect": _text(row.get("defect")), "root_cause": _text(row.get("root_cause")),
            "expected": _text(expected.get("behavior")),
            "contract_refs": _list(expected.get("contract_refs")),
            "proposed_correction": _text(correction.get("code")),
            "proposed_files": _list(correction.get("targets")),
            "auditor_test": {
                "shows_the_defect": _text(_dict(row.get("positive_test")).get("description")),
                "control": _text(_dict(row.get("negative_test")).get("description"))}}


def _writable(path: str, writes) -> bool:
    """A proposed file the lot writes, or a folder where it writes one."""
    return path in writes or any(w.startswith(path.rstrip("/") + "/") for w in writes)


def lot_details(root: Path, reuse, *, area: str, requirement_ids, write_paths) -> list[dict]:
    """The defects of a lot with their text, and the files the auditor proposed
    to change that this lot may not write."""
    writes = set(write_paths or [])
    out = []
    for defect in for_lot(reuse, area=area, requirement_ids=requirement_ids, write_paths=write_paths):
        row = detail(root, reuse, defect)
        row["proposed_files_outside_the_lot"] = [p for p in row["proposed_files"] if not _writable(p, writes)]
        out.append(row)
    return out


def correction_files(root: Path, finding_policy) -> dict[str, list[str]]:
    """CHG-1328: the files each inherited audit defect's proposed correction
    changes, by finding. Read by the blob the policy recorded, so a replay gets
    the same. A report that cannot be read opens nothing (outside_scope says so)."""
    out = {}
    for defect in audit_defects(finding_policy):
        try:
            out[defect["finding"]] = detail(root, {"finding_policy": finding_policy}, defect)["proposed_files"]
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            continue
    return out


def outside_scope(root: Path, reuse, lots) -> list[dict]:
    """CHG-1241: the inherited defects whose proposed correction needs a file
    that no lot correcting them may write. Each file names the other lots of
    the plan that write it ([] = none does). Nothing is opened here: what
    the registry allows was opened before, in the receipt (CHG-1328). A report that cannot be read gives ``problem`` and no files."""
    lots = [lot for lot in lots or [] if isinstance(lot, dict)]
    found: dict[tuple[str, str], dict] = {}
    for lot in lots:
        if lot.get("lot_kind"):   # a characterization lot corrects nothing
            continue
        for defect in for_lot(reuse, area=lot.get("area"), requirement_ids=lot.get("requirement_ids"),
                              write_paths=lot.get("write_paths")):
            found.setdefault((defect["finding"], defect["rule_code"]),
                             {"defect": defect, "lots": []})["lots"].append(lot)
    out = []
    for (finding, rule), entry in sorted(found.items()):
        own = [lot["id"] for lot in entry["lots"]]
        row = {"finding": finding, "rule_code": rule, "area": entry["defect"]["area"], "lots": own, "files": []}
        try:
            proposed = detail(root, reuse, entry["defect"])["proposed_files"]
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            out.append({**row, "problem": str(exc) if isinstance(exc, InheritedDefectsInvalid)
                        else type(exc).__name__})
            continue
        writes = {p for lot in entry["lots"] for p in lot.get("write_paths") or []}
        for path in dict.fromkeys(proposed):
            if not _writable(path, writes):
                row["files"].append({"path": path, "other_lots": [
                    lot["id"] for lot in lots
                    if lot["id"] not in own and _writable(path, lot.get("write_paths") or [])]})
        if row["files"]:
            out.append(row)
    return out
