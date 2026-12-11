#!/usr/bin/env python3
"""Owner withdrawal of a hidden exam that is not derivable from the ficha, and
the restitution of the attempts it charged (part D of "ficha lista para
programar").

The decision is an owner row of pilot/registry/exam_withdrawals.json
(LF_EXAM_WITHDRAWAL_V1, append-only, merged through the Train with its CHG):
the task, the exam it withdraws (the holdout_sha256 of its public metadata),
the cause EXAMEN_NO_DERIVABLE, the evidence (the decision's CHG, the T40 run
if any, the ficha gaps the exam rested on) and the runs it charged.

What it moves, each step through an existing governed mechanism:

1. CP3.6 sees the row while that exam is still published and opens the E2
   retire PR (chain_lots.retire_stale_exam) with the commit trailer
   ``LF-E2-Reason: OWNER_UNDERIVABLE:<CHG>``. Policy C accepts that deletion
   only if the row exists on trusted main for the exam being deleted
   (``owner_retire_allowed``). An owner withdrawal does not consume the
   rehearsal-retire budget (stale_exam.rehearsal_retirements).
2. The automatic examiner writes a new exam (derived, CHG-0916) and CP3.6
   registers the lot with it, as after any E2 retirement.
   CHG-0925: for a lot that is already registered (the normal case: the
   exam charged attempts), CP3.6 then asks for the new exam even though the
   task is registered (``reanchor_state`` REQUEST_EXAM; only with the owner
   row, never twice while an exam request is open) and, once the new exam
   is published, opens a re-anchor draft (``reanchor_files``): the
   registration with only ``holdout_sha256``/``holdout_ref`` moved to the
   published exam, plus the T32 record below, in one PR. Policy C checks it
   against trusted main (``verify_reanchor``): the whole registration is
   compared, never a list of allowed fields.
3. ``forgive`` writes the T32 record pilot/worker_v08/examiner_defects/<task>.json
   from the row, only once the registration binds the new exam. T32 itself is
   unchanged: it honours the record only while the registration binds a
   different exam than the withdrawn one.
   CHG-0932: a second (or third) withdrawal of the same task's exam extends
   that record into a chain (LF_NATIVE_EXAMINER_DEFECT_V2, ``defect_record``)
   in the same re-anchor draft: the V1 record becomes the first replacement
   and the new owner row adds the next one, so the runs given back before
   stay given back. Every replacement of the chain must be what an owner row
   on main computes; any other existing record still stops for the owner
   (EXAM_REANCHOR_DEFECT_RECORD_EXISTS), and a fourth replacement stops with
   EXAM_REPLACEMENT_LIMIT.

Nothing here reads, decrypts or infers an exam: it compares public hashes.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REGISTRY = "pilot/registry/exam_withdrawals.json"
SCHEMA = "LF_EXAM_WITHDRAWAL_V1"
CAUSE = "EXAMEN_NO_DERIVABLE"
REASON_PREFIX = "OWNER_UNDERIVABLE:"
DEFECT_SCHEMA = "LF_NATIVE_EXAMINER_DEFECT_V1"
DEFECT_SCHEMA_V2 = "LF_NATIVE_EXAMINER_DEFECT_V2"      # CHG-0932: chain of replacements
MAX_REPLACEMENTS = 3                                   # same as native_examiner_defect
DEFECT_EXISTS = "EXAM_REANCHOR_DEFECT_RECORD_EXISTS"
REPLACEMENT_LIMIT = "EXAM_REPLACEMENT_LIMIT"
INVALID = "EXAM_WITHDRAWAL_INVALID"
NOT_FOUND = "EXAM_WITHDRAWAL_NOT_FOUND"
NOT_REANCHORED = "EXAM_WITHDRAWAL_NOT_REANCHORED"
REANCHOR_UNVERIFIED = "EXAM_REANCHOR_UNVERIFIED"
DEFECTS = "pilot/worker_v08/examiner_defects"
REANCHOR_BRANCH = "lf/native-registration/reanchor-"

TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SLUG = re.compile(r"req-[1-9][0-9]{0,6}\Z")
CHG = re.compile(r"CHG-[0-9]{4}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
FICHA_PATH = re.compile(r"ficha:[A-Za-z0-9_./-]{1,200}\Z")
UNSAFE = re.compile(r"https?://|www\.|@|[\x00-\x1f\x7f]")
SUMMARY_MAX = 400
ROW_KEYS = frozenset({"task", "request", "holdout_sha256", "cause", "decision_chg", "approved_by",
                      "approved_on", "evidence", "charged_runs"})
EVIDENCE_KEYS = frozenset({"t40_run", "ficha_gaps", "summary"})
RUN_KEYS = frozenset({"run_id", "proposal_commit_sha", "task_pack_sha256"})


def _date(value) -> bool:
    import datetime
    if not isinstance(value, str) or not DATE.fullmatch(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _run_row(row) -> bool:
    return (isinstance(row, dict) and set(row) == RUN_KEYS
            and type(row["run_id"]) is int and row["run_id"] > 0
            and isinstance(row["proposal_commit_sha"], str) and SHA40.fullmatch(row["proposal_commit_sha"]) is not None
            and isinstance(row["task_pack_sha256"], str) and SHA64.fullmatch(row["task_pack_sha256"]) is not None)


def _row(row) -> bool:
    if not isinstance(row, dict) or set(row) != ROW_KEYS:
        return False
    evidence, runs = row["evidence"], row["charged_runs"]
    return (isinstance(row["task"], str) and TASK.fullmatch(row["task"]) is not None
            and isinstance(row["request"], str) and SLUG.fullmatch(row["request"]) is not None
            and isinstance(row["holdout_sha256"], str) and SHA64.fullmatch(row["holdout_sha256"]) is not None
            and row["cause"] == CAUSE
            and isinstance(row["decision_chg"], str) and CHG.fullmatch(row["decision_chg"]) is not None
            and row["approved_by"] == "owner" and _date(row["approved_on"])
            and isinstance(evidence, dict) and set(evidence) == EVIDENCE_KEYS
            and (evidence["t40_run"] is None or (type(evidence["t40_run"]) is int and evidence["t40_run"] > 0))
            and isinstance(evidence["ficha_gaps"], list) and len(evidence["ficha_gaps"]) <= 50
            and all(isinstance(p, str) and FICHA_PATH.fullmatch(p) for p in evidence["ficha_gaps"])
            and isinstance(evidence["summary"], str) and evidence["summary"] == evidence["summary"].strip()
            and 0 < len(evidence["summary"]) <= SUMMARY_MAX and not UNSAFE.search(evidence["summary"])
            and isinstance(runs, list) and 1 <= len(runs) <= 3 and all(_run_row(r) for r in runs)
            and len({r["run_id"] for r in runs}) == len(runs))


def parse(text: str | None) -> list[dict]:
    """The registry's rows; [] when it does not exist (None). Strict."""
    if text is None:
        return []
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(INVALID) from exc
    rows = data.get("withdrawals") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or set(data) != {"schema_version", "withdrawals"}
            or data["schema_version"] != SCHEMA or not isinstance(rows, list)
            or not all(_row(r) for r in rows)
            or len({(r["task"], r["holdout_sha256"]) for r in rows}) != len(rows)):
        raise ValueError(INVALID)
    return rows


