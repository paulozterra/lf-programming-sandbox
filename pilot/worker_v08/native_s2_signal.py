#!/usr/bin/env python3
"""S2 (CHG-0729): actionable signal of the hidden exam and automatic verdict.

S2.A (inside the token-free Worker step, trusted main code only):

* ``HiddenCapture`` wraps ``worker_oracle.run_acceptance_suite`` only during
  the proposal's ``run_verified_worker`` call. It keeps, per result, only
  ``status``, ``reason`` and ``returncode``; stdout and stderr are dropped
  and the original result goes back to the vendor untouched.
* R1 B1: ``prepare`` runs BEFORE any candidate code. It loads the private
  map, checks it against the commitment carried by the pinned oracle (B4),
  resolves which obligations were delivered to the constructor and takes a
  process census; all of it stays in memory. ``finalize`` runs after the
  proposal AND the reference control: the decision is computed in memory
  and written only if no process born during those runs survives. Any
  previous decision is removed when execute starts and on every error.
* ``functional_obligation`` publishes at most one public obligation, only
  when every condition of spec S2 v2 §3.4 holds; otherwise NO_DETERMINADA.
* CHG-1034 (owner, 18/12/2026): with an ``lf_case`` oracle (exam convention
  v2, CHG-1034) ``additional_obligations`` adds every OTHER obligation the
  exam found failed in the same run (``other_obligations``), each one under
  the same conditions as the first and re-validated in the projection; any
  doubt about any of them withholds everything (NO_DETERMINADA). An oracle
  without cases, a lost marker or an earlier verdict: exactly as before.

S2.B (after the S1 reconciliation, never inside the Worker step):

* ``project`` derives the closed-schema projection ``LF_NATIVE_S2_V1``
  (artifact ``native-s2-signal``) only from the reconciled S1 receipt. A
  provisional receipt or an inconclusive reconciliation is never
  conclusive, and then ``charged`` is not determined either (R1 M1). The
  obligation is re-validated against the delivered context, bound to the
  exact S1 receipt, and published only under the owner policy below.
* ``publish_verdict`` (T22) and ``recover_sweep`` (CP3.6): canonical
  comments only (R1 B3): exact marker on the first line, a closed data line,
  and a body that re-renders byte for byte. Identical duplicates are
  reconciled, different ones are a CONFLICT (nothing is deleted), and D22 is
  checked before every write (R1 M5). Recovery binds the artifact to the S1
  receipt of the same run and to its producer step (R1 M2).
* ``publish_lot_verdicts`` (CP3.6): terminal lot summary on the exam-request
  by outcome (INTEGRADO, AGOTADO, FORMATO), with COMPLETO/PARCIAL and a later
  in-place reconciliation of a partial summary (R1 B6).

OWNER POLICY (R1 B1, decision of 01/12 09:18 Lima, option a). Candidate code
runs in the Worker job as the runner user, with sudo and without a sandbox:
in the worst case it can fake its own hint. The owner accepts that residual
for V2 (pre-existing, shared with S1 and T22; the hint is informative only).
``FUNCTIONAL_OBLIGATION_POLICY`` is therefore ENABLED as an owner governance
exception, valid for V2 only: B1 is an ACCEPTED, NOT CLOSED security debt.
The R1 controls yield NO_DETERMINADA on every DETECTED doubt; they are not a
boundary against an adversarial candidate. Hardening (b) is pending.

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
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# CHG-1209 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
REPO = route_identity.ROUTE_REPO
SCHEMA = "LF_NATIVE_S2_V1"
HIDDEN_SCHEMA = "LF_NATIVE_S2_HIDDEN_V2"
LOT_SCHEMA = "LF_S2_LOT_V1"
FILE = "s2-signal.json"
HIDDEN_FILE = "s2-hidden.json"  # private runner directory; never uploaded
ARTIFACT = "native-s2-signal"
RECEIPT_ARTIFACT = "native-exam-control"
NO_DETERMINADA = "NO_DETERMINADA"
FAILS_INVALID = "LF_S2_FAILS_INVALID"
MARKER = "LF_S2_VERDICT"
DATA = "LF_S2_DATA"
LOT_MARKER = "LF_S2_LOT_VERDICT"
TRUSTED = route_identity.ACTIONS_BOT
# Owner decision 01/12 (option a): residual accepted for V2 (module docstring).
# Any other value withholds the obligation (NO_DETERMINADA).
FUNCTIONAL_OBLIGATION_POLICY = "ENABLED"
# CP3.6 recovery only looks at runs that can carry the artifact.
SINCE = "2026-12-01T00:00:00Z"
FIELDS = frozenset({
    "schema_version", "task", "run_id", "proposal_sha", "attempt", "charged",
    "defect_type", "route_phase", "control_scope", "control_status",
    "obligation", "receipt_sha256"})
# CHG-1028: who wrote the attempt. Absent means GPT_NATIVE, as in every verdict
# before it, so a GPT verdict stays byte for byte; present only for Claude.
AUTHOR_FIELD = "author"
NON_DEFAULT_AUTHORS = frozenset({"CLAUDE_NATIVE"})
AUTHOR_FILE = "attempt-author.json"
# CHG-1034: the other failed obligations of the same run. Absent when there are
# none, so every verdict without them stays byte for byte.
OTHERS_FIELD = "other_obligations"
OPTIONAL_FIELDS = frozenset({AUTHOR_FIELD, OTHERS_FIELD})
MAX_OTHERS = 61
HIDDEN_FIELDS = frozenset({"schema_version", "task", "run_id", "attempt", "holdout_sha256",
                           "receipt_sha256", "integrity", "obligation"})
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
REQUEST = re.compile(r"req-[1-9][0-9]*\Z")
MAX_BYTES = 4096
MAX_COMMENT_PAGES = 10
PRODUCER_STEPS = ("Reconcile control receipt with attempt evidence (S1)",
                  "Project S2 verdict from the reconciled control receipt (S2)",
                  "Upload S2 verdict projection (S2)")
_PF_KTHREAD = 0x00200000


class S2Blocked(ValueError):
    pass


def deny(code: str):
    raise S2Blocked("S2_NO_PUBLICO:" + code)


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


# ---------------------------------------------------------------------------
# S2.A: capture, process census and the private decision
# ---------------------------------------------------------------------------
class HiddenCapture:
    """side_effect for patch.object(worker_oracle, "run_acceptance_suite").

    Calls the original exactly once per vendor call and returns its result
    unchanged. Keeps only (status, reason, returncode) of each result."""

    def __init__(self, original):
        self.original = original
        self.calls: list[tuple[tuple, ...]] = []
        # CHG-1034: per result, only the parsed LF_S2_FAILS codes (integers),
        # None or FAILS_INVALID; never the text.
        self.fails: list[tuple] = []

    def __call__(self, workspace, commands):
        results = self.original(workspace, commands)
        self.calls.append(tuple((getattr(r, "status", None), getattr(r, "reason", None),
                                 getattr(r, "returncode", None)) for r in results))
        self.fails.append(tuple(_parse_fails(getattr(r, "stderr", None)) for r in results))
        return results


def _parse_fails(stderr):
    try:
        from pilot.orchestrator.exam_convention_v2 import parse_fails
        return parse_fails(stderr)
    except Exception:
        return FAILS_INVALID


def census() -> dict[int, tuple]:
    """pid -> (start time, ppid, uid, state) of every user-space process."""
    table = {}
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            raw = (entry / "stat").read_text()
            fields = raw[raw.rindex(")") + 2:].split()
            if int(fields[6]) & _PF_KTHREAD:
                continue
            uid = next(int(line.split()[1]) for line in (entry / "status").read_text().splitlines()
                       if line.startswith("Uid:"))
            table[int(entry.name)] = (int(fields[19]), int(fields[1]), uid, fields[0])
        except (OSError, ValueError, IndexError, StopIteration):
            continue
    return table


def survivors(before: dict, after: dict, *, own_pid: int | None = None) -> list[int]:
    """Processes born during the window that are still alive. Excluded:
    zombies, this process, and workers spawned by a pre-existing daemon of
    another user (other than init), e.g. database background workers. A
    process re-parented to init or spawned by it counts (fail-safe)."""
    own_pid = os.getpid() if own_pid is None else own_pid
    own_uid = os.getuid()
    found = []
    for pid, (start, ppid, uid, state) in after.items():
        if pid == own_pid or state == "Z":
            continue
        if pid in before and before[pid][0] == start:
            continue
        parent = before.get(ppid)
        if ppid != 1 and parent is not None and parent[2] != own_uid and uid == parent[2]:
            continue
        found.append(pid)
    return sorted(found)


def functional_obligation(*, hidden_status, oracle_command_count: int, calls,
                          signal: dict | None, bound: bool, delivered) -> str:
    """One public obligation, only if all §3.4 conditions hold; otherwise
    NO_DETERMINADA. ``delivered(obligation) -> bool`` checks the obligation
    against the lot and the context actually delivered to the constructor."""
    from native_exam_control import SIGNAL_EXIT_MIN, SIGNAL_EXIT_MAX, valid_obligation
    if hidden_status != "FAIL" or oracle_command_count != 1:
        return NO_DETERMINADA
    if not isinstance(signal, dict) or bound is not True:
        return NO_DETERMINADA  # legacy V1 reference, absent, other oracle or unbound map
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


def additional_obligations(*, primary: str, cases: bool, calls, fails, signal: dict | None,
                           delivered) -> tuple[str, ...] | None:
    """CHG-1034: the OTHER obligations an lf_case oracle found failed in the
    same run, sorted; () when there are none to add (no cases, no marker,
    first obligation not accredited); None for any doubt, which withholds the
    whole decision. Each one passes the conditions of the first: its code is
    in the pinned map, it is a valid public obligation and it was delivered.
    A code mapped to null (env:) is not an obligation and is skipped."""
    from native_exam_control import valid_obligation
    if primary == NO_DETERMINADA or cases is not True or fails is None:
        return ()
    if (not isinstance(fails, (list, tuple)) or len(fails) != 1
            or not isinstance(fails[0], (list, tuple)) or len(fails[0]) != 1):
        return None
    marker = fails[0][0]
    if marker is None:
        return ()          # marker lost (or no failure in a case): the first one only
    if not isinstance(marker, tuple) or not marker or not isinstance(signal, dict):
        return None
    if marker[0] != calls[0][0][2]:
        return None        # the list must start with the exit code itself
    others = set()
    for code in marker[1:]:
        if type(code) is not int or str(code) not in signal:
            return None
        obligation = signal[str(code)]
        if obligation is None:
            continue
        if not valid_obligation(obligation):
            return None
        try:
            if delivered(obligation) is not True:
                return None
        except Exception:
            return None
        others.add(obligation)
    others.discard(primary)
    if len(others) > MAX_OTHERS:
        return None
    return tuple(sorted(others))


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
        if len(rows) > 1:
            # CHG-1047: the parts of a split lot share its write paths.
            from pilot.orchestrator.lot_split import narrow
            rows = narrow(control, request, task, rows)
        if len(rows) != 1:
            return set()
        lot = rows[0]
        import exam_rule_coverage as erc
        bound = erc.lot_rules(lot)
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


def discard_hidden(private: Path) -> None:
    """No previous or partial decision may ever reach the projection."""
    for name in (HIDDEN_FILE, HIDDEN_FILE + ".tmp"):
        target = Path(private) / name
        try:
            if target.is_symlink() or target.exists():
                target.unlink()
        except OSError:
            pass
    for name in (HIDDEN_FILE, HIDDEN_FILE + ".tmp"):
        if (Path(private) / name).exists() or (Path(private) / name).is_symlink():
            raise S2Blocked("S2_HIDDEN_NOT_DISCARDED")


def discard_hidden_quietly(private: Path) -> bool:
    """Same, for the route: S2 is informative and never fails the Worker."""
    try:
        discard_hidden(private)
        return True
    except Exception:
        return False


def prepare(*, control: Path, source: Path, private: Path, task: str, expected_sha: str,
            raw_task: dict, oracle) -> dict:
    """B1: everything the decision needs, taken BEFORE candidate code runs and
    kept in memory: the private map (only if V2, bound to this oracle and to
    the map commitment inside the pinned oracle), the obligations delivered
    to the constructor, and a process census."""
    from native_exam_control import load_reference_signal
    from pilot.orchestrator.exam_convention_v2 import signal_digest, oracle_signal_digest
    discard_hidden(private)
    from pilot.orchestrator.exam_convention_v2 import oracle_uses_cases
    state = {"signal": None, "bound": False, "allowed": frozenset(), "before": census(),
             "after_proposal": None, "commands": len(oracle.commands), "cases": False}
    raw = Path(oracle.path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha or oracle.manifest_sha256 != expected_sha:
        return state
    state["cases"] = oracle_uses_cases(raw)
    signal = load_reference_signal(private, task, expected_sha)
    committed = oracle_signal_digest(raw)
    if signal is None or committed is None or signal_digest(signal) != committed:
        return state
    delivered = delivered_checker(control, source, task, raw_task)
    allowed = set()
    for obligation in signal.values():
        try:
            if obligation is not None and delivered(obligation) is True:
                allowed.add(obligation)
        except Exception:
            continue
    state.update(signal=dict(signal), bound=True, allowed=frozenset(allowed))
    return state


def finalize(state: dict, *, private: Path, public: Path, task: str, run_id: int,
             attempt: int, expected_sha: str, receipt: dict, calls, fails=None) -> None:
    """After the proposal and the reference control. Writes the decision only
    with a clean census; otherwise nothing (read as NO_DETERMINADA)."""
    import native_exam_control as c
    discard_hidden(private)
    if not isinstance(state, dict) or state.get("after_proposal") is None:
        return
    after_control = census()
    clean = (not survivors(state["before"], state["after_proposal"])
             and not survivors(state["before"], after_control))
    hidden = receipt.get("hidden_oracle") if isinstance(receipt.get("hidden_oracle"), dict) else {}
    obligation = functional_obligation(
        hidden_status=hidden.get("status"), oracle_command_count=state["commands"],
        calls=calls, signal=state["signal"], bound=state["bound"],
        delivered=lambda o: o in state["allowed"])
    others = additional_obligations(
        primary=obligation, cases=state.get("cases") is True, calls=calls, fails=fails,
        signal=state["signal"], delivered=lambda o: o in state["allowed"])
    if others is None:
        obligation, others = NO_DETERMINADA, ()
    file = Path(public) / c.RECEIPT_FILE
    final = json.loads(file.read_text("utf-8")) if file.is_file() and not file.is_symlink() else {}
    if c.validate_receipt(final):
        return
    write_hidden(private, task=task, run_id=run_id, attempt=attempt, holdout_sha256=expected_sha,
                 receipt_sha256=final["receipt_sha256"],
                 integrity="CLEAN" if clean else "SURVIVORS",
                 obligation=obligation if clean else NO_DETERMINADA,
                 other_obligations=others if clean else ())


def write_hidden(private: Path, *, task: str, run_id: int, attempt: int,
                 holdout_sha256: str, receipt_sha256: str, integrity: str,
                 obligation: str, other_obligations=()) -> None:
    """Private, never uploaded. Holds the decision only, never the exit code."""
    value = {"schema_version": HIDDEN_SCHEMA, "task": task, "run_id": run_id,
             "attempt": attempt, "holdout_sha256": holdout_sha256,
             "receipt_sha256": receipt_sha256, "integrity": integrity,
             "obligation": obligation}
    if other_obligations:
        value[OTHERS_FIELD] = sorted(other_obligations)
    target = Path(private) / HIDDEN_FILE
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(canonical(value) + b"\n")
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
    if (not isinstance(value, dict) or set(value) not in (HIDDEN_FIELDS, HIDDEN_FIELDS | {OTHERS_FIELD})
            or value["schema_version"] != HIDDEN_SCHEMA
            or value["integrity"] not in ("CLEAN", "SURVIVORS")
            or not (value["obligation"] == NO_DETERMINADA or valid_obligation(value["obligation"]))):
        return None
    if OTHERS_FIELD in value and not valid_others(value[OTHERS_FIELD], value["obligation"]):
        return None
    return value


def valid_others(others, primary) -> bool:
    """CHG-1034: a non-empty sorted list of distinct valid obligations, other
    than an accredited first obligation."""
    from native_exam_control import valid_obligation
    return (isinstance(others, list) and 0 < len(others) <= MAX_OTHERS
            and others == sorted(set(others))
            and all(valid_obligation(o) for o in others)
            and valid_obligation(primary) and primary not in others)


# ---------------------------------------------------------------------------
# S2.B: projection from the reconciled S1 receipt
# ---------------------------------------------------------------------------
def validate_projection(value) -> list[str]:
    from native_exam_control import (PHASES, CONTROL_STATUSES, SCOPES, DEFECTS,
                                     valid_obligation)
    if not isinstance(value, dict) or not (FIELDS <= set(value) <= FIELDS | OPTIONAL_FIELDS):
        return ["S2_FIELDS"]
    problems = []
    if OTHERS_FIELD in value and not valid_others(value[OTHERS_FIELD], value["obligation"]):
        problems.append("S2_OTHER_OBLIGATIONS")
    if AUTHOR_FIELD in value and value[AUTHOR_FIELD] not in NON_DEFAULT_AUTHORS:
        problems.append("S2_AUTHOR")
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


def consistent_with_receipt(value: dict, receipt: dict) -> bool:
    """M2: a projection only restates its own S1 receipt (or less)."""
    import native_exam_control as c
    if validate_projection(value) or not isinstance(receipt, dict) or c.validate_receipt(receipt):
        return False
    if ((receipt["task_id"], receipt["run_id"], receipt["attempt"], receipt["receipt_sha256"])
            != (value["task"], value["run_id"], value["attempt"], value["receipt_sha256"])):
        return False
    if (receipt["route_phase"], receipt["control_scope"]) != (value["route_phase"],
                                                              value["control_scope"]):
        return False
    restated = (value["defect_type"] == receipt["defect_type"]
                and value["control_status"] == receipt["control_status"]
                and value["charged"] is receipt["charged"])
    withheld = (value["defect_type"] == "INDETERMINADO"
                and value["control_status"] == "INDETERMINADO" and value["charged"] is None
                and value["obligation"] is None)
    return restated or withheld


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


def attempt_author(public: Path, expected: tuple[str, int, int]) -> str | None:
    """CHG-1028: the author the Worker wrote next to the attempt proof, when
    it is exactly this attempt's; None otherwise (GPT verdicts unchanged)."""
    file = Path(public) / AUTHOR_FILE
    if file.is_symlink() or not file.is_file():
        return None
    try:
        value = json.loads(file.read_text("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    if (not isinstance(value, dict)
            or set(value) != {"schema_version", "task_id", "attempt", "run_id", "author"}
            or value["schema_version"] != "LF_NATIVE_ATTEMPT_AUTHOR_V1"
            or (value["task_id"], value["run_id"], value["attempt"]) != expected):
        return None
    return value["author"] if isinstance(value["author"], str) else None


def project(public: Path, private: Path, *, task: str, run_id: int, attempt: int,
            proposal_sha: str, delivered=None) -> dict:
    """Write public/s2-signal.json from the reconciled receipt and return it.
    ``delivered``: re-validation of the obligation against the public
    context of the task (control + source checkouts)."""
    import native_exam_control as c
    from native_control_reconcile import NOT_YET_DECIDED, expected_identity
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
    obligation, others = None, []
    if conclusive and receipt["route_phase"] == "OCULTO":
        obligation = NO_DETERMINADA
        accredited = (receipt["defect_type"] == "DEFECTO_PROPUESTA"
                      and receipt["control_status"] == "PASS"
                      and receipt["control_scope"] == "WORKER")
        hidden = read_hidden(private)
        if (accredited and FUNCTIONAL_OBLIGATION_POLICY == "ENABLED" and hidden is not None
                and hidden["integrity"] == "CLEAN"
                and (hidden["task"], hidden["run_id"], hidden["attempt"]) == expected
                and hidden["holdout_sha256"] == receipt["holdout_sha256"]
                and hidden["receipt_sha256"] == receipt["receipt_sha256"]
                and hidden["obligation"] != NO_DETERMINADA
                and delivered is not None and _delivered(delivered, hidden["obligation"])):
            obligation = hidden["obligation"]
            others = hidden.get(OTHERS_FIELD) or []
            # CHG-1034: every other obligation is re-validated as well; one
            # that fails withholds the whole decision.
            if not all(_delivered(delivered, other) for other in others):
                obligation, others = NO_DETERMINADA, []
    value = {"schema_version": SCHEMA, "task": task, "run_id": expected[1],
             "proposal_sha": proposal_sha, "attempt": expected[2],
             # M1: an inconclusive reconciliation never restates the charge.
             "charged": receipt["charged"] if conclusive else None,
             "defect_type": receipt["defect_type"] if conclusive else "INDETERMINADO",
             "route_phase": receipt["route_phase"],
             "control_scope": receipt["control_scope"],
             "control_status": receipt["control_status"] if conclusive else "INDETERMINADO",
             "obligation": obligation, "receipt_sha256": receipt["receipt_sha256"]}
    author = attempt_author(Path(public), expected)
    if author in NON_DEFAULT_AUTHORS:
        value[AUTHOR_FIELD] = author
    if others:
        value[OTHERS_FIELD] = list(others)
    problems = validate_projection(value)
    if problems or not consistent_with_receipt(value, receipt):
        deny("PROJECTION:" + ",".join(problems or ["RECEIPT_MISMATCH"]))
    target = Path(public) / FILE
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(canonical(value) + b"\n")
    os.replace(temporary, target)
    return value


def _delivered(check, obligation) -> bool:
    try:
        return check(obligation) is True
    except Exception:
        return False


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
    if obligation not in (None, NO_DETERMINADA) and value.get(OTHERS_FIELD):
        text += ("\nObligaciones incumplidas detectadas por el examen oculto: "
                 + ", ".join(f"`{o}`" for o in [obligation, *value[OTHERS_FIELD]]) + ".")
    elif obligation not in (None, NO_DETERMINADA):
        text += f"\nObligación incumplida detectada por el examen oculto: `{obligation}`."
    elif obligation == NO_DETERMINADA:
        text += "\nObligación incumplida: NO_DETERMINADA."
    return text


def verdict_marker(task: str, run_id: int, sha: str, attempt: int) -> str:
    if (not isinstance(task, str) or not TASK.fullmatch(task) or type(run_id) is not int
            or run_id <= 0 or not isinstance(sha, str) or not SHA40.fullmatch(sha)
            or type(attempt) is not int or not 1 <= attempt <= 3):
        deny("MARKER")
    return f"<!-- {MARKER}:{task}:{run_id}:{sha}:{attempt} -->"


def charged_text(value) -> str:
    return {True: "sí", False: "no"}.get(value, "no determinado")


def render_verdict(value: dict) -> str:
    return (verdict_marker(value["task"], value["run_id"], value["proposal_sha"], value["attempt"])
            + "\n<!-- " + DATA + ":" + canonical(value).decode("utf-8") + " -->"
            + "\nDictamen automático de la evaluación (S2).\n\n"
            + "**Tarea:** `" + value["task"] + "`\n"
            + "**Intento:** " + str(value["attempt"]) + "/3\n"
            + "**SHA de propuesta:** `" + value["proposal_sha"] + "`\n"
            + "**Tipo de dictamen:** `" + value["defect_type"] + "`\n"
            + (("**Programador:** " + {"CLAUDE_NATIVE": "Claude"}[value[AUTHOR_FIELD]] + "\n")
               if AUTHOR_FIELD in value else "")
            + "**Intento cobrado:** " + charged_text(value["charged"]) + "\n\n"
            + message(value))


VERDICT_FIRST = re.compile(
    r"<!-- " + MARKER + r":([a-z][a-z0-9_-]{0,31}):([1-9][0-9]*):([0-9a-f]{40}):([1-3]) -->\Z")
DATA_LINE = re.compile(r"<!-- " + DATA + r":(\{[^\n]*\}) -->\Z")


def _first_line(comment: dict) -> str:
    return str(comment.get("body") or "").split("\n", 1)[0]


def _trusted(comment) -> bool:
    return (isinstance(comment, dict) and (comment.get("user") or {}).get("login") == TRUSTED
            and type(comment.get("id")) is int)


def parse_verdict(comment: dict) -> dict | None:
    """B3: a canonical S2 verdict, or None. Exact first-line marker, closed
    data line, valid projection whose identity matches the marker, and a
    body that re-renders byte for byte. Anything else is not a verdict."""
    if not _trusted(comment):
        return None
    body = str(comment.get("body") or "")
    lines = body.split("\n")
    if len(lines) < 2:
        return None
    first, data = VERDICT_FIRST.fullmatch(lines[0]), DATA_LINE.fullmatch(lines[1])
    if not first or not data:
        return None
    try:
        value = json.loads(data.group(1))
    except ValueError:
        return None
    if validate_projection(value):
        return None
    if (value["task"], str(value["run_id"]), value["proposal_sha"], str(value["attempt"])) != (
            first.group(1), first.group(2), first.group(3), first.group(4)):
        return None
    return value if body == render_verdict(value) else None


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


def _open_or_reason(request: str, api, root: Path) -> str | None:
    from pilot.orchestrator.request_lifecycle import (request_state, OPEN, RequestStateError,
                                                      inactive_reason)
    try:
        state = request_state(request, api, root=root)
    except RequestStateError as exc:
        raise S2Blocked("REQUEST_STATE_UNRESOLVED:" + getattr(exc, "cause", "OTHER")) from exc
    return None if state == OPEN else inactive_reason(state)


def _write(run, api, root: Path, request: str, *args: str) -> str | None:
    """M5: D22 immediately before EVERY write (post, edit or delete)."""
    inactive = _open_or_reason(request, api, root)
    if inactive is not None:
        return inactive
    run(*args)
    return None


def _reconcile_identical(run, api, repo, root, request, identical: list[dict]) -> str | None:
    """Keep the oldest of byte-identical canonical copies; delete only those."""
    for duplicate in sorted(identical, key=lambda c: c["id"])[1:]:
        inactive = _write(run, api, root, request, "gh", "api", "-X", "DELETE",
                          f"repos/{repo}/issues/comments/{duplicate['id']}")
        if inactive is not None:
            return inactive
    return None


def _post_canonical(run, api, repo: str, root: Path, request: str, number: int,
                    first_line: str, body: str, *, rows: list[dict] | None = None) -> str:
    """B3/M5: idempotent post of one canonical comment. Same first line and
    different body -> CONFLICT (nothing written or deleted). Identical
    duplicates (from a race or a failed delete) are reconciled."""
    rows = comments(run, repo, number) if rows is None else rows
    same = [c for c in rows if _trusted(c) and _first_line(c) == first_line]
    if any(str(c.get("body")) != body for c in same):
        return "CONFLICT"
    if same:
        inactive = _reconcile_identical(run, api, repo, root, request, same)
        if inactive is not None:
            return inactive
        return "ALREADY_PUBLISHED" if len(same) == 1 else "DUPLICATES_RECONCILED"
    inactive = _write(run, api, root, request, "gh", "issue", "comment", str(number),
                      "--repo", repo, "--body", body)
    if inactive is not None:
        return inactive
    after = [c for c in comments(run, repo, number) if _trusted(c) and _first_line(c) == first_line]
    if not after:
        deny("READBACK_MISSING")
    if any(str(c.get("body")) != body for c in after):
        return "CONFLICT"
    inactive = _reconcile_identical(run, api, repo, root, request, after)
    if inactive is not None:
        return inactive
    return "PUBLISHED" if len(after) == 1 else "PUBLISHED_DEDUPED"


def publish_verdict(run, api, repo: str, root: Path, value: dict, *,
                    rows: list[dict] | None = None) -> str:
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
    return "S2_VERDICT_" + _post_canonical(run, api, repo, root, f"req-{number}", number,
                                           key, render_verdict(value), rows=rows)


def _artifacts(api, run_id: int) -> dict[str, dict]:
    obj = api(f"actions/runs/{run_id}/artifacts?per_page=100")
    rows = obj.get("artifacts") if isinstance(obj, dict) else None
    if not isinstance(rows, list) or len(rows) >= 100:
        deny("ARTIFACTS")
    found = {}
    for name in (ARTIFACT, RECEIPT_ARTIFACT):
        matches = [a for a in rows if isinstance(a, dict) and a.get("name") == name]
        if (len(matches) == 1 and matches[0].get("expired") is not True
                and (matches[0].get("workflow_run") or {}).get("id", run_id) == run_id):
            found[name] = matches[0]
    return found


def _producer_accredited(api, run_id: int) -> bool:
    """M2: the projection came from this run's own S2 step after a
    successful S1 reconciliation, in the single native job."""
    jobs = api(f"actions/runs/{run_id}/jobs?per_page=100")
    rows = jobs.get("jobs") if isinstance(jobs, dict) else None
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("name") != "native":
        return False
    steps = {s.get("name"): s for s in rows[0].get("steps") or [] if isinstance(s, dict)}
    return all(steps.get(name, {}).get("conclusion") == "success" for name in PRODUCER_STEPS)


VALID, ABSENT, UNUSABLE = "VALID", "ABSENT", "UNUSABLE"


def _artifact_inventory(api, run_id: int) -> dict[str, str]:
    """R3.1 B6.2a.1: inventory for the summary universe only (``_artifacts``,
    used by the ratified M2/T22 recovery, is unchanged). Same listing and the
    same validity rule as ``_artifacts``, but it does not hide what it
    discards: per artifact name, VALID (exactly one, not expired, this run),
    ABSENT (no artifact with that name at all) or UNUSABLE (matches exist but
    are expired, duplicated or bound to another run). An unreadable listing
    raises."""
    obj = api(f"actions/runs/{run_id}/artifacts?per_page=100")
    rows = obj.get("artifacts") if isinstance(obj, dict) else None
    if not isinstance(rows, list) or len(rows) >= 100:
        deny("ARTIFACTS")
    found = {}
    for name in (ARTIFACT, RECEIPT_ARTIFACT):
        matches = [a for a in rows if isinstance(a, dict) and a.get("name") == name]
        if not matches:
            found[name] = ABSENT
        elif (len(matches) == 1 and matches[0].get("expired") is not True
                and (matches[0].get("workflow_run") or {}).get("id", run_id) == run_id):
            found[name] = VALID
        else:
            found[name] = UNUSABLE
    return found


def _universe_member(api, run_id: int) -> str:
    """IN / OUT / UNRESOLVED for one eligible run of the task (R3.1).

    - Accredited projection (valid receipt and M2 producer) -> IN.
    - Projection present but not accredited -> UNRESOLVED.
    - No usable projection: a valid receipt is alternative evidence. The
      receipt is uploaded only after a successful S1 reconciliation
      (worker-native.yml), so receipt + reconciled -> IN, and receipt with a
      job listing that says the reconciliation did not succeed is
      contradictory evidence -> UNRESOLVED (never read as absence).
    - Evidence that exists but is unusable (expired, duplicated, another
      run's), with no valid alternative -> UNRESOLVED.
    - Nothing at all under either name (preflight, earlier refusal) -> OUT."""
    inventory = _artifact_inventory(api, run_id)
    projection, receipt = inventory[ARTIFACT], inventory[RECEIPT_ARTIFACT]
    if projection == VALID:
        return "IN" if receipt == VALID and _producer_accredited(api, run_id) else "UNRESOLVED"
    if receipt == VALID:
        return "IN" if _s1_reconciled(api, run_id) else "UNRESOLVED"
    if projection == ABSENT and receipt == ABSENT:
        return "OUT"
    return "UNRESOLVED"


def _s1_reconciled(api, run_id: int) -> bool:
    """The run's S1 reconciliation step finished in success (single native
    job). An unreadable or unexpected job listing raises: never a guess."""
    jobs = api(f"actions/runs/{run_id}/jobs?per_page=100")
    rows = jobs.get("jobs") if isinstance(jobs, dict) else None
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("name") != "native":
        deny("JOBS")
    steps = {s.get("name"): s for s in rows[0].get("steps") or [] if isinstance(s, dict)}
    return steps.get(PRODUCER_STEPS[0], {}).get("conclusion") == "success"


def verdict_universe(api, repo: str, task: str, history, *, cache: dict | None = None
                     ) -> tuple[list[int], bool]:
    """S2 B6.2 (R3): the runs whose S2 verdict a terminal summary of ``task``
    must contain, and whether that set is accredited. It is NOT the attempt
    ledger (``failed_lots``: spent, charged attempts only): a run belongs
    here when it is an eligible Worker run of exactly this task (the same
    ``_run_identity`` used by T22/CP3.6 recovery, created since S2) that
    produced an accredited ``native-s2-signal`` projection or an S1-reconciled
    receipt, charged or not. Reuses the Worker run listing already read by
    T22 (``history``) and the M2 artifact/producer checks.

    Not accredited (-> PARCIAL): listing missing or not reaching back to the
    start of S2, a run of the task still in progress, an artifact listing or
    job listing that cannot be read, a projection without accredited
    provenance, evidence that exists but is expired, duplicated or another
    run's, or a receipt contradicted by the job listing (``_universe_member``).
    Only a run with no artifact under either name is legitimately OUT."""
    from native_feedback_delivery import _run_identity
    rows = history.get("workflow_runs") if isinstance(history, dict) else None
    if not isinstance(rows, list):
        return [], False
    total = history.get("total_count")
    accredited = ((type(total) is int and len(rows) >= total)
                  or any(isinstance(r, dict) and isinstance(r.get("created_at"), str)
                         and r["created_at"] < SINCE for r in rows))
    runs = set()
    for item in rows:
        if (not isinstance(item, dict) or not isinstance(item.get("created_at"), str)
                or item["created_at"] < SINCE):
            continue
        identity = _run_identity(item, repo)
        if identity is None:
            probe = _run_identity(dict(item, status="completed", conclusion="success"), repo)
            if probe is not None and probe[0] == task and item.get("status") != "completed":
                accredited = False          # a run of this task may still produce a verdict
            continue
        if identity[0] != task:
            continue
        run_id = item["id"]
        member = cache.get(run_id) if cache is not None else None
        if member is None:
            try:
                member = _universe_member(api, run_id)
            except Exception:
                member = "UNRESOLVED"
            if cache is not None and member != "UNRESOLVED":
                cache[run_id] = member
        if member == "IN":
            runs.add(run_id)
        elif member == "UNRESOLVED":
            accredited = False
    return sorted(runs), accredited


def _download_json(run, repo: str, run_id: int, name: str, filename: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="lf-s2-") as directory:
        run("gh", "run", "download", str(run_id), "--repo", repo, "--name", name,
            "--dir", directory)
        file = Path(directory) / filename
        if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_BYTES:
            deny("ARTIFACT_FILE")
        try:
            value = json.loads(file.read_text("utf-8"))
        except (ValueError, UnicodeError):
            deny("ARTIFACT_JSON")
    return value


def recover_one(run, api, repo: str, root: Path, item: dict, cache: dict) -> str:
    import native_exam_control as c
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
    prefix = f"<!-- {MARKER}:{task}:{run_id}:{sha}:"
    same = [cm for cm in cache[number] if _trusted(cm) and _first_line(cm).startswith(prefix)]
    if same:
        parsed = [parse_verdict(cm) for cm in same]
        if any(p is None for p in parsed) or len({str(cm.get("body")) for cm in same}) != 1:
            return "S2_VERDICT_CONFLICT"
        inactive = _reconcile_identical(run, api, repo, root, f"req-{number}", same)
        if inactive is not None:
            return inactive
        if len(same) > 1:
            cache.pop(number, None)
            return "S2_VERDICT_DUPLICATES_RECONCILED"
        return "S2_VERDICT_ALREADY_PUBLISHED"
    available = _artifacts(api, run_id)
    if ARTIFACT not in available:
        return "S2_NO_ARTIFACT"
    if RECEIPT_ARTIFACT not in available or not _producer_accredited(api, run_id):
        deny("ARTIFACT_PROVENANCE")
    value = _download_json(run, repo, run_id, ARTIFACT, FILE)
    if validate_projection(value):
        deny("ARTIFACT_SCHEMA")
    if (value["task"], value["run_id"], value["proposal_sha"]) != (task, run_id, sha):
        deny("ARTIFACT_IDENTITY")
    receipt = _download_json(run, repo, run_id, RECEIPT_ARTIFACT, c.RECEIPT_FILE)
    if not consistent_with_receipt(value, receipt):
        deny("ARTIFACT_RECEIPT_MISMATCH")
    status = publish_verdict(run, api, repo, root, value, rows=cache[number])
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


# --- CP3.6 terminal lot summary on the exam-request (R1 B6) ------------------
OUTCOMES = ("INTEGRADO", "AGOTADO", "FORMATO")
LOT_FIRST = re.compile(r"<!-- " + LOT_MARKER + r":([a-z][a-z0-9_-]{0,31}):"
                       r"(INTEGRADO-[0-9a-f]{40}|AGOTADO|FORMATO) -->\Z")
LOT_DATA = re.compile(r"<!-- " + LOT_MARKER + r"_DATA:(\{[^\n]*\}) -->\Z")
RESULT_TEXT = {"INTEGRADO": "integrado en main", "AGOTADO": "intentos verificados agotados",
               "FORMATO": "bloqueado por el límite de rechazos de formato"}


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


def attempt_verdicts_checked(rows: list[dict], task: str) -> tuple[list[dict], list[int]]:
    """Canonical S2 verdicts of one task (B3: never substrings), and the runs
    with two DIFFERENT canonical verdicts (B6.2: a conflict, never a silent
    choice). Byte-identical copies are not a conflict."""
    seen, conflicts = {}, set()
    for comment in rows:
        value = parse_verdict(comment)
        if value is None or value["task"] != task:
            continue
        row = {"run_id": value["run_id"], "attempt": value["attempt"],
               "defect_type": value["defect_type"], "charged": charged_text(value["charged"])}
        previous = seen.setdefault(value["run_id"], (value, row))
        if previous[0] != value:
            conflicts.add(value["run_id"])
    verdicts = sorted((row for _, row in seen.values()), key=lambda r: r["run_id"])
    return verdicts, sorted(conflicts)


def attempt_verdicts(rows: list[dict], task: str) -> list[dict]:
    """Canonical verdicts of one task; a conflicting run makes this raise."""
    verdicts, conflicts = attempt_verdicts_checked(rows, task)
    if conflicts:
        deny("VERDICT_CONFLICT")
    return verdicts


def lot_data(item: dict, verdicts: list[dict]) -> dict:
    """Closed summary. COMPLETO only when the universe of the outcome is
    accredited AND every run in it has a canonical verdict; otherwise
    PARCIAL. Universe (B6.2, R3): for every outcome, ``verdict_universe`` of
    the task (its own verified Worker runs that produced an S2 projection or
    an S1-reconciled receipt, charged or not); AGOTADO also keeps its spent
    attempts and INTEGRADO its integration run. Never the attempt ledger
    alone. A successor's summary never includes its predecessor's runs."""
    expected = sorted({int(r) for r in item.get("expected_run_ids") or []})
    present = {row["run_id"] for row in verdicts}
    missing = [r for r in expected if r not in present]
    if item["outcome"] == "INTEGRADO" and not expected:
        missing = ["PASS_RUN_UNRESOLVED"]
    if item.get("universe_complete", True) is not True:
        missing.append("UNIVERSE_UNRESOLVED")
    return {"schema_version": LOT_SCHEMA, "task": item["task"], "outcome": item["outcome"],
            "evidence": item["evidence"], "expected_run_ids": expected,
            "completeness": "PARCIAL" if missing else "COMPLETO",
            "missing": [str(m) for m in missing], "verdicts": verdicts}


def lot_key(task: str, outcome: str, evidence: str) -> str:
    tag = "INTEGRADO-" + evidence if outcome == "INTEGRADO" else outcome
    first = f"<!-- {LOT_MARKER}:{task}:{tag} -->"
    if not LOT_FIRST.fullmatch(first):
        deny("LOT_MARKER")
    return first


def render_lot(data: dict) -> str:
    lines = [lot_key(data["task"], data["outcome"], data["evidence"]),
             "<!-- " + LOT_MARKER + "_DATA:" + canonical(data).decode("utf-8") + " -->",
             "Resumen terminal del lote (S2). Solo dictámenes; sin contenido del examen.", "",
             "**Tarea:** `" + data["task"] + "`",
             "**Resultado:** " + RESULT_TEXT[data["outcome"]]
             + (" (`" + data["evidence"] + "`)" if data["outcome"] == "INTEGRADO" else ""),
             "**Completitud:** " + data["completeness"]
             + (" (faltan: " + ", ".join(data["missing"]) + ")" if data["missing"] else ""), ""]
    for row in data["verdicts"]:
        lines.append(f"- Intento {row['attempt']} (run {row['run_id']}): `{row['defect_type']}`"
                     f", cobrado: {row['charged']}")
    if not data["verdicts"]:
        lines.append("- Sin dictámenes S2 registrados.")
    if any(row["defect_type"] == "DEFECTO_EXAMEN" for row in data["verdicts"]):
        lines += ["", "Al menos un dictamen fue DEFECTO_EXAMEN: corresponde revisar el examen."]
    return "\n".join(lines)


def parse_lot(comment: dict) -> dict | None:
    if not _trusted(comment):
        return None
    lines = str(comment.get("body") or "").split("\n")
    if len(lines) < 2 or not LOT_FIRST.fullmatch(lines[0]):
        return None
    match = LOT_DATA.fullmatch(lines[1])
    try:
        data = json.loads(match.group(1)) if match else None
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("schema_version") != LOT_SCHEMA:
        return None
    try:
        return data if str(comment.get("body")) == render_lot(data) else None
    except (KeyError, TypeError, S2Blocked):
        return None


def _lot_item_valid(item) -> bool:
    if not isinstance(item, dict) or item.get("outcome") not in OUTCOMES:
        return False
    if not isinstance(item.get("task"), str) or not TASK.fullmatch(item["task"]):
        return False
    evidence = item.get("evidence")
    if item["outcome"] == "INTEGRADO":
        return isinstance(evidence, str) and SHA40.fullmatch(evidence) is not None
    return evidence == item["outcome"]


def publish_lot_verdicts(run, api, repo: str, root: Path, request: str,
                         items: list[dict], resolve_exam_issue) -> list[dict]:
    """``items``: {task, outcome, evidence, expected_run_ids, binding}. Published
    while the request is OPEN (D22, no exception), only for S2-convention
    exams. A partial summary is later completed in place; a complete one
    that disagrees is a CONFLICT (never rewritten)."""
    items = [i for i in items if _lot_item_valid(i)
             and exam_convention_v2(root, request, i["task"])]
    if not items:
        return []
    if not REQUEST.fullmatch(request):
        deny("REQUEST")
    inactive = _open_or_reason(request, api, root)
    if inactive is not None:
        return [{"request": request, "status": "S2_LOT_" + inactive}]
    request_rows = comments(run, repo, int(request[4:]))
    outcomes = []
    for item in sorted(items, key=lambda i: (i["task"], i["outcome"])):
        task = item["task"]
        verdicts, conflicts = attempt_verdicts_checked(request_rows, task)
        try:
            number = resolve_exam_issue(item)
        except Exception:
            number = None
        if type(number) is not int or number <= 0:
            outcomes.append({"request": request, "task": task,
                             "status": "S2_LOT_EXAM_REQUEST_UNRESOLVED"})
            continue
        if conflicts:
            outcomes.append({"request": request, "task": task, "exam_issue": number,
                             "status": "S2_LOT_VERDICT_CONFLICT"})
            continue
        first = lot_key(task, item["outcome"], item["evidence"])
        rows = comments(run, repo, number)
        same = [c for c in rows if _trusted(c) and _first_line(c) == first]
        parsed = [parse_lot(c) for c in same]
        # R3 B6.2b: the universe is recomputed from accredited evidence on every
        # sweep; a previous COMPLETO is never reused as the universe.
        if callable(item.get("resolve_expected")):
            try:
                expected, complete = item["resolve_expected"]()
            except Exception:
                expected, complete = item.get("expected_run_ids") or [], False
            item = dict(item, expected_run_ids=expected, universe_complete=complete)
        data = lot_data(item, verdicts)
        body = render_lot(data)
        status = None
        if same and len(same) == 1 and parsed[0] is not None and parsed[0] != data:
            old = parsed[0]
            old_runs = {r["run_id"]: r for r in old["verdicts"]}
            superset = all(old_runs[r["run_id"]] == r for r in data["verdicts"]
                           if r["run_id"] in old_runs) and set(old_runs) <= {
                               r["run_id"] for r in data["verdicts"]}
            # R3 B6.2b: a summary may only grow. A recomputed universe with new
            # runs reopens a COMPLETO (PATCH to PARCIAL, or to COMPLETO when all
            # verdicts are there); one that drops runs or verdicts is CONFLICT.
            # An unaccredited recomputation never rewrites nor confirms a COMPLETO.
            unresolved = "UNIVERSE_UNRESOLVED" in data["missing"]
            grows = superset and set(old["expected_run_ids"]) <= set(data["expected_run_ids"])
            if grows and not (unresolved and old["completeness"] == "COMPLETO"):
                inactive = _write(run, api, root, request, "gh", "api", "-X", "PATCH",
                                  f"repos/{repo}/issues/comments/{same[0]['id']}",
                                  "-f", "body=" + body)
                status = inactive or "UPDATED"
            elif unresolved:
                status = "UNIVERSE_UNRESOLVED"
            else:
                status = "CONFLICT"
        if status is None:
            status = _post_canonical(run, api, repo, root, request, number, first, body, rows=rows)
        outcomes.append({"request": request, "task": task, "exam_issue": number,
                         "completeness": data["completeness"],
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
    parser.add_argument("--source", type=Path)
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
            delivered = None
            if args.control is not None and args.source is not None:
                try:
                    from native_run import load_registration
                    raw_task, _ = load_registration(args.control, task)
                    delivered = delivered_checker(args.control, args.source, task, raw_task)
                except Exception:
                    delivered = None   # no re-validation -> no obligation
            value = project(args.public, args.private, task=task, run_id=run_id,
                            attempt=attempt, proposal_sha=args.sha, delivered=delivered)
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
