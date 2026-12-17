#!/usr/bin/env python3
"""CHG-0937 (rule ledger, cut 2): rehearse, on the real request req-1364 and
with the side's own code, what publish_exam and the T40 do with the per-rule
coverage of a new exam.

    exam_rule_coverage_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side; everything runs in a disposable clone of it
(``tree_clean`` checks the tree was not touched). The clone stands for main
before the exam of req1364frontend22 (the lot SOL-001 of req-1364, variant of
req1364frontend2): its exam, its metadata, its registration, its task-pack
and its generated context are removed from the clone, never read (rule 4),
and the lot's integration leaves the clone's registry (implemented.json).
The ficha is the one the request pinned (from the clone's history: main has
v6.3 since #1398, req-1364 was planned with v6.2).
The exam, the reference and the mutant are the SYNTHETIC ones of
pilot/rehearsal/fixtures/variant_path (one browser case on /saly-login,
derived from the ficha's email label). GitHub is only read (the request's
issue, with the job's read-only token); nothing is sent. "age" is a copy (no
cryptography, no key), as in variant-path and exam-withdrawal. req-1364 is
closed today: the lifecycle check runs for real and its answer is recorded
(``request_state_today``), but does not stop the run, which stands for the
moment before the exam, when the request was open.

Steps; the run stops at the first one that fails (``stopped_at``):

  1_brief          the examiner brief carries the lot's rules and the
                   declaration (argument, schema, reason catalogue); recorded,
                   never a stop (main's brief has none)
  2_sin_caso       publish_exam.main() without a declaration: the synthetic
                   exam names one rule of the lot, so it is NOT published
                   (EXAM_RULE_WITHOUT_CASE:<the other rules>), before the
                   environment doctor and any build, and nothing is written
  3_declarada      publish_exam.main() with --not-examinable for exactly those
                   rules: EXAM_READY_TO_PUBLISH, the reference package is V4
                   with the sealed declaration, claude_meta publishes only its
                   fingerprint and the list (rule and reason, no case, no note)
  4_T40            the exam branch's T40 (exam_rehearsal.rehearse, the
                   reference run stubbed: it ran in step 3): REHEARSAL_PASS;
                   with a claude_meta list that differs from the sealed copy,
                   REHEARSAL_FAIL:EXAM_RULE_COVERAGE_PUBLIC_MISMATCH
  5_publicados     rule 8: every exam already published on the clone (its
                   public claude_meta only) has no declaration and passes the
                   legacy check of the T40 as before

``light`` runs (RULE_COVERAGE_LIGHT=1) skip the environment-bound parts of
step 3 (local iteration only; the rehearsal job never sets it).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import variant_path_rehearsal as vp  # noqa: E402  (clone, steps' helpers, fixtures)

REQUEST, LOT, VARIANT = vp.REQUEST, vp.LOT, vp.VARIANT
FIXTURES = vp.FIXTURES
LIGHT = os.environ.get("RULE_COVERAGE_LIGHT") == "1"
REASON = "SOLO_NAVEGADOR_REAL"

SUMMARY = {
    "coverage_module": ("0_codigo", "coverage_module"),
    "brief_carries_lot_rules": ("1_brief", "carries_lot_rules"),
    "brief_lot_rules": ("1_brief", "lot_rules"),
    "brief_declaration_argument": ("1_brief", "declaration_argument"),
    "sin_caso_status": ("2_sin_caso", "status"),
    "sin_caso_doctor_calls": ("2_sin_caso", "doctor_calls"),
    "sin_caso_files_written": ("2_sin_caso", "files_written"),
    "declarada_status": ("3_declarada", "status"),
    "declarada_reference_schema": ("3_declarada", "reference_schema"),
    "declarada_meta_not_examinable": ("3_declarada", "meta_not_examinable"),
    "declarada_meta_has_case_or_note": ("3_declarada", "meta_has_case_or_note"),
    "declarada_fingerprint_matches": ("3_declarada", "fingerprint_matches"),
    "t40": ("4_T40", "t40"),
    "t40_altered_meta": ("4_T40", "t40_altered_meta"),
    "publicados_count": ("5_publicados", "count"),
    "publicados_declared": ("5_publicados", "declared"),
    "publicados_legacy_failures": ("5_publicados", "legacy_failures"),
}


def before_the_exam(work: Path) -> list[str]:
    """The clone as main was before the variant's exam: its exam files, its
    registration, task-pack and generated context are removed (not read)."""
    folder = vp.folder(work)
    paths = [p for p in vp.git(work, "ls-files").splitlines()
             if VARIANT in Path(p).name or f"/{VARIANT}/" in f"/{p}"]
    for rel in paths:
        (work / rel).unlink()
    # The lot was not integrated yet: its entry leaves the clone's registry.
    implemented = work / "pilot/registry/implemented.json"
    registry = json.loads(implemented.read_text("utf-8"))
    kept = [e for e in registry["entries"] if not (e.get("request") == REQUEST and e.get("lot") == LOT)]
    if len(kept) != len(registry["entries"]):
        registry["entries"] = kept
        implemented.write_text(json.dumps(registry, ensure_ascii=False, indent=2) + "\n", "utf-8")
        paths.append("pilot/registry/implemented.json#" + REQUEST + "/" + LOT)
    paths += pinned_ficha(work)
    vp.commit(work, f"ensayo CHG-0937: main antes del examen de {VARIANT}")
    assert not (folder / "claude_meta" / f"{VARIANT}.json").exists()
    return sorted(paths)


def pinned_ficha(work: Path) -> list[str]:
    """The ficha the request pinned (A9: effective_rules.json@<sha256>), from
    the clone's history, when main has a later one (v6.3 after req-1364): the
    exam of a request is written against the ficha it was planned with."""
    import re
    analysis = json.loads((vp.folder(work) / "analysis.json").read_text("utf-8"))
    ref = analysis["programming_context_snapshot"]["source_snapshot_inputs"][
        "rule_fixture_provenance"]["effective_rules.json"]
    fixture, digest = re.fullmatch(r"fixture://([a-zA-Z0-9_-]+)/effective_rules\.json@([a-f0-9]{64})",
                                   ref).groups()
    folder = f"analysis/fixtures/{fixture}"
    current = (work / folder / "effective_rules.json").read_bytes()
    if hashlib.sha256(current).hexdigest() == digest:
        return []
    for commit in vp.git(work, "log", "--format=%H", "--", folder + "/effective_rules.json").split():
        raw = subprocess.run(["git", "-C", str(work), "show", f"{commit}:{folder}/effective_rules.json"],
                             capture_output=True, timeout=60).stdout
        if hashlib.sha256(raw).hexdigest() == digest:
            vp.git(work, "rm", "-rq", folder)
            vp.git(work, "checkout", commit, "--", folder)
            return [f"{folder}@{commit[:12]}"]
    raise RuntimeError("REHEARSAL_RULE_COVERAGE_PINNED_FICHA_NOT_FOUND")


def lot_rules(work: Path) -> list[str]:
    return sorted(vp.lot_row(work)["requirement_ids"])


def step_brief(p, work: Path, ctx: dict) -> None:
    from pilot.orchestrator import examiner_brief
    lot = vp.lot_row(work)
    try:
        brief = examiner_brief.build_brief(work, REQUEST, VARIANT, lot["write_paths"],
                                           lot["requirement_ids"], issue=1380)
    except Exception as exc:
        p.done("1_brief", False, status=vp.code(exc))
    coverage = brief.get("rule_coverage") or {}
    argument = (coverage.get("declaration") or {}).get("argument", "")
    # Recorded, not a stop: main's brief has no declaration, and the next
    # step shows what main then publishes.
    p.done("1_brief", True, carries_lot_rules=coverage.get("requirement_ids") == lot_rules(work),
           lot_rules=len(coverage.get("requirement_ids") or []),
           declaration_argument=argument.split(" ", 1)[0], reasons=sorted(coverage.get("reasons") or {}))


def publish(work: Path, scratch: Path, tmp: Path, extra: list[str]) -> dict:
    """publish_exam.main() itself on the clone (its ROOT): only the encryption
    is replaced ("age" copies, no key exists here)."""
    from pilot.orchestrator import publish_exam as pe
    reference = tmp / ("ref-" + hashlib.sha256(" ".join(extra).encode()).hexdigest()[:8])
    shutil.copytree(FIXTURES / "ref", reference)
    python = vp.LF_PYTHON if Path(vp.LF_PYTHON).exists() else sys.executable
    argv = ["publish_exam.py", "--task", VARIANT, "--request", REQUEST,
            "--script", str(FIXTURES / "exam.py"), "--trace", str(FIXTURES / "trace.json"),
            "--family", vp.lot_row(work)["area"].lower(), "--version", "v1", "--timeout", "600",
            "--worktree", str(scratch), "--reference", str(reference),
            "--mutants", str(FIXTURES / "mut"), "--python", python,
            "--derived-from", "ensayo sintético CHG-0937 (no es un examen)", *extra]
    written: dict = {}
    doctor = []
    real_doctor = pe.environment_doctor

    def copy_encrypt(raw, recipient, identity, out):
        out.write_bytes(raw)
        written[out.name] = hashlib.sha256(raw).hexdigest()

    def counted_doctor(*a, **k):
        doctor.append(1)
        return None if LIGHT else real_doctor(*a, **k)

    from pilot.orchestrator import request_lifecycle as lifecycle
    real_open = lifecycle.require_open
    today: list[str] = []
    answers: dict[str, str] = {}

    def open_before_the_exam(request, api, **kw):
        """The real check runs and its answer today is recorded (req-1364 is
        closed now); the rehearsal stands for the moment before the exam, when
        the request was open, so it does not stop here."""
        # CHG-1011: one real read per request; later checks reuse its answer.
        if request not in answers:
            try:
                real_open(request, api, **kw)
                answers[request] = "REQUEST_OPEN"
            except Exception as exc:
                answers[request] = vp.code(exc)
        today.append(answers[request])

    stubs = [patch.object(sys, "argv", argv), patch.object(pe, "encrypt_roundtrip", side_effect=copy_encrypt),
             patch.object(pe, "environment_doctor", side_effect=counted_doctor),
             patch.object(lifecycle, "require_open", side_effect=open_before_the_exam)]
    if LIGHT:
        stubs += [patch.object(pe, "visible_preflight", return_value=0),
                  patch.object(pe, "exercise_v2", return_value={"results": [{}, {}], "reference_seconds": 0}),
                  patch.object(pe, "time_budget", return_value=None)]
    out = io.StringIO()
    for s in stubs:
        s.start()
    try:
        with redirect_stdout(out):
            rc = pe.main()
    finally:
        for s in stubs:
            s.stop()
    lines = out.getvalue().strip().splitlines() or [""]
    try:
        result = json.loads(lines[-1])
    except ValueError:
        result = {"status": lines[-1]}
    return {"rc": rc, "status": str(result.get("status")), "files_written": sorted(written),
            "doctor_calls": len(doctor), "result": result, "request_state_today": today}


def step_without_case(p, work: Path, scratch: Path, tmp: Path, ctx: dict) -> None:
    run = publish(work, scratch, tmp, [])
    status = run["status"]
    prefix = "EXAM_RULE_WITHOUT_CASE:"
    missing = sorted(status[len(prefix):].split(",")) if status.startswith(prefix) else []
    ctx["missing"] = missing
    named = sorted(set(lot_rules(work)) - set(missing))
    p.done("2_sin_caso", run["rc"] != 0 and bool(missing) and len(named) >= 1
           and run["doctor_calls"] == 0 and run["files_written"] == [],
           status=status.split(":", 1)[0], missing=len(missing), named_by_the_exam=named,
           doctor_calls=run["doctor_calls"], files_written=run["files_written"],
           request_state_today=run["request_state_today"])


def step_declared(p, work: Path, scratch: Path, tmp: Path, ctx: dict) -> None:
    sys.path.insert(0, str(work / "pilot/worker_v08"))
    import exam_rule_coverage as erc
    declaration = tmp / "not_examinable.json"
    declaration.write_text(json.dumps({
        "schema_version": erc.DECLARATION_VERSION,
        "rules": {req: {"reason": REASON, "note": "ensayo sintético CHG-0937"} for req in ctx["missing"]}}),
        "utf-8")
    run = publish(work, scratch, tmp, ["--not-examinable", str(declaration)])
    holdouts = work / "pilot/holdouts"
    try:
        package = json.loads((holdouts / f"{VARIANT}.reference.json.age").read_text("utf-8"))
        meta = json.loads((vp.folder(work) / "claude_meta" / f"{VARIANT}.json").read_text("utf-8"))
    except (OSError, ValueError) as exc:
        p.done("3_declarada", False, status=run["status"], error=vp.code(exc))
    listed = meta.get("not_examinable") or []
    leaks = any(set(row) - {"requirement_id", "reason"} for row in listed)
    sealed = package.get("rule_coverage")
    matches = sealed is not None and meta.get("rule_coverage_sha256") == erc.fingerprint(sealed)
    ctx["meta"] = meta
    p.done("3_declarada", run["rc"] == 0 and run["status"] == "EXAM_READY_TO_PUBLISH"
           and package.get("schema_version") == "LF_EXAM_REFERENCE_V4" and matches and not leaks
           and sorted(r["requirement_id"] for r in listed) == ctx["missing"],
           status=run["status"], reference_schema=package.get("schema_version"),
           meta_not_examinable=len(listed), meta_has_case_or_note=leaks, fingerprint_matches=matches,
           files_written=run["files_written"], mutants_killed=run["result"].get("mutants_killed"))


def t40(work: Path, control: Path, tmp: Path, name: str) -> str:
    from pilot.worker_v08 import exam_rehearsal as rh
    import native_exam_control as c
    import programming_agent_runner.worker_oracle as wo
    saved = list(sys.path)
    stubs = [patch.object(c, "run_reference", return_value={"status": "PASS", "reason": "STUB"}),
             patch.object(wo, "load_hidden_oracle", return_value=object())]
    for s in stubs:
        s.start()
    try:
        return rh.rehearse(control, work, VARIANT, tmp / name, vp.fake_age(tmp), vp.KEY)
    except Exception as exc:
        return "ERROR:" + vp.code(exc)
    finally:
        sys.path[:] = saved
        for s in stubs:
            s.stop()


def step_t40(p, work: Path, tmp: Path, ctx: dict) -> None:
    control = tmp / "control-main"
    vp.git(work, "worktree", "add", "-q", "--detach", str(control), "HEAD")
    vp.commit(work, f"exam({VARIANT}): examen sintético (ensayo CHG-0937)")
    verdict = t40(work, control, tmp, "private-t40")
    meta_path = vp.folder(work) / "claude_meta" / f"{VARIANT}.json"
    altered = dict(ctx["meta"], not_examinable=ctx["meta"]["not_examinable"][1:])
    meta_path.write_text(json.dumps(altered, ensure_ascii=False, indent=2) + "\n", "utf-8")
    vp.commit(work, "ensayo CHG-0937: claude_meta alterado")
    altered_verdict = t40(work, control, tmp, "private-t40-altered")
    p.done("4_T40", str(verdict).startswith("REHEARSAL_PASS")
           and altered_verdict == "REHEARSAL_FAIL:EXAM_RULE_COVERAGE_PUBLIC_MISMATCH",
           t40=(str(verdict).split() or [""])[0], t40_altered_meta=altered_verdict, reference_run="STUB")


def step_published(p, work: Path) -> None:
    """Rule 8: exams published before keep their controls (public metadata)."""
    from pilot.worker_v08 import exam_rehearsal as rh
    import exam_rule_coverage as erc
    from pilot.config.project_config import storage_path
    metas = sorted(storage_path("requests_root", root=work).glob("*/claude_meta/*.json"))
    tasks = [m.stem for m in metas if m.stem != VARIANT]
    declared = [t for t in tasks if erc.declared_in_meta(rh.public_meta(work, t))]
    failures = [t for t in tasks if rh.legacy_rule_coverage_failure(work, t) is not None]
    p.done("5_publicados", bool(tasks) and not declared and not failures,
           count=len(tasks), declared=declared, legacy_failures=failures)


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    facts: dict = {"writes_sent": 0, "light": LIGHT}
    status = "REHEARSAL_RULE_COVERAGE_DONE"
    before = vp.git(tree, "status", "--porcelain")
    path = vp.Path_()
    tmp = Path(tempfile.mkdtemp(prefix="lf-rule-coverage-"))
    try:
        if not os.environ.get("GH_TOKEN", ""):
            raise RuntimeError("REHEARSAL_RULE_COVERAGE_TOKEN_MISSING")
        os.environ.setdefault("GITHUB_REPOSITORY", vp.REPO)
        work = vp.clone(tree, tmp / "work")
        os.chdir(work)
        for sub in ("vendor/programming-agent/src", "pilot/worker_v08", "pilot/orchestrator", "pilot", ""):
            sys.path.insert(0, str(work / sub) if sub else str(work))
        facts["removed_before_the_exam"] = before_the_exam(work)
        scratch = vp.clone(work, tmp / "main")
        present = (work / "pilot/worker_v08/exam_rule_coverage.py").is_file()
        path.steps["0_codigo"] = {"ok": True, "coverage_module": "PRESENT" if present else "ABSENT"}
        ctx: dict = {}
        try:
            step_brief(path, work, ctx)
            step_without_case(path, work, scratch, tmp, ctx)
            step_declared(path, work, scratch, tmp, ctx)
            step_t40(path, work, tmp, ctx)
            step_published(path, work)
        except vp.Stop:
            pass
    except Exception as exc:
        status = "REHEARSAL_RULE_COVERAGE_ERROR"
        facts["error"] = f"{type(exc).__name__}:{exc}"[:300]
        facts["traceback"] = traceback.format_exc()[-3000:]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    facts.update(reached=path.reached, stopped_at=path.stopped_at)
    for name, row in path.steps.items():
        facts[name] = row
    for fact, (step, key) in SUMMARY.items():
        facts[fact] = (path.steps.get(step) or {}).get(key)
    facts["tree_clean"] = vp.git(tree, "status", "--porcelain") == before
    facts["status"] = status
    out.write_text(json.dumps({"status": status, "facts": facts}, ensure_ascii=False, sort_keys=True,
                              indent=1, default=str) + "\n", "utf-8")
    print(json.dumps({"status": status, "reached": path.reached, "stopped_at": path.stopped_at},
                     sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