def _git_show(root: Path, rev: str, path: str) -> str | None:
    done = subprocess.run(["git", "-C", str(root), "show", f"{rev}:{path}"], capture_output=True,
                          text=True, timeout=60)
    return done.stdout if done.returncode == 0 else None


def load(root: Path, rev: str | None = None) -> list[dict]:
    """Rows of the registry in the working tree (rev None) or at ``rev``."""
    if rev is None:
        file = root / REGISTRY
        return parse(file.read_text("utf-8") if file.is_file() else None)
    return parse(_git_show(root, rev, REGISTRY))


def append_only(old: list[dict], new: list[dict]) -> bool:
    """True when ``new`` keeps every old row byte-for-byte, in order."""
    return new[:len(old)] == old


def retire_reason(row: dict) -> str:
    return REASON_PREFIX + row["decision_chg"]


def _meta_sha(root: Path, request: str, task: str, rev: str | None = None) -> str | None:
    """holdout_sha256 of the exam's public metadata (never the exam itself)."""
    from pilot.config.project_config import storage_path
    rel = (storage_path("requests_root", request, root=root) / "claude_meta" / (task + ".json")).relative_to(root)
    text = (_git_show(root, rev, rel.as_posix()) if rev is not None
            else ((root / rel).read_text("utf-8") if (root / rel).is_file() else None))
    try:
        value = json.loads(text)["holdout_sha256"] if text is not None else None
    except (ValueError, KeyError, TypeError):
        return None
    return value if isinstance(value, str) and SHA64.fullmatch(value) else None


