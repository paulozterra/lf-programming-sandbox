#!/usr/bin/env python3
"""S2 (CHG-0729): actionable signal of the hidden exam and automatic verdict.

S2.A (inside the token-free Worker step, trusted main code only):

* ``HiddenCapture`` wraps ``worker_oracle.run_acceptance_suite`` only during
  the proposal's ``run_verified_worker`` call. It keeps, per result, only
  ``status``, ``reason`` and ``returncode``; stdout and stderr are dropped
  and the original result goes back to the vendor untouched.
* ``functional_obligation`` publishes at most one public obligation, and
  only when every condition of spec S2 v2 §3.4 holds; otherwise
  ``NO_DETERMINADA``. The decision is written to a private file of the
  runner (never uploaded) and never contains the exit code.

S2.B (after the S1 reconciliation, never inside the Worker step):

* ``project`` derives the closed-schema projection ``LF_NATIVE_S2_V1``
  (artifact ``native-s2-signal``) only from the reconciled S1 receipt. A
  provisional receipt or a failed reconciliation is never conclusive.
* ``publish_verdict`` (T22) posts it to the request issue with the marker
  ``LF_S2_VERDICT:<task>:<run_id>:<proposal_sha>:<attempt>``, also for
  uncharged attempts, idempotently, with readback, D22-gated, and accepting
  only markers written by the trusted bot.
* ``recover_sweep`` (CP3.6) republishes from the artifact when T22 did not.
* ``publish_lot_verdicts`` (CP3.6) posts the terminal lot summary
  ``LF_S2_LOT_VERDICT`` to the exam-request before the request is closed.

The signal is informative only: it never changes charging, the S1 verdict,
the attempt history or the integration authority. The visible feedback
bundle V1 is not touched.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parent))
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]
                                / "vendor/programming-agent/src"))

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPO = "paulozterra/lf-programming-sandbox"
SCHEMA = "LF_NATIVE_S2_V1"
HIDDEN_SCHEMA = "LF_NATIVE_S2_HIDDEN_V1"
FILE = "s2-signal.json"
HIDDEN_FILE = "s2-hidden.json"  # private runner directory; never uploaded
ARTIFACT = "native-s2-signal"
NO_DETERMINADA = "NO_DETERMINADA"
MARKER = "LF_S2_VERDICT"
LOT_MARKER = "LF_S2_LOT_VERDICT"
TRUSTED = "github-actions[bot]"
# CP3.6 recovery only looks at runs that can carry the artifact.
SINCE = "2026-12-01T00:00:00Z"
FIELDS = frozenset({
    "schema_version", "task", "run_id", "proposal_sha", "attempt", "charged",
    "defect_type", "route_phase", "control_scope", "control_status",
    "obligation", "receipt_sha256"})
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
REQUEST = re.compile(r"req-[1-9][0-9]*\Z")
MAX_BYTES = 4096
MAX_COMMENT_PAGES = 10


class S2Blocked(ValueError):
    pass


def deny(code: str):
    raise S2Blocked("S2_NO_PUBLICO:" + code)


# ---------------------------------------------------------------------------
# S2.A: capture and functional obligation
# ---------------------------------------------------------------------------
class HiddenCapture:
    """side_effect for patch.object(worker_oracle, "run_acceptance_suite").

    Calls the original exactly once per vendor call and returns its result
    unchanged. Keeps only (status, reason, returncode) of each result."""

    def __init__(self, original):
        self.original = original
        self.calls: list[tuple[tuple, ...]] = []

    def __call__(self, workspace, commands):
        results = self.original(workspace, commands)
        self.calls.append(tuple((getattr(r, "status", None), getattr(r, "reason", None),
                                 getattr(r, "returncode", None)) for r in results))
        return results


def functional_obligation(*, hidden_status, oracle_command_count: int, calls,
                          signal: dict | None, bound: bool, delivered) -> str:
    """One public obligation, only if all §3.4 conditions hold; otherwise
    NO_DETERMINADA. ``delivered(obligation) -> bool`` checks the obligation
    against the lot and the context actually delivered to the constructor."""
    from native_exam_control import SIGNAL_EXIT_MIN, SIGNAL_EXIT_MAX, valid_obligation
    if hidden_status != "FAIL" or oracle_command_count != 1:
        return NO_DETERMINADA
    if not isinstance(signal, dict) or bound is not True:
        return NO_DETERMINADA  # legacy V1 reference, absent or other oracle
    if not isinstance(calls, (list, tuple)) or len(calls) != 1 or len(calls[0]) != 1:
        return NO_DETERMINADA
    status, reason, returncode = calls[0][0]
    if (status != "FAIL" or reason != "EXIT_NONZERO" or type(returncode) is not int
            or not SIGNAL_EXIT_MIN <= returncode <= SIGNAL_EXIT_MAX):
        return NO_DETERMINADA  # timeout, output limit, blocked, exception (1), kill (<0)
    obligation = signal.get(str(returncode))
    if obligation is None or not valid_obligation(obligation):
        return NO_DETERMINADA
    try:
        if delivered(obligation) is not True:
            return NO_DETERMINADA
    except Exception:
        return NO_DETERMINADA
    return obligation


def delivered_checker(control: Path, source: Path, task: str, raw_task: dict):
    """Obligations the constructor was actually given (lot + delivered context)."""
    def requirement_ids() -> set[str]:
        from pilot.config.project_config import storage_path
        from pilot.orchestrator.request_lifecycle import request_for_task
        request = request_for_task(task, root=control)
        lots = json.loads((storage_path("requests_root", root=control) / request
                           / "lots.json").read_text("utf-8"))["lots"]
        scope = sorted(raw_task.get("write_path_patterns") or [])
        rows = [lot for lot in lots if isinstance(lot, dict)
                and sorted(lot.get("write_paths") or []) == scope]
        if len(rows) != 1:
            return set()
        lot = rows[0]
        bound = (lot.get("characterized_requirement_ids") if lot.get("lot_kind") == "CHARACTERIZATION"
                 else lot.get("requirement_ids"))
        return {r for r in bound or [] if isinstance(r, str)}

    def standards() -> set[str]:
        path = f".lf/worker-context/{task}/lf_rules.receipt.json"
        if path not in (raw_task.get("context_path_patterns") or []):
            return set()
        file = Path(source) / path
        if file.is_symlink() or not file.is_file():
            return set()
        receipt = json.loads(file.read_text("utf-8"))
        return {r for r in receipt.get("rule_ids") or [] if isinstance(r, str)}

    def delivered(obligation: str) -> bool:
        if obligation == "REQUEST":
            return True
        if obligation.startswith("CONTRACT:"):
            path = obligation[len("CONTRACT:"):]
            return path in set((raw_task.get("context_path_patterns") or [])
                               + (raw_task.get("write_path_patterns") or []))
        if obligation.startswith("STD-"):
            return obligation in standards()
        if obligation.startswith("REQ-"):
            return obligation in requirement_ids()
        return False
    return delivered


def write_hidden(private: Path, *, task: str, run_id: int, attempt: int,
                 holdout_sha256: str, obligation: str) -> None:
    """Private, never uploaded. Holds the decision only, never the exit code."""
    from programming_agent_runner.hashutil import canonical_json_bytes
    value = {"schema_version": HIDDEN_SCHEMA, "task": task, "run_id": run_id,
             "attempt": attempt, "holdout_sha256": holdout_sha256,
             "obligation": obligation}
    target = Path(private) / HIDDEN_FILE
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(canonical_json_bytes(value) + b"\n")
    os.replace(temporary, target)


def read_hidden(private: Path) -> dict | None:
    from native_exam_control import valid_obligation
    file = Path(private) / HIDDEN_FILE
    try:
        if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_BYTES:
            return None
        value = json.loads(file.read_text("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    if (not isinstance(value, dict)
            or set(value) != {"schema_version", "task", "run_id", "attempt",
                              "holdout_sha256", "obligation"}
            or value["schema_version"] != HIDDEN_SCHEMA
            or not (value["obligation"] == NO_DETERMINADA or valid_obligation(value["obligation"]))):
        return None
    return value


# ---------------------------------------------------------------------------
# S2.B: projection from the reconciled S1 receipt
# ---------------------------------------------------------------------------
def validate_projection(value) -> list[str]:
    from native_exam_control import (PHASES, CONTROL_STATUSES, SCOPES, DEFECTS,
                                     valid_obligation)
    if not isinstance(value, dict) or set(value) != FIELDS:
        return ["S2_FIELDS"]
    problems = []
    if value["schema_version"] != SCHEMA:
        problems.append("S2_SCHEMA")
    if not isinstance(value["task"], str) or not TASK.fullmatch(value["task"]):
        problems.append("S2_TASK")
    if type(value["run_id"]) is not int or value["run_id"] <= 0:
        problems.append("S2_RUN_ID")
    if type(value["attempt"]) is not int or not 1 <= value["attempt"] <= 3:
        problems.append("S2_ATTEMPT")
    if not isinstance(value["proposal_sha"], str) or not SHA40.fullmatch(value["proposal_sha"]):
        problems.append("S2_PROPOSAL_SHA")
    if not isinstance(value["receipt_sha256"], str) or not SHA64.fullmatch(value["receipt_sha256"]):
        problems.append("S2_RECEIPT_SHA256")
    for field, allowed in (("defect_type", DEFECTS), ("route_phase", PHASES),
                           ("control_scope", SCOPES), ("control_status", CONTROL_STATUSES)):
        if not isinstance(value[field], str) or value[field] not in allowed:
            problems.append("S2_" + field.upper())
    if value["charged"] is not None and type(value["charged"]) is not bool:
        problems.append("S2_CHARGED")
    if value["charged"] is None and value["defect_type"] != "INDETERMINADO":
        problems.append("S2_CHARGED")
    obligation = value["obligation"]
    if obligation is not None and obligation != NO_DETERMINADA and not valid_obligation(obligation):
        problems.append("S2_OBLIGATION")
    if valid_obligation(obligation) and not (
            value["route_phase"] == "OCULTO" and value["defect_type"] == "DEFECTO_PROPUESTA"
            and value["control_status"] == "PASS" and value["control_scope"] == "WORKER"):
        problems.append("S2_OBLIGATION_NOT_ACCREDITED")
    if obligation is not None and value["route_phase"] != "OCULTO":
        problems.append("S2_OBLIGATION_OUTSIDE_HIDDEN")
    return problems


def _reconcile_status(public: Path, expected: tuple[str, int, int]) -> str:
    """Re-run the S1 reconciliation on a copy: read-only for the real receipt."""
    import native_control_reconcile as rec
    import native_exam_control as c
    with tempfile.TemporaryDirectory(prefix="lf-s2-reconcile-") as tmp:
        copy = Path(tmp) / "public"
        copy.mkdir()
        for name in (c.RECEIPT_FILE, rec.PROOF, rec.MARKER):
            source = Path(public) / name
            if source.is_symlink():
                return "RECONCILE_EVIDENCE_AMBIGUOUS"
            if source.is_file():
                shutil.copyfile(source, copy / name)
        return rec.reconcile(copy, expected)


def project(public: Path, private: Path, *, task: str, run_id: int, attempt: int,
            proposal_sha: str) -> dict:
    """Write public/s2-signal.json from the reconciled receipt and return it."""
    import native_exam_control as c
    from native_control_reconcile import NOT_YET_DECIDED, expected_identity
    from programming_agent_runner.hashutil import canonical_json_bytes
    expected = expected_identity(task, run_id, attempt)
    if not isinstance(proposal_sha, str) or not SHA40.fullmatch(proposal_sha):
        deny("PROPOSAL_SHA")
    file = Path(public) / c.RECEIPT_FILE
    if file.is_symlink() or not file.is_file():
        deny("RECEIPT_MISSING")
    receipt = json.loads(file.read_text("utf-8"))
    if c.validate_receipt(receipt):
        deny("RECEIPT_INVALID")
    if (receipt["task_id"], receipt["run_id"], receipt["attempt"]) != expected:
        deny("RECEIPT_IDENTITY")
    status = _reconcile_status(Path(public), expected)
    conclusive = (status == "RECONCILE_CONSISTENT"
                  and receipt["control_reason"] not in NOT_YET_DECIDED
                  and receipt["control_reason"] not in c.RECONCILE_REASONS)
    defect = receipt["defect_type"] if conclusive else "INDETERMINADO"
    obligation = None
    if conclusive and receipt["route_phase"] == "OCULTO":
        obligation = NO_DETERMINADA
        accredited = (defect == "DEFECTO_PROPUESTA" and receipt["control_status"] == "PASS"
                      and receipt["control_scope"] == "WORKER")
        hidden = read_hidden(private)
        if (accredited and hidden is not None
                and (hidden["task"], hidden["run_id"], hidden["attempt"]) == expected
                and hidden["holdout_sha256"] == receipt["holdout_sha256"]):
            obligation = hidden["obligation"]
    value = {"schema_version": SCHEMA, "task": task, "run_id": expected[1],
             "proposal_sha": proposal_sha, "attempt": expected[2],
             "charged": receipt["charged"],
             "defect_type": defect, "route_phase": receipt["route_phase"],
             "control_scope": receipt["control_scope"],
             "control_status": receipt["control_status"] if conclusive else "INDETERMINADO",
             "obligation": obligation, "receipt_sha256": receipt["receipt_sha256"]}
    problems = validate_projection(value)
    if problems:
        deny("PROJECTION:" + ",".join(problems))
    target = Path(public) / FILE
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(canonical_json_bytes(value) + b"\n")
    os.replace(temporary, target)
    return value


# ---------------------------------------------------------------------------
# Public text (M1): never more certainty than the evidence gives
# ---------------------------------------------------------------------------
def message(value: dict) -> str:
    defect, phase = value["defect_type"], value["route_phase"]
    gate = phase in ("T7", "T8")
    if defect == "DEFECTO_PROPUESTA":
        text = (f"La propuesta no superó el gate {phase}; la referencia del examinador sí."
                if gate else
                "La propuesta no superó la evaluación; la referencia del examinador sí.")
    elif defect == "DEFECTO_EXAMEN":
        text = (f"La referencia tampoco superó el gate {phase}: el intento no se cobra; "
                "corresponde revisar el gate o el examen." if gate else
                "La referencia tampoco superó el control: el intento no se cobra; "
                "corresponde revisar el examen.")
    elif defect == "DEFECTO_INFRAESTRUCTURA":
        text = "Fallo de infraestructura acreditado durante el control."
    elif defect == "NINGUNO":
        text = "La propuesta superó la evaluación."
    else:
        text = "La evidencia no permite atribuir el defecto."
    obligation = value.get("obligation")
    if obligation not in (None, NO_DETERMINADA):
        text += f"\nObligación incumplida detectada por el examen oculto: `{obligation}`."
    elif obligation == NO_DETERMINADA:
        text += "\nObligación incumplida: NO_DETERMINADA."
    return text


def verdict_marker(task: str, run_id: int, sha: str, attempt: int) -> str:
    if (not TASK.fullmatch(task) or type(run_id) is not int or run_id <= 0
            or not SHA40.fullmatch(sha) or type(attempt) is not int or not 1 <= attempt <= 3):
        deny("MARKER")
    return f"<!-- {MARKER}:{task}:{run_id}:{sha}:{attempt} -->"


def charged_text(value) -> str:
    return {True: "sí", False: "no"}.get(value, "no determinado")


def render_verdict(value: dict) -> str:
    return (verdict_marker(value["task"], value["run_id"], value["proposal_sha"], value["attempt"])
            + "\nDictamen automático de la evaluación (S2).\n\n"
            + "**Tarea:** `" + value["task"] + "`\n"
            + "**Intento:** " + str(value["attempt"]) + "/3\n"
            + "**SHA de propuesta:** `" + value["proposal_sha"] + "`\n"
            + "**Tipo de dictamen:** `" + value["defect_type"] + "`\n"
            + "**Intento cobrado:** " + charged_text(value["charged"]) + "\n\n"
            + message(value))


# ---------------------------------------------------------------------------
# GitHub (T22 publication, CP3.6 recovery and lot summary)
# ---------------------------------------------------------------------------
def comments(run, repo: str, number: int) -> list[dict]:
    rows = []
    for page in range(1, MAX_COMMENT_PAGES + 1):
        raw = run("gh", "api", f"repos/{repo}/issues/{number}/comments?per_page=100&page={page}")
        try:
            batch = json.loads(raw)
        except ValueError:
            deny("COMMENTS_JSON")
        if not isinstance(batch, list):
            deny("COMMENTS_SHAPE")
        rows.extend(c for c in batch if isinstance(c, dict))
        if len(batch) < 100:
            return rows
    deny("COMMENTS_TOO_MANY")


def trusted_with(rows: list[dict], needle: str) -> list[dict]:
    return sorted((c for c in rows
                   if (c.get("user") or {}).get("login") == TRUSTED
                   and needle in str(c.get("body") or "")
                   and type(c.get("id")) is int),
                  key=lambda c: c["id"])


def _open_or_reason(request: str, api, root: Path) -> str | None:
    from pilot.orchestrator.request_lifecycle import (request_state, OPEN, RequestStateError,
                                                      inactive_reason)
    try:
        state = request_state(request, api, root=root)
    except RequestStateError as exc:
        raise S2Blocked("REQUEST_STATE_UNRESOLVED:" + getattr(exc, "cause", "OTHER")) from exc
    return None if state == OPEN else inactive_reason(state)


def _post_once(run, api, repo: str, root: Path, request: str, number: int,
               key: str, body: str) -> str:
    """Idempotent post with readback. Only trusted-bot markers count; a
    duplicate left by a race is removed (oldest kept)."""
    if trusted_with(comments(run, repo, number), key):
        return "ALREADY_PUBLISHED"
    inactive = _open_or_reason(request, api, root)
    if inactive is not None:
        return inactive
    run("gh", "issue", "comment", str(number), "--repo", repo, "--body", body)
    found = trusted_with(comments(run, repo, number), key)
    if not found:
        deny("READBACK_MISSING")
    for duplicate in found[1:]:
        run("gh", "api", "-X", "DELETE", f"repos/{repo}/issues/comments/{duplicate['id']}")
    return "PUBLISHED" if len(found) == 1 else "PUBLISHED_DEDUPED"


def publish_verdict(run, api, repo: str, root: Path, value: dict) -> str:
    """T22: post the S2 projection on the request issue (also uncharged runs)."""
    from native_feedback_delivery import issue_for_task, FeedbackBlocked
    problems = validate_projection(value)
    if problems:
        deny("PROJECTION:" + ",".join(problems))
    try:
        number = issue_for_task(root, value["task"])
    except FeedbackBlocked:
        deny("ISSUE_FOR_TASK")
    inactive = _open_or_reason(f"req-{number}", api, root)
    if inactive is not None:
        return inactive
    issue = api(f"issues/{number}")
    if (not isinstance(issue, dict) or issue.get("number") != number
            or issue.get("pull_request") or issue.get("state") != "open"):
        deny("ISSUE")
    key = verdict_marker(value["task"], value["run_id"], value["proposal_sha"], value["attempt"])
    return "S2_VERDICT_" + _post_once(run, api, repo, root, f"req-{number}", number,
                                      key, render_verdict(value))


def _artifact_present(api, run_id: int) -> bool:
    obj = api(f"actions/runs/{run_id}/artifacts?per_page=100")
    rows = obj.get("artifacts") if isinstance(obj, dict) else None
    if not isinstance(rows, list) or len(rows) >= 100:
        deny("ARTIFACTS")
    found = [a for a in rows if isinstance(a, dict) and a.get("name") == ARTIFACT]
    return (len(found) == 1 and found[0].get("expired") is not True
            and (found[0].get("workflow_run") or {}).get("id", run_id) == run_id)


def recover_one(run, api, repo: str, root: Path, item: dict, cache: dict) -> str:
    from native_feedback_delivery import _run_identity, issue_for_task, FeedbackBlocked
    identity = _run_identity(item, repo)
    if identity is None:
        return "S2_RUN_NOT_ELIGIBLE"
    if not isinstance(item.get("created_at"), str) or item["created_at"] < SINCE:
        return "S2_RUN_BEFORE_S2"
    task, sha = identity
    run_id = item["id"]
    try:
        number = issue_for_task(root, task)
    except FeedbackBlocked:
        return "S2_NO_SOURCE_ISSUE"
    if number not in cache:
        cache[number] = comments(run, repo, number)
    if trusted_with(cache[number], f"{MARKER}:{task}:{run_id}:{sha}:"):
        return "S2_VERDICT_ALREADY_PUBLISHED"
    if not _artifact_present(api, run_id):
        return "S2_NO_ARTIFACT"
    with tempfile.TemporaryDirectory(prefix="lf-s2-") as directory:
        run("gh", "run", "download", str(run_id), "--repo", repo,
            "--name", ARTIFACT, "--dir", directory)
        file = Path(directory) / FILE
        if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_BYTES:
            deny("ARTIFACT_FILE")
        try:
            value = json.loads(file.read_text("utf-8"))
        except (ValueError, UnicodeError):
            deny("ARTIFACT_JSON")
    if validate_projection(value):
        deny("ARTIFACT_SCHEMA")
    if (value["task"], value["run_id"], value["proposal_sha"]) != (task, run_id, sha):
        deny("ARTIFACT_IDENTITY")
    status = publish_verdict(run, api, repo, root, value)
    cache.pop(number, None)
    return status


def recover_sweep(run, api, repo: str, root: Path, *, history: dict | None = None) -> list[dict]:
    """CP3.6: publish missing S2 verdicts from completed runs' artifacts.
    Each run is isolated: one unsafe artifact never blocks the others.
    ``history``: the Worker run listing already read by T22 in this sweep."""
    response = (history if history is not None
                else api("actions/workflows/worker-native.yml/runs?per_page=100"))
    rows = response.get("workflow_runs") if isinstance(response, dict) else None
    if not isinstance(rows, list) or len(rows) > 100:
        return [{"status": "S2_HISTORY_INCOMPLETE"}]
    outcomes, cache = [], {}
    for item in rows:
        if not isinstance(item, dict) or item.get("status") != "completed":
            continue
        if not isinstance(item.get("created_at"), str) or item["created_at"] < SINCE:
            continue
        try:
            status = recover_one(run, api, repo, root, item, cache)
        except S2Blocked as exc:
            status = str(exc)
        if status not in ("S2_RUN_NOT_ELIGIBLE", "S2_RUN_BEFORE_S2"):
            outcomes.append({"status": status, "run_id": item.get("id")})
    return outcomes


# --- CP3.6 terminal lot summary on the exam-request -------------------------
VERDICT_LINE = re.compile(
    MARKER + r":([a-z][a-z0-9_-]{0,31}):([1-9][0-9]*):([0-9a-f]{40}):([1-3]) -->")
DEFECT_LINE = re.compile(r"\*\*Tipo de dictamen:\*\* `([A-Z_]+)`")
CHARGED_LINE = re.compile(r"\*\*Intento cobrado:\*\* (sí|no|no determinado)")
EVIDENCE = re.compile(r"(?:INTEGRADO-[0-9a-f]{40}|AGOTADO)\Z")


def exam_convention_v2(root: Path, request: str, task: str) -> bool:
    """Local, cheap gate: only exams published with the S2 convention."""
    from pilot.config.project_config import storage_path
    try:
        meta = storage_path("requests_root", root=root) / request / "claude_meta" / (task + ".json")
        if meta.is_symlink() or not meta.is_file():
            return False
        return json.loads(meta.read_text("utf-8")).get("exam_convention") == "LF_S2_V2"
    except (OSError, ValueError, AttributeError):
        return False


def attempt_verdicts(rows: list[dict], task: str) -> list[dict]:
    from native_exam_control import DEFECTS
    seen = {}
    for c in trusted_with(rows, f"{MARKER}:{task}:"):
        body = str(c.get("body"))
        match, defect, charged = (VERDICT_LINE.search(body), DEFECT_LINE.search(body),
                                  CHARGED_LINE.search(body))
        if not match or match.group(1) != task or not defect or defect.group(1) not in DEFECTS:
            continue
        run_id = int(match.group(2))
        seen.setdefault(run_id, {"run_id": run_id, "attempt": int(match.group(4)),
                                 "defect_type": defect.group(1),
                                 "charged": charged.group(1) if charged else "no determinado"})
    return sorted(seen.values(), key=lambda row: row["run_id"])


def render_lot(task: str, evidence: str, verdicts: list[dict]) -> str:
    result = ("integrado en main (`" + evidence.split("-", 1)[1] + "`)"
              if evidence.startswith("INTEGRADO-") else "intentos agotados")
    lines = [f"<!-- {LOT_MARKER}:{task}:{evidence} -->",
             "Resumen terminal del lote (S2). Solo dictámenes; sin contenido del examen.", "",
             "**Tarea:** `" + task + "`", "**Resultado:** " + result, ""]
    for row in verdicts:
        lines.append(f"- Intento {row['attempt']} (run {row['run_id']}): `{row['defect_type']}`"
                     f", cobrado: {row['charged']}")
    if any(row["defect_type"] == "DEFECTO_EXAMEN" for row in verdicts):
        lines += ["", "Al menos un dictamen fue DEFECTO_EXAMEN: corresponde revisar el examen."]
    return "\n".join(lines)


def publish_lot_verdicts(run, api, repo: str, root: Path, request: str,
                         items: list[tuple[str, str]], resolve_exam_issue) -> list[dict]:
    """``items``: (task, terminal evidence). Publishes before the request is
    closed (D22: nothing once it is not OPEN). Only S2-convention tasks."""
    items = [(t, e) for t, e in items
             if isinstance(t, str) and TASK.fullmatch(t) and isinstance(e, str)
             and EVIDENCE.fullmatch(e) and exam_convention_v2(root, request, t)]
    if not items:
        return []
    if not REQUEST.fullmatch(request):
        deny("REQUEST")
    inactive = _open_or_reason(request, api, root)
    if inactive is not None:
        return [{"request": request, "status": "S2_LOT_" + inactive}]
    request_rows = comments(run, repo, int(request[4:]))
    outcomes = []
    for task, evidence in sorted(set(items)):
        verdicts = attempt_verdicts(request_rows, task)
        if not verdicts:
            outcomes.append({"request": request, "task": task, "status": "S2_LOT_NO_VERDICTS"})
            continue
        number = resolve_exam_issue(task)
        if type(number) is not int or number <= 0:
            outcomes.append({"request": request, "task": task,
                             "status": "S2_LOT_EXAM_REQUEST_UNRESOLVED"})
            continue
        key = f"<!-- {LOT_MARKER}:{task}:{evidence} -->"
        status = _post_once(run, api, repo, root, request, number, key,
                            render_lot(task, evidence, verdicts))
        outcomes.append({"request": request, "task": task, "exam_issue": number,
                         "status": "S2_LOT_VERDICT_" + status})
    return outcomes


# ---------------------------------------------------------------------------
# CLI (workflow steps)
# ---------------------------------------------------------------------------
def _subprocess(*args: str) -> str:
    result = subprocess.run(args, text=True, capture_output=True, timeout=90)
    if result.returncode:
        deny("GITHUB_UNAVAILABLE")
    return result.stdout.strip()


def _lifecycle_api(route: str):
    from pilot.orchestrator.request_lifecycle import github_issue_api
    return github_issue_api(route)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("project", "publish"))
    parser.add_argument("--control", type=Path)
    parser.add_argument("--public", type=Path, required=True)
    parser.add_argument("--private", type=Path)
    parser.add_argument("--task", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--attempt", default="")
    parser.add_argument("--sha", required=True)
    args = parser.parse_args(argv)
    try:
        if args.phase == "project":
            if (any(os.environ.get(k) for k in ("GH_TOKEN", "GITHUB_TOKEN"))
                    or args.private is None):
                deny("PROJECT_ENVIRONMENT")
            from native_control_reconcile import expected_identity
            task, run_id, attempt = expected_identity(args.task, args.run_id, args.attempt)
            value = project(args.public, args.private, task=task, run_id=run_id,
                            attempt=attempt, proposal_sha=args.sha)
            print("S2_PROJECTED:" + value["defect_type"])
            return 0
        if (not os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_REPOSITORY") != REPO
                or os.environ.get("GITHUB_RUN_ID") != str(args.run_id) or args.control is None):
            deny("PUBLISH_ENVIRONMENT")
        file = args.public / FILE
        if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_BYTES:
            print("S2_NO_PROJECTION")
            return 0
        value = json.loads(file.read_text("utf-8"))
        if (value.get("task"), str(value.get("run_id")), value.get("proposal_sha")) != (
                args.task, str(args.run_id), args.sha):
            deny("PUBLISH_IDENTITY")
        print(publish_verdict(_subprocess, _lifecycle_api, REPO, args.control, value))
        return 0
    except Exception as exc:  # never print content
        code = str(exc) if isinstance(exc, S2Blocked) else "S2_ERROR:" + type(exc).__name__
        print(code.split("\n", 1)[0][:200])
        if args.phase == "project":
            for name in (FILE, FILE + ".tmp"):
                try:
                    (args.public / name).unlink(missing_ok=True)
                except OSError:
                    pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