def entry_for(rows: list[dict], task: str, holdout_sha256: str | None) -> dict | None:
    return next((r for r in rows if r["task"] == task and r["holdout_sha256"] == holdout_sha256), None)


def pending_retire(root: Path, request: str, task: str) -> str | None:
    """The E2 reason when an owner row withdraws the exam published now for
    ``task`` (CP3.6 then opens the retire PR); None otherwise."""
    if not TASK.fullmatch(task) or not SLUG.fullmatch(request):
        return None
    if not (root / "pilot/holdouts" / (task + ".oracle.json.age")).is_file():
        return None
    row = entry_for(load(root), task, _meta_sha(root, request, task))
    return retire_reason(row) if row is not None and row["request"] == request else None


def owner_retire_allowed(root: Path, request: str, task: str, messages: list[str]) -> bool:
    """Policy C: an E2 PR deleting ``task``'s exam with the trailer
    ``LF-E2-Reason: OWNER_UNDERIVABLE:<CHG>`` is allowed only if trusted main
    has an owner row for that CHG and the exam it deletes."""
    from pilot.orchestrator.stale_exam import REASON_TRAILER
    reasons = {line[len(REASON_TRAILER):].strip() for text in messages if isinstance(text, str)
               for line in text.splitlines() if line.startswith(REASON_TRAILER)}
    owner = {r for r in reasons if r.startswith(REASON_PREFIX)}
    if len(owner) != 1:
        return False
    try:
        row = entry_for(load(root), task, _meta_sha(root, request, task))
    except ValueError:
        return False
    return row is not None and row["request"] == request and retire_reason(row) in owner


def _link(row: dict, current: str) -> dict:
    """One replacement: the exam the owner row withdraws -> ``current``."""
    return {"superseded_holdout_sha256": row["holdout_sha256"], "current_holdout_sha256": current,
            "forgiven": [dict(r) for r in row["charged_runs"]],
            "reason": f"{CAUSE}:{row['decision_chg']}: {row['evidence']['summary']}"}


def _defect(row: dict, current: str) -> dict:
    return {"schema_version": DEFECT_SCHEMA, "task": row["task"], **_link(row, current)}


def defect_record(root: Path, row: dict, current: str) -> dict:
    """CHG-0932: the T32 record after the owner row ``row`` withdraws the exam
    the task binds and ``current`` replaces it, computed on ``root`` (trusted
    main). Without a record: the V1 record of CHG-0919 (same bytes as before).
    With one: it must be a chain whose every replacement an owner row on
    ``root`` computes and that ends on the exam ``row`` withdraws; the result
    is that chain plus this replacement (V2). Anything else raises
    EXAM_REANCHOR_DEFECT_RECORD_EXISTS (the owner decides); a chain already
    at MAX_REPLACEMENTS raises EXAM_REPLACEMENT_LIMIT."""
    task = row["task"]
    file = root / DEFECTS / (task + ".json")
    if not file.exists():
        return _defect(row, current)
    from pilot.worker_v08.native_examiner_defect import replacement_links
    try:
        links = None if file.is_symlink() else replacement_links(json.loads(file.read_text("utf-8")), task)
    except (OSError, UnicodeError, ValueError):
        links = None
    if not links or links[-1]["current_holdout_sha256"] != row["holdout_sha256"]:
        raise ValueError(DEFECT_EXISTS)
    rows = load(root)
    for link in links:
        owner = entry_for(rows, task, link["superseded_holdout_sha256"])
        if owner is None or owner["request"] != row["request"] or _link(owner, link["current_holdout_sha256"]) != link:
            raise ValueError(DEFECT_EXISTS)
    if len(links) >= MAX_REPLACEMENTS:
        raise ValueError(REPLACEMENT_LIMIT)
    if current in {link["superseded_holdout_sha256"] for link in links}:
        raise ValueError(REANCHOR_UNVERIFIED + ":CHAIN")
    return {"schema_version": DEFECT_SCHEMA_V2, "task": task,
            "replacements": links + [_link(row, current)]}


def defect_bytes(record: dict) -> bytes:
    """The T32 file exactly as ``forgive --write`` writes it."""
    return (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def forgive_record(root: Path, task: str) -> dict:
    """The T32 record that gives back the charged runs of the newest owner
    withdrawal of ``task``, once its registration binds a new exam."""
    from pilot.config.project_config import storage_path
    rows = [r for r in load(root) if r["task"] == task]
    if not rows:
        raise ValueError(NOT_FOUND)
    row = rows[-1]
    registration = storage_path("registrations_root", root=root) / (task + ".json")
    try:
        current = json.loads(registration.read_text("utf-8")).get("holdout_sha256")
    except (OSError, ValueError, AttributeError):
        current = None
    if (not isinstance(current, str) or not SHA64.fullmatch(current) or current == row["holdout_sha256"]
            or _meta_sha(root, row["request"], task) != current):
        raise ValueError(NOT_REANCHORED)
    return _defect(row, current)


# CHG-0925: re-anchoring a registered lot to the exam written after an owner
# withdrawal. Registrations stay immutable everywhere else
# (register_task_context.write_native_registration: NATIVE_TASK_EXISTS).

def registration_path(root: Path, task: str) -> str:
    """Repository path of the task's registration (the configured storage)."""
    from pilot.config.project_config import storage_path
    return (storage_path("registrations_root", root=root) / (task + ".json")).relative_to(root).as_posix()


def _canonical(obj: object) -> bytes:
    # Same serialization as register_task_context.canonical (registrations).
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")


def _registration(root: Path, task: str) -> tuple[bytes, dict] | None:
    from pilot.config.project_config import storage_path
    file = storage_path("registrations_root", root=root) / (task + ".json")
    if file.is_symlink() or not file.is_file():
        return None
    raw = file.read_bytes()
    try:
        record = json.loads(raw)
    except ValueError:
        raise ValueError(REANCHOR_UNVERIFIED + ":REGISTRATION_INVALID") from None
    if not isinstance(record, dict) or _canonical(record) != raw:
        raise ValueError(REANCHOR_UNVERIFIED + ":REGISTRATION_INVALID")
    return raw, record


def owner_row_for_registration(root: Path, request: str, task: str) -> dict | None:
    """The owner row that withdrew the exam the task's registration binds
    (same task, same request, same holdout_sha256); None otherwise."""
    if not TASK.fullmatch(task) or not SLUG.fullmatch(request):
        return None
    rows = [r for r in load(root) if r["task"] == task and r["request"] == request]
    if not rows:
        return None             # every other task: its registration is not even read
    found = _registration(root, task)
    if found is None:
        return None
    bound = found[1].get("holdout_sha256")
    rows = [r for r in rows if r["holdout_sha256"] == bound]
    return rows[-1] if rows else None


def _published_meta(root: Path, request: str, task: str) -> dict | None:
    from pilot.config.project_config import storage_path
    file = storage_path("requests_root", request, root=root) / "claude_meta" / (task + ".json")
    if file.is_symlink() or not file.is_file():
        return None
    try:
        meta = json.loads(file.read_text("utf-8"))
    except ValueError:
        return None
    return meta if isinstance(meta, dict) else None


def reanchor_state(root: Path, request: str, task: str) -> tuple[str, dict] | None:
    """Where a registered lot stands after an owner withdrawal of the exam it
    binds: ("RETIRE", row) while that exam is still published (the E2 of
    CHG-0919/0924), ("REQUEST_EXAM", row) once it is gone, ("REANCHOR", row)
    once a different exam is published. None without such a row."""
    row = owner_row_for_registration(root, request, task)
    if row is None:
        return None
    if not (root / "pilot/holdouts" / (task + ".oracle.json.age")).is_file():
        return "REQUEST_EXAM", row
    published = _meta_sha(root, request, task)
    if published is None:
        raise ValueError(REANCHOR_UNVERIFIED + ":META_INVALID")
    return ("RETIRE" if published == row["holdout_sha256"] else "REANCHOR"), row


def reanchor_files(root: Path, request: str, task: str) -> dict[str, bytes]:
    """The two files of the re-anchor draft, computed on ``root``: the
    registration with only holdout_sha256 (and holdout_ref, when it has one)
    moved to the published exam, and the T32 record from the owner row
    (CHG-0932: extended into a chain when the task already has one)."""
    state = reanchor_state(root, request, task)
    if state is None or state[0] != "REANCHOR":
        raise ValueError(REANCHOR_UNVERIFIED + ":STATE")
    row = state[1]
    _raw, record = _registration(root, task)
    current = _meta_sha(root, request, task)
    updated = _reanchored(record, task, current, _published_meta(root, request, task))
    return {registration_path(root, task): _canonical(updated),
            f"{DEFECTS}/{task}.json": defect_bytes(defect_record(root, row, current))}


def _reanchored(record: dict, task: str, current: str, meta: dict | None) -> dict:
    """The one way a registration moves to a new exam (CHG-0925/0928): the
    same record with only holdout_sha256 (and holdout_ref, when it has one)
    taken from the new exam's public metadata."""
    updated = dict(record, holdout_sha256=current)
    if "holdout_ref" in record:
        ref = (meta or {}).get("holdout_ref")
        if ref != f"pilot/holdouts/{task}.oracle.json.age":
            raise ValueError(REANCHOR_UNVERIFIED + ":HOLDOUT_REF")
        updated["holdout_ref"] = ref
    return updated


# CHG-0928: "replace the exam of a registered lot" is one governed operation.
# Its only authorization is an owner row on trusted main (the control
# checkout, never the PR tree) for the exam the registration binds, once the
# E2 has removed that exam from main. The PR that publishes the new exam is
# rehearsed by T40 with the registration the re-anchor draft will write;
# every other hash difference keeps failing as NATIVE_HOLDOUT_SHA_DRIFT.

def replacement_registration(control: Path, data: Path, task: str) -> bytes | None:
    """The registration (canonical bytes) the re-anchor draft will write for
    ``task`` once the exam published in ``data`` (a PR tree) reaches main;
    None unless trusted main (``control``) authorizes replacing the exam the
    registration binds. Requirements, all of them:

    * main has an owner row for the task and the exam the registration binds,
      and that exam is no longer on main (reanchor_state REQUEST_EXAM);
    * the PR does not change the registration (same bytes as main);
    * the PR carries the complete new exam (ciphertext, reference and public
      metadata) with a holdout_sha256 other than the withdrawn one.

    A row only present in (or changed by) the PR tree is never read."""
    from pilot.orchestrator.stale_exam import exam_paths
    if not isinstance(task, str) or not TASK.fullmatch(task):
        return None
    try:
        rows = [r for r in load(control) if r["task"] == task]
        requests = {r["request"] for r in rows}
        if len(requests) != 1:
            return None
        request = requests.pop()
        state = reanchor_state(control, request, task)
        if state is None or state[0] != "REQUEST_EXAM":
            return None
        main_reg, pr_reg = _registration(control, task), _registration(data, task)
        if main_reg is None or pr_reg is None or main_reg[0] != pr_reg[0]:
            return None
        for rel in exam_paths(request, task):
            file = data / rel
            if file.is_symlink() or not file.is_file():
                return None
        current = _meta_sha(data, request, task)
        if current is None or current == state[1]["holdout_sha256"]:
            return None
        return _canonical(_reanchored(main_reg[1], task, current, _published_meta(data, request, task)))
    except ValueError:
        return None


# CHG-0928 (H3): the T32 record forgives a charged run only if its attempt
# proof carries the task pack the owner row names. A row that does not match
# the real proof would be ignored silently by the Worker's admission, so the
# re-anchor draft is never opened (and Policy C never accepts one) until the
# proofs of every charged run are read and match.
PROOF_MISMATCH = "EXAM_REANCHOR_PROOF_MISMATCH"
PROOF_UNVERIFIED = "EXAM_REANCHOR_PROOF_UNVERIFIED"


def verify_charged_proofs(row: dict, fetch) -> None:
    """``fetch(run_id)`` returns the run's attempt proof (native-attempt-proof).
    Raises EXAM_REANCHOR_PROOF_UNVERIFIED:<run> when a proof cannot be read
    or is not this task's, EXAM_REANCHOR_PROOF_MISMATCH:<run> when its task
    pack differs from the row's."""
    for run in row["charged_runs"]:
        run_id = run["run_id"]
        try:
            proof = fetch(run_id)
        except Exception:  # unreadable: fail closed
            raise ValueError(f"{PROOF_UNVERIFIED}:{run_id}") from None
        if (not isinstance(proof, dict) or proof.get("run_id") != run_id
                or proof.get("task_id") != row["task"]):
            raise ValueError(f"{PROOF_UNVERIFIED}:{run_id}")
        if proof.get("task_pack_sha256") != run["task_pack_sha256"]:
            raise ValueError(f"{PROOF_MISMATCH}:{run_id}")


def github_proof_fetch(repository: str, token: str | None):
    """The Worker admission's own proof reader (native_run_history), which
    never forwards credentials to signed storage and never opens an exam."""
    def fetch(run_id: int):
        if not token:
            raise ValueError("GITHUB_TOKEN_MISSING")
        worker = ROOT / "pilot/worker_v08"
        if str(worker) not in sys.path:
            sys.path.insert(0, str(worker))
        from native_run_history import _artifact_json
        return _artifact_json(repository, token, run_id)
    return fetch


def charged_proofs_for(root: Path, task: str, fetch) -> None:
    """H3 on ``root`` (trusted main): the owner row of the exam the task's
    registration binds, checked against the real attempt proofs."""
    rows = [r for r in load(root) if r["task"] == task]
    found = _registration(root, task)
    bound = found[1].get("holdout_sha256") if found is not None else None
    rows = [r for r in rows if r["holdout_sha256"] == bound]
    if not rows:
        raise ValueError(REANCHOR_UNVERIFIED + ":OWNER_ROW")
    verify_charged_proofs(rows[-1], fetch)


def verify_reanchor(root: Path, task: str, files: dict[str, bytes]) -> None:
    """Policy C on trusted main (``root``): the PR's registration and T32
    files are exactly what ``reanchor_files`` computes, and the registration
    differs from main's only in holdout_sha256/holdout_ref (whole-record
    comparison, same keys). Raises EXAM_REANCHOR_UNVERIFIED:<what>."""
    def fail(what: str):
        raise ValueError(f"{REANCHOR_UNVERIFIED}:{what}")
    if not isinstance(task, str) or not TASK.fullmatch(task):
        fail("TASK")
    reg_path, defect_path = registration_path(root, task), f"{DEFECTS}/{task}.json"
    if set(files) != {reg_path, defect_path}:
        fail("PATHS")
    rows = [r for r in load(root) if r["task"] == task]
    requests = {r["request"] for r in rows}
    if len(requests) != 1:
        fail("OWNER_ROW")
    request = requests.pop()
    found = _registration(root, task)
    if found is None:
        fail("REGISTRATION_MISSING")
    old = found[1]
    try:
        new = json.loads(files[reg_path])
    except (ValueError, TypeError):
        fail("REGISTRATION_INVALID")
    if not isinstance(new, dict) or _canonical(new) != files[reg_path] or set(new) != set(old):
        fail("REGISTRATION_KEYS")
    changed = {k for k in old if old[k] != new[k]}
    if "holdout_sha256" not in changed or not changed <= {"holdout_sha256", "holdout_ref"}:
        fail("REGISTRATION_DIFF")
    try:
        expected = reanchor_files(root, request, task)
    except ValueError as exc:
        fail(str(exc).rsplit(":", 1)[-1] if str(exc).startswith(REANCHOR_UNVERIFIED) else str(exc))
    if files[reg_path] != expected[reg_path]:
        fail("REGISTRATION_NOT_PUBLISHED_EXAM")
    if files[defect_path] != expected[defect_path]:
        fail("DEFECT_RECORD")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="validate the registry (and append-only against --base)")
    check.add_argument("--base")
    forgive = sub.add_parser("forgive", help="write the T32 record of a withdrawn exam")
    forgive.add_argument("--task", required=True)
    forgive.add_argument("--write", action="store_true",
                         help="write pilot/worker_v08/examiner_defects/<task>.json (else print it)")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            rows = load(ROOT)
            if args.base and not append_only(load(ROOT, args.base), rows):
                raise ValueError("EXAM_WITHDRAWAL_NOT_APPEND_ONLY")
            print(f"EXAM_WITHDRAWALS_VALID:{len(rows)}")
            return 0
        record = forgive_record(ROOT, args.task)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    text = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    if args.write:
        out = ROOT / "pilot/worker_v08/examiner_defects" / (args.task + ".json")
        if out.exists():
            print("EXAM_WITHDRAWAL_DEFECT_RECORD_EXISTS", file=sys.stderr)
            return 2
        out.write_text(text, "utf-8")  # same bytes as defect_bytes(record)
        print("EXAM_WITHDRAWAL_FORGIVE_WRITTEN:" + out.relative_to(ROOT).as_posix())
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
