#!/usr/bin/env python3
"""T0 — Intervention report for one request (pedido).

Deterministic, evidence-only. It reads git history (and optionally GitHub
label events) and classifies every change that belongs to a request:

  AUTOMATIC          produced by github-actions[bot] (route machinery)
  ALLOWED_HUMAN      the request text itself (pilot/runs/<p>/request.md)
  EXAMINER_EXPECTED  independent examiner material (encrypted exams, their
                     metadata, visible checks) committed by the examiner
  INTERVENTION       anything else committed by a person or a chat agent
                     (Paulo/GPT share the same GitHub identity; Claude has its own)

It never trusts what an agent declares: only who committed which path.
Output: JSON (--out) and Markdown (--markdown) with
``INTERVENCION_MANUAL: SI|NO|UNKNOWN`` and the terminal evidence projection.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from urllib.parse import urlencode
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
CLAUDE_EMAIL = "noreply@anthropic.com"

# Specific findings first; the first matching rule wins.
FINDINGS = [
    ("pilot/runs/{p}/planning_fixture.json", "MANUAL_LOT_DIVISION",
     "División en lotes / áreas / rutas escrita a mano (fixture simulado)"),
    ("pilot/runs/{p}/owner_area_decision.json", "MANUAL_AREA_DECISION",
     "Decisión manual de área (owner)"),
    ("pilot/runs/{p}/templates/*", "MANUAL_TASK_TEMPLATE",
     "Plantilla de tarea escrita a mano"),
    ("pilot/orchestrator/chain_plans/{p}.json", "MANUAL_CHAIN_PLAN",
     "Plan de cadena escrito a mano"),
    ("pilot/worker_v08/native_tasks/*", "MANUAL_REGISTRATION",
     "Registro de tarea ejecutado a mano (no por la ruta)"),
    (".lf/worker-context/*", "MANUAL_REGISTRATION",
     "Contexto de tarea registrado a mano"),
    ("pilot/runs/{p}/proposal_requests/*", "MANUAL_REGISTRATION",
     "Paquete de tarea exportado a mano"),
    ("pilot/runs/{p}/analysis.json", "MANUAL_COMMIT_OF_GENERATED",
     "Salida de Análisis/planificación comiteada a mano (no por la ruta)"),
    ("pilot/runs/{p}/state.json", "MANUAL_COMMIT_OF_GENERATED",
     "Estado del pedido comiteado a mano"),
    ("pilot/runs/{p}/lots.json", "MANUAL_COMMIT_OF_GENERATED",
     "Lotes comiteados a mano"),
    ("*_SPEC.md", "MANUAL_CONTRACT", "Contrato/especificación escrita a mano"),
    ("contracts/*.openapi.yaml", "MANUAL_CONTRACT",
     "OpenAPI escrito a mano fuera de la ruta gobernada"),
    ("*/src/test/*", "MANUAL_TEST_EDIT", "Test existente modificado a mano"),
    ("*pom.xml", "MANUAL_BASE_PREP", "Dependencias/build preparados a mano"),
    ("*package.json", "MANUAL_BASE_PREP", "Dependencias/build preparados a mano"),
    ("*application.properties", "MANUAL_BASE_PREP", "Configuración preparada a mano"),
    ("*.env.example", "MANUAL_BASE_PREP", "Configuración de ejemplo preparada a mano"),
    ("db/README.md", "MANUAL_BASE_PREP", "Estructura base preparada a mano"),
    ("*/src/main/*", "MANUAL_CODE", "Código de la aplicación escrito a mano"),
    ("frontend/src/*", "MANUAL_CODE", "Código de la aplicación escrito a mano"),
    ("db/migration/*", "MANUAL_CODE", "Migración escrita a mano"),
]
EXAMINER = ["pilot/holdouts/*", "pilot/runs/{p}/claude_meta/*", "*/visible-tests/*"]
IGNORED = ["standards/CAMBIOS.md", "standards/changes/*", "pilot/runs/*/INTERVENTION_REPORT.*",
           "pilot/runs/*/H_REPORT.md", "pilot/runs/*/evidence/*"]
# Route tooling built while running a request: reported apart, not counted
# as an intervention in the request itself (it is development of the route).
TOOLING = [".github/workflows/*", "pilot/orchestrator/*.py", "pilot/worker_v08/*.py",
           "pilot/*.py", "standards/tools/*"]


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True,
                          capture_output=True, text=True).stdout


def actor(email: str, name: str) -> str:
    if email == BOT_EMAIL or name == "github-actions[bot]" or name == "sandbox-train[bot]":
        return "BOT"
    if email == CLAUDE_EMAIL:
        return "CLAUDE"
    return "PAULO_O_GPT"


def tasks_of(p: str, rev: str) -> list[str]:
    names = set()
    base = f"pilot/runs/{p}/"
    for path in git("ls-tree", "-r", "--name-only", rev, base).split():
        m = re.match(re.escape(base) + r"(?:claude_meta|templates|proposal_requests)/([a-z0-9_-]+)\.", path)
        if m:
            names.add(m.group(1))
    try:
        plan = json.loads(git("show", f"{rev}:pilot/orchestrator/chain_plans/{p}.json"))
        for lot in plan.get("lots", plan.get("tasks", [])):
            if isinstance(lot, dict) and isinstance(lot.get("task_name"), str):
                names.add(lot["task_name"])
    except subprocess.CalledProcessError:
        pass
    return sorted(n for n in names if SLUG.fullmatch(n))


def write_paths(p: str, tasks: list[str], rev: str) -> list[str]:
    out = set()
    try:
        for lot in json.loads(git("show", f"{rev}:pilot/runs/{p}/lots.json")).get("lots", []):
            out.update(x for x in lot.get("write_paths", []) if isinstance(x, str) and "*" not in x)
    except (subprocess.CalledProcessError, ValueError):
        pass
    for t in tasks:
        try:
            spec = json.loads(git("show", f"{rev}:pilot/worker_v08/native_tasks/{t}.json"))["task_spec"]
            out.update(x for x in spec.get("write_path_patterns", []) if isinstance(x, str) and "*" not in x)
        except (subprocess.CalledProcessError, ValueError, KeyError):
            pass
    return sorted(out)


def scope_paths(p: str, tasks: list[str], rev: str = "HEAD") -> list[str]:
    # Shared implementation ledger is generated by CP3.6, not by an owner.
    # Include its commits so the audit records the bot's work as AUTOMATIC,
    # rather than silently omitting the automatic registry publication.
    paths = [f"pilot/runs/{p}/", f"pilot/orchestrator/chain_plans/{p}.json",
             "pilot/registry/implemented.json"] + write_paths(p, tasks, rev)
    for t in tasks:
        paths += [f"pilot/worker_v08/native_tasks/{t}.json", f"pilot/holdouts/{t}.oracle.json.age",
                  f".lf/worker-context/{t}/", f"pilot/holdouts/{t}.reference.json.age",
                  f"pilot/native_proposals/{t}.json", f"pilot/worker_v08/route_migrations/{t}.json",
                  *(f"pilot/worker_v08/{kind}/{t}.json" for kind in
                    ("examiner_defects", "intake_defects", "route_tool_defects")),
                  *(f"pilot/worker_v08/{kind}/{t}/" for kind in
                    ("examiner_defects", "intake_defects", "route_tool_defects"))]
    return paths


def classify(path: str, who: str, p: str) -> tuple[str, str, str]:
    pat = lambda x: x.replace("{p}", p)
    if any(fnmatch.fnmatch(path, pat(x)) for x in IGNORED):
        return "IGNORED", "", ""
    if path == f"pilot/runs/{p}/request.md":
        return "ALLOWED_HUMAN", "REQUEST", "Texto del pedido"
    if path == f"pilot/runs/{p}/request_meta.json" and who == "BOT":
        return "AUTOMATIC", "REQUEST_PROVENANCE", "Procedencia del issue registrada por el bot"
    if any(fnmatch.fnmatch(path, pat(x)) for x in EXAMINER) and who in ("CLAUDE", "BOT"):
        return "EXAMINER_EXPECTED", "EXAMINER", "Material del examinador independiente"
    if who == "BOT":
        return "AUTOMATIC", "ROUTE", "Producido por la ruta"
    if re.fullmatch(r"pilot/native_proposals/[a-z][a-z0-9_-]{0,31}[.]json", path):
        return "CONSTRUCTOR_EXPECTED", "PROPOSAL", "Propuesta nativa prevista; no acredita aprobación"
    if any(fnmatch.fnmatch(path, x) for x in TOOLING):
        return "TOOLING", "ROUTE_TOOLING_CHANGE", "Cambio de herramientas de la ruta (no cuenta para el pedido)"
    for rule, code, desc in FINDINGS:
        if fnmatch.fnmatch(path, pat(rule)):
            return "INTERVENTION", code, desc
    return "INTERVENTION", "MANUAL_OTHER", "Otro cambio manual dentro del pedido"


def collect(p: str, rev: str, extra_tasks=()) -> dict:
    tasks = sorted(set(tasks_of(p, rev)) | set(extra_tasks))
    roots = scope_paths(p, tasks, rev)
    # Time-bound the request: only from the commit that introduced its request.md.
    first = git("log", rev, "--diff-filter=A", "--format=%H", "--", f"pilot/runs/{p}/request.md").split()
    if not first:
        raise SystemExit("REQUEST_NOT_FOUND")
    window = f"{first[-1]}^..{rev}"
    log = git("log", window, "--no-merges", "--format=%x1e%H%x1f%an%x1f%ae%x1f%s", "--name-only",
              "--", *roots)
    commits = []
    for chunk in log.split("\x1e"):
        if not chunk.strip():
            continue
        head, _, files = chunk.partition("\n")
        sha, name, email, subject = head.split("\x1f", 3)
        commits.append((sha, name, email, subject))
    rows = []
    scoped_commits = []
    missing = []
    requester = None
    try:
        meta = json.loads(git("show", f"{rev}:pilot/runs/{p}/request_meta.json"))
        if (p == f"req-{meta['issue']}" and
                isinstance(meta["author"], str) and meta["author"]):
            requester = meta["author"]
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError):
        pass
    for sha, name, email, subject in commits:
        who = actor(email, name)
        files = git("show", "--no-renames", "--name-only", "--format=", sha).split()
        ledger = "pilot/registry/implemented.json"
        own = any(path != ledger and any(
            path == root or (root.endswith("/") and path.startswith(root))
            for root in roots) for path in files)
        if ledger in files and not own:
            # The shared ledger also changes for unrelated requests. Only
            # its own entry delta belongs to this report.
            try:
                if _ledger_entries(p, sha) == _ledger_entries(p, sha + "^"):
                    continue
            except (ValueError, KeyError, TypeError, subprocess.CalledProcessError):
                missing.append("LEDGER_DELTA_UNRESOLVED:" + sha)
                continue
        foreign = any(path.startswith("pilot/runs/") and not
                      path.startswith(f"pilot/runs/{p}/") for path in files)
        explicit = any(path.startswith(f"pilot/runs/{p}/") or
                       any(path == root or (root.endswith("/") and path.startswith(root))
                           for root in roots if root.startswith((".lf/", "pilot/worker_v08/", "pilot/holdouts/", "pilot/native_proposals/")))
                       for path in files)
        if foreign and not explicit:
            continue
        scoped_commits.append(sha)
        # Preserve related base preparation in the same in-scope commit;
        # do not attribute another request's explicit files to this one.
        for path in files:
            if not own and path != ledger:
                continue
            if foreign and path.startswith("pilot/runs/") and not path.startswith(f"pilot/runs/{p}/"):
                continue
            if foreign and not any(path == root or
                                   (root.endswith("/") and path.startswith(root))
                                   for root in roots):
                missing.append("MIXED_REQUEST_COMMIT:" + sha)
                continue
            verdict, code, desc = classify(path, who, p)
            if verdict == "IGNORED":
                continue
            row = {"commit": sha, "actor": who, "subject": subject[:120], "path": path,
                   "verdict": verdict, "code": code, "description": desc}
            if path == f"pilot/runs/{p}/request.md" and who == "BOT" and requester:
                row["requester"] = requester
            rows.append(row)
    return {"tasks": tasks, "scope_roots": roots, "rows": rows,
            "commits": scoped_commits, "missing": sorted(set(missing))}


def _ledger_entries(p, rev):
    path = "pilot/registry/implemented.json"
    if path not in git("ls-tree", "-r", "--name-only", rev, "--", path).splitlines():
        return []
    value = json.loads(git("show", f"{rev}:{path}"))
    if not isinstance(value.get("entries"), list):
        raise ValueError("LEDGER_INVALID")
    return [row for row in value["entries"] if row.get("request") == p]


# F1.D: read-only projections into the existing T0 report. No authority,
# dispatch, new registry, or replacement for the CP3.7 evidence envelope.
_READ_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError,
                subprocess.SubprocessError)
_WORKFLOWS = ("worker-native.yml", "exam-rehearsal.yml", "sandbox-train.yml",
              "ci.yml", "t7-request.yml")


def _platform_actor(value):
    if not isinstance(value, dict) or not isinstance(value.get("login"), str) or not value["login"]:
        raise ValueError("ACTOR_UNRESOLVED")
    if value.get("type") not in ("User", "Bot"):
        raise ValueError("ACTOR_TYPE_UNRESOLVED")
    return value["login"], value["type"] == "Bot"


def _branch_task(branch, tasks):
    from pilot.native_registration_family import registration_family
    family, task = registration_family(branch)
    if family in ("registration", "auxiliary"):
        return task if task in tasks else None
    for task in tasks:
        if (branch in ("exam/" + task, "lf/exam/" + task, "lf/native-proposal/" + task)
                or re.fullmatch(r"lf/native-integration/" + re.escape(task) + r"-run-[1-9][0-9]*", branch)
                or re.fullmatch(r"lf/exam-retire/" + re.escape(task) + r"-[0-9a-f]{12}", branch)):
            return task
    return None


def prs_in_scope(p, data, rev, api, start, end):
    """Complete bounded PR inventory, including failed and unmerged attempts.
    Bind generated branch families or a request-scoped commit, not PR titles.
    """
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    from pilot.orchestrator.pg06_baseline import REPO
    found, missing = [], []
    commits = set(data["commits"])
    for pr in _paged(api, "pulls?state=all&sort=created&direction=desc"):
        try:
            if _stamp(pr["created_at"]) > end or (pr.get("closed_at") and _stamp(pr["closed_at"]) < start):
                continue
            head = pr["head"]
            branch = head["ref"]
            direct = (branch == "lf/request/" + p or
                      re.fullmatch(r"lf/(?:generated-t7|chain-complete|chain-blocked|chain-terminal|evidence)/"
                                   + re.escape(p) + r"-[0-9a-f]{12}", branch) is not None)
            bound_task = _branch_task(branch, data["tasks"])
            if not direct and bound_task is None and head["sha"] not in commits:
                continue
            if ((head.get("repo") or {}).get("full_name") != REPO
                    or (pr["base"].get("repo") or {}).get("full_name") != REPO
                    or pr["base"].get("ref") != "main" or type(pr["number"]) is not int):
                raise ValueError("PR_PROVENANCE_UNRESOLVED")
            found.append({"number": pr["number"], "head": head["sha"], "branch": branch,
                          "task": bound_task, "created_at": pr["created_at"]})
        except _READ_ERRORS:
            missing.append("PR_INVENTORY_ROW_UNRESOLVED")
    return found, sorted(set(missing))


def label_events(prs, *, api, start, end, request_issue=None):
    """Retain platform event IDs and times, including human Ready and unlabel.
    A normal owner approval is visible but not misrepresented as a rescue.
    """
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    out = []
    targets = [(row["number"], "pr") for row in prs]
    if request_issue is not None:
        targets.append((request_issue, "issue"))
    for number, kind in targets:
        try:
            events = _paged(api, f"issues/{number}/events")
        except _READ_ERRORS:
            out.append({kind: number, "verdict": "UNKNOWN", "code": "LABEL_EVENTS_UNAVAILABLE"})
            continue
        for e in events:
            action = e.get("event")
            label = (e.get("label") or {}).get("name")
            relevant = (kind == "pr" and (action in ("ready_for_review", "convert_to_draft")
                        or (action in ("labeled", "unlabeled") and label == "ready-to-merge")))
            relevant = relevant or (kind == "issue" and
                        (action in ("closed", "reopened") or
                         (action in ("labeled", "unlabeled") and label == "lf-request-blocked")))
            if not relevant:
                continue
            try:
                timestamp = _stamp(e["created_at"])
                if not start <= timestamp <= end:
                    continue
                login, bot = _platform_actor(e["actor"])
                governance = kind == "pr" and action in ("ready_for_review", "labeled")
                code = ("MANUAL_LABEL" if action == "labeled" else
                        "MANUAL_READY" if action == "ready_for_review" else
                        "MANUAL_STATE_EVENT")
                out.append({kind: number, "event_id": e["id"], "event": action,
                            "label": label, "actor": login, "created_at": e["created_at"],
                            "verdict": "AUTOMATIC" if bot else "INTERVENTION",
                            "category": "GOVERNANCE" if governance else "OPERATIVE",
                            "code": "" if bot else code,
                            "source_ref": f"issues/events/{e['id']}"})
            except _READ_ERRORS:
                out.append({kind: number, "event_id": e.get("id"), "verdict": "UNKNOWN",
                            "code": "LABEL_EVENT_UNRESOLVED"})
    return out


def _merge_time(sha, api):
    from pilot.orchestrator.request_lifecycle import _stamp
    from pilot.orchestrator.pg06_baseline import REPO
    parents = git("show", "-s", "--format=%P", sha).split()
    title = git("show", "-s", "--format=%s", sha).strip()
    match = re.fullmatch(r"Merge PR #([1-9][0-9]*) via sandbox-train", title)
    if len(parents) != 2 or match is None:
        raise ValueError("MERGE_IDENTITY_UNRESOLVED")
    number = int(match.group(1))
    pr = api(f"pulls/{number}")
    if (pr.get("number") != number or pr.get("merged") is not True
            or pr.get("merge_commit_sha") != sha or pr["head"]["sha"] != parents[1]
            or pr["base"]["ref"] != "main"
            or pr["base"]["repo"]["full_name"] != REPO
            or pr["head"]["repo"]["full_name"] != REPO):
        raise ValueError("MERGE_PLATFORM_UNRESOLVED")
    _stamp(pr["merged_at"])
    return {"sha": sha, "pr": number, "merged_at": pr["merged_at"],
            "source_ref": f"pulls/{number}"}


def terminal_projection(p, rev, freeze, api):
    from pilot.orchestrator.request_finalize import (
        MainView, lot_registry, evidence_records, verified_report,
        terminal_outcome, read_state, request_path, decode)
    from pilot.orchestrator.request_lifecycle import _stamp
    projection = {"stage": "UNATTESTED", "observed_stage": None, "planned_count": None,
                  "integrated_count": None, "lots": [], "report_sha256": None,
                  "exhaustion": None, "missing": [], "times": {}}
    if not re.fullmatch(r"req-[1-9][0-9]*", p):
        projection["missing"].append("LEGACY_TERMINAL_UNATTESTED")
        return projection
    cutoff = freeze.get("exercise_end_sha", rev)
    view = MainView(ROOT, api, cutoff)
    try:
        ids, merged = lot_registry(view, p)
        state = read_state(view, p)
        projection["observed_stage"] = state.get("stage")
        if ids is None:
            raise ValueError("PLAN_MISSING")
        projection.update(planned_count=len(ids), integrated_count=len(merged))
        registry = decode(view.read("pilot/registry/implemented.json")) if merged else {"entries": []}
        for lot in ids:
            row = {"lot_id": lot, "merge_sha": merged.get(lot),
                   "implementation": "NOT_INTEGRATED", "cp37": "NOT_APPLICABLE_NO_MERGE"}
            if lot in merged:
                row["implementation"] = next(e["status"] for e in registry["entries"]
                                             if e.get("request") == p and e.get("lot") == lot)
                try:
                    evidence = evidence_records(view, p, [lot], merged)[0]
                    row.update(cp37="CANDIDATE_ONLY" if evidence["complete"] else "BLOCKED_EVIDENCE_INCOMPLETE",
                               evidence_sha256=evidence["evidence_sha256"],
                               stages={k: v["status"] for k, v in sorted(evidence["stages"].items())},
                               evidence_ref=f"{request_path(p)}/evidence/{lot}-{merged[lot][:12]}.json")
                except _READ_ERRORS:
                    row["cp37"] = "UNATTESTED"
                    projection["missing"].append("CP37_EVIDENCE_UNRESOLVED:" + lot)
            projection["lots"].append(row)
        outcome = terminal_outcome(view, p)
        if outcome is None:
            projection["stage"] = "NONTERMINAL_OBSERVED"
        elif (freeze.get("intake_merge_sha") and freeze.get("exercise_end_sha") == cutoff
              and not any(x.startswith("F1C_TERMINAL_") for x in freeze.get("missing", []))):
            projection["stage"] = outcome["stage"]
            projection["terminal_fingerprint"] = outcome["fingerprint"]
            projection["report_sha256"] = verified_report(view, p, ids, merged)
            projection["report_ref"] = request_path(p) + "/H_REPORT.md"
            projection["exhaustion"] = state.get("terminal", {}).get("exhaustion")
        else:
            projection["missing"].append("TERMINAL_AUTHORITY_UNRESOLVED")
    except _READ_ERRORS + (StopIteration,):
        projection["missing"].append("TERMINAL_OR_REGISTRY_UNRESOLVED")
    if api is None or not freeze.get("intake_merge_sha"):
        projection["missing"].append("PLATFORM_TIMES_UNAVAILABLE")
        return projection
    try:
        meta = decode(MainView(ROOT, api, freeze["intake_merge_sha"]).read(
            request_path(p) + "/request_meta.json"))
        issue = api(f"issues/{int(p[4:])}")
        from pilot.orchestrator.issue_intake import metadata
        if metadata(issue) != meta:
            raise ValueError("ISSUE_PROVENANCE_UNRESOLVED")
        intake = _merge_time(freeze["intake_merge_sha"], api)
        end = _merge_time(cutoff, api)
        created, accepted, stopped = (_stamp(meta["date"]), _stamp(intake["merged_at"]),
                                       _stamp(end["merged_at"]))
        if not created <= accepted <= stopped:
            raise ValueError("TIME_ORDER_UNRESOLVED")
        times = {"issue_created_at": meta["date"], "issue_ref": f"issues/{meta['issue']}",
                 "intake": intake, "observed_end": end,
                 "issue_to_intake_seconds": int((accepted - created).total_seconds())}
        if projection["stage"] in ("CHAIN_COMPLETE_VERIFIED", "FAILED_FINAL", "CANCELLED_FINAL"):
            times.update(issue_to_terminal_seconds=int((stopped - created).total_seconds()),
                         intake_to_terminal_seconds=int((stopped - accepted).total_seconds()))
        projection["times"] = times
    except _READ_ERRORS:
        projection["missing"].append("PLATFORM_TIMES_UNRESOLVED")
    return projection


def _native_artifacts(run, task, seal, api, archive_reader, end):
    """Only the existing public Actions artifacts; no patch, exam or private receipt.
    Incremental native API cost is not a subscription bill or exercise total.
    """
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    from pilot.orchestrator.native_verified_integration import extract_exact_zip_bundle
    from pilot.orchestrator.request_finalize import decode
    from native_run_history import _recognized_run
    result = {"attempt_evidence": "UNATTESTED", "incremental_api_usd": None, "refs": []}
    if run["run_attempt"] != 1 or archive_reader is None:
        return result
    inventory = []

    def read(name, expected):
        matches = [a for a in inventory if a.get("name") == name]
        if not matches:
            return None
        if len(matches) != 1:
            raise ValueError("DUPLICATE_ARTIFACT")
        a = matches[0]
        binding = a["workflow_run"]
        if (a.get("expired") is not False or type(a.get("id")) is not int
                or binding["id"] != run["id"] or binding["head_sha"] != run["head_sha"]
                or binding["repository_id"] != run["repository"]["id"]
                or binding["head_repository_id"] != run["repository"]["id"]
                or binding["head_branch"] != "main"
                or not _stamp(run["created_at"]) <= _stamp(a["created_at"]) <= end):
            raise ValueError("ARTIFACT_PROVENANCE_UNRESOLVED")
        path = f"actions/artifacts/{a['id']}/zip"
        raw = archive_reader(path)
        if a.get("digest") != "sha256:" + hashlib.sha256(raw).hexdigest():
            raise ValueError("ARTIFACT_DIGEST_UNRESOLVED")
        files = extract_exact_zip_bundle(raw, expected)
        result["refs"].append({"name": name, "artifact_id": a["id"], "digest": a["digest"],
                               "source_ref": path})
        return {k: decode(v) for k, v in files.items()}

    try:
        inventory = _paged(api, f"actions/runs/{run['id']}/artifacts", "artifacts")
        proof = read("native-attempt-proof", {"attempt-proof.json": 4096})
        no_attempt = read("native-no-attempt", {"no-attempt.json": 4096})
        if bool(proof) == bool(no_attempt):
            raise ValueError("ATTEMPT_EVIDENCE_AMBIGUOUS_OR_MISSING")
        if no_attempt:
            marker = no_attempt["no-attempt.json"]
            if (set(marker) != {"schema_version", "task_id", "run_id", "attempt", "reason"}
                    or marker["schema_version"] != "LF_NATIVE_NO_ATTEMPT_V1"
                    or marker["task_id"] != task or marker["run_id"] != run["id"]
                    or type(marker["attempt"]) is not int or not 1 <= marker["attempt"] <= 3
                    or marker["reason"] not in ("PRE_ATTEMPT", "EXAMINER_CONTROL")):
                raise ValueError("NO_ATTEMPT_PROOF_MISMATCH")
            result.update(attempt_evidence="NO_ATTEMPT_MARKER", attempt=marker["attempt"],
                          reason=marker["reason"])
            return result
        row = proof["attempt-proof.json"]
        if (set(row) != {"task_id", "attempt", "task_pack_sha256", "run_id"}
                or row["task_id"] != task or row["run_id"] != run["id"]
                or type(row["attempt"]) is not int or not 1 <= row["attempt"] <= 3
                or not _SHA64.fullmatch(row["task_pack_sha256"])
                or not _recognized_run(run, task, attempt=row["attempt"] if run["event"] == "workflow_dispatch" else None)
                or seal is None or row["task_pack_sha256"] != seal.get("task_pack_sha256")):
            raise ValueError("ATTEMPT_PROOF_MISMATCH")
        result.update(attempt_evidence="PROOF_OBSERVED_NOT_EFFECTIVE_BUDGET", attempt=row["attempt"],
                      task_pack_sha256=row["task_pack_sha256"])
        bundle = read("native-visible-feedback-and-cost",
                      {"status.json": 32000, "feedback.json": 32000, "cost.json": 32000})
        if bundle is None:
            return result
        status, cost = bundle["status.json"], bundle["cost.json"]
        if (status.get("schema_version") != "LF_NATIVE_RESULT_SUMMARY_V1"
                or status.get("task_id") != task or status.get("attempt") != row["attempt"]
                or status.get("task_pack_sha256") != row["task_pack_sha256"]
                or status.get("production_authority") is not False
                or status.get("receipt_authenticated") is not False
                or cost != {"schema_version": "LF_NATIVE_INCREMENTAL_API_COST_V1",
                            "cost_scope": "incremental_api", "real_api_usage": False,
                            "api_calls": 0, "total_usd": 0,
                            "subscription_cost": "NOT_EVALUATED", "tokens": "NOT_REPORTED"}
                or cost["real_api_usage"] is not False
                or type(cost["total_usd"]) is not int or type(cost["api_calls"]) is not int):
            raise ValueError("NATIVE_COST_UNRESOLVED")
        result["incremental_api_usd"] = 0
    except _READ_ERRORS:
        result["missing"] = "NATIVE_PUBLIC_ARTIFACT_UNRESOLVED"
    return result


def actions_history(p, data, prs, freeze, api, archive_reader, start, end):
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    from pilot.orchestrator.pg06_baseline import REPO
    from native_run_history import _recognized_run
    rows, missing = [], []
    numbers = {row["number"] for row in prs}
    branches = {row["branch"] for row in prs}
    heads = {row["head"] for row in prs}
    seals = {row["task_id"]: row for row in freeze.get("task_seals", [])}
    query = urlencode({"created": start.strftime("%Y-%m-%dT%H:%M:%SZ") + ".." +
                       end.strftime("%Y-%m-%dT%H:%M:%SZ")})
    for workflow in _WORKFLOWS:
        try:
            runs = _paged(api, f"actions/workflows/{workflow}/runs?{query}", "workflow_runs")
        except _READ_ERRORS:
            missing.append("ACTIONS_HISTORY_UNAVAILABLE:" + workflow)
            continue
        for run in runs:
            try:
                title = run.get("display_title", "")
                task = None
                if workflow == "worker-native.yml":
                    matches = [t for t in data["tasks"] if _recognized_run(
                        dict(run, run_attempt=1), t)]
                    if len(matches) != 1:
                        continue
                    task = matches[0]
                elif workflow == "t7-request.yml":
                    if title not in ("T7 " + p, "T7 " + freeze.get("intake_merge_sha", "")):
                        continue
                else:
                    associated = any(pr.get("number") in numbers for pr in run.get("pull_requests", []))
                    train = (workflow == "sandbox-train.yml" and
                             any(title == f"sandbox-train PR #{n}" for n in numbers))
                    branch = run.get("head_branch") in branches and run.get("head_sha") in (heads | set(data["commits"]))
                    if not (associated or train or branch):
                        continue
                if (run["repository"]["full_name"] != REPO
                        or run["head_repository"]["full_name"] != REPO
                        or run["path"].split("@")[0] != ".github/workflows/" + workflow
                        or type(run["id"]) is not int or type(run["run_attempt"]) is not int
                        or not 1 <= run["run_attempt"] <= 10):
                    raise ValueError("RUN_IDENTITY_UNRESOLVED")
                for n in range(1, run["run_attempt"] + 1):
                    attempt = api(f"actions/runs/{run['id']}/attempts/{n}")
                    if (attempt["id"] != run["id"] or attempt["run_attempt"] != n
                            or attempt["head_sha"] != run["head_sha"]
                            or attempt["path"].split("@")[0] != ".github/workflows/" + workflow
                            or attempt["repository"]["full_name"] != REPO):
                        raise ValueError("RUN_ATTEMPT_UNRESOLVED")
                    when = _stamp(attempt["run_started_at"])
                    if not start <= when <= end:
                        continue
                    login, bot = _platform_actor(attempt["triggering_actor"] if n > 1 else attempt["actor"])
                    manual = not bot and (n > 1 or attempt["event"] == "workflow_dispatch")
                    entry = {"workflow": workflow, "run_id": run["id"], "run_attempt": n,
                             "task": task, "actor": login, "event": attempt["event"],
                             "started_at": attempt["run_started_at"], "status": attempt["status"],
                             "conclusion": attempt.get("conclusion"),
                             "verdict": "INTERVENTION" if manual else "OBSERVED",
                             "category": "OPERATIVE" if manual else "RUN",
                             "code": ("MANUAL_RERUN" if n > 1 else "MANUAL_DISPATCH") if manual else "",
                             "source_ref": f"actions/runs/{run['id']}/attempts/{n}"}
                    if task is not None:
                        if run["run_attempt"] == 1 and attempt["status"] == "completed":
                            entry.update(_native_artifacts(attempt, task, seals.get(task),
                                                          api, archive_reader, end))
                        else:
                            entry.update(attempt_evidence="UNATTESTED", incremental_api_usd=None)
                    rows.append(entry)
            except _READ_ERRORS:
                missing.append("RUN_OR_ATTEMPT_UNRESOLVED:" + workflow + ":" + str(run.get("id")))
    return rows, sorted(set(missing))


# The exercise is identified by the existing T9 intake merge, not a second
# registry.  Git history provides the original baseline even after main moves.
# These are control-plane source paths, not generated per-request data.
_CONTROL_ROOTS = (".github/", ".lf/", "pilot/", "analysis/", "standards/", "vendor/")
_DYNAMIC_ROOTS = (
    ".lf/worker-context/", "pilot/runs/", "pilot/holdouts/",
    "pilot/native_proposals/", "pilot/worker_v08/native_tasks/",
    "pilot/orchestrator/chain_plans/", "pilot/orchestrator/evidence_inputs/",
    "pilot/orchestrator/native_inputs/",
    "standards/changes/", "pilot/worker_v08/examiner_defects/",
    "pilot/worker_v08/intake_defects/", "pilot/worker_v08/route_tool_defects/",
    "pilot/worker_v08/route_migrations/",
)
_DYNAMIC_FILES = {
    "pilot/registry/implemented.json", "standards/CAMBIOS.md",
    "pilot/orchestrator/request_lifecycle_control.json",
    "pilot/orchestrator/lot_recovery.json",
    "pilot/worker_v08/native_format_activation.json",
}
_CONTROL_FILES = {".gitignore", ".editorconfig", "CLAUDE.md"}
_SHA40 = re.compile(r"[0-9a-f]{40}\Z")
_SHA64 = re.compile(r"[0-9a-f]{64}\Z")


def _control_path(path):
    return ((path.startswith(_CONTROL_ROOTS) or path in _CONTROL_FILES)
            and not path.startswith(_DYNAMIC_ROOTS)
            and path not in _DYNAMIC_FILES)


def _history_paths(start, end, paths):
    """First-parent deltas, including transient changes later reverted.
    Never read the contents of encrypted exams, private references or proposals.
    """
    from pilot.audit.historical_evidence import git as git_bytes
    raw = git_bytes(ROOT, "log", "--first-parent", "--diff-merges=first-parent",
                    "--format=%x1e%H", "--name-only", "-z", "--no-renames",
                    start + ".." + end, "--", *paths)
    for record in raw.split(b"\x1e"):
        if not record:
            continue
        head, sep, names = record.partition(b"\0")
        if not sep or not _SHA40.fullmatch(head.decode("ascii")):
            raise ValueError("F1C_HISTORY_UNRESOLVED")
        yield head.decode("ascii"), [x.decode("utf-8") for x in
                                     names.lstrip(b"\n").split(b"\0") if x]


def _control_digest(rev):
    from pilot.audit.historical_evidence import git as git_bytes
    rows = []
    for entry in git_bytes(ROOT, "ls-tree", "-r", "-z", rev).split(b"\0"):
        if not entry:
            continue
        meta, sep, name = entry.partition(b"\t")
        path = name.decode("utf-8")
        if not sep:
            raise ValueError("F1C_TREE_UNRESOLVED")
        if _control_path(path):
            rows.append(entry)
    if not rows:
        raise ValueError("F1C_CONTROL_TREE_UNRESOLVED")
    # Includes path, Git blob/tree identity and mode, not mutable worktree data.
    return hashlib.sha256(b"\0".join(rows)).hexdigest()


def _intake(p, rev, history, *, root=None):
    """Recover the original T9 intake and its first parent from trusted history."""
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.issue_intake import metadata
    root = ROOT if root is None else Path(root)
    def local_git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              capture_output=True, text=True).stdout
    path = f"pilot/runs/{p}/request.md"
    meta_path = f"pilot/runs/{p}/request_meta.json"
    candidates = local_git("log", "--first-parent", "--diff-merges=first-parent",
                     "--diff-filter=A", "--format=%H", "--name-only", rev,
                     "--", path).splitlines()
    adds = [v for v in candidates if _SHA40.fullmatch(v)]
    if len(adds) != 1 or adds[0] not in history:
        raise ValueError("F1C_INTAKE_UNRESOLVED")
    intake = adds[0]
    parents = local_git("show", "-s", "--format=%P", intake).split()
    title = local_git("show", "-s", "--format=%s", intake).strip()
    if len(parents) != 2 or not re.fullmatch(r"Merge PR #[1-9][0-9]* via sandbox-train", title):
        raise ValueError("F1C_INTAKE_NOT_TRAIN")
    base, head = parents
    expected = {path, meta_path}
    if (set(local_git("diff", "--name-only", base, intake).splitlines()) != expected
            or any(tree_blob(root, base, name, optional=True) is not None
                   for name in expected)):
        raise ValueError("F1C_INTAKE_SCOPE_DRIFT")
    raw = {name: tree_blob(root, intake, name) for name in expected}
    if (any(tree_blob(root, head, name) != value for name, value in raw.items())
            or local_git("log", "-1", "--format=%ae", head, "--", meta_path).strip() != BOT_EMAIL):
        raise ValueError("F1C_INTAKE_PROVENANCE_UNRESOLVED")
    from pilot.orchestrator.request_finalize import decode
    meta = decode(raw[meta_path])
    if (type(meta.get("issue")) is not int or meta["issue"] != int(p[4:])
            or metadata({"number": meta["issue"], "user": {"login": meta.get("author")},
                         "created_at": meta.get("date")}) != meta):
        raise ValueError("F1C_INTAKE_METADATA_INVALID")
    return intake, base, {name: hashlib.sha256(value).hexdigest()
                          for name, value in sorted(raw.items())}


def _plan_at(p, rev):
    """Use the canonical CP3.6 plan validator, including the legacy layout."""
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    from pilot.orchestrator.chain_contract import validate_plan
    folder = f"pilot/runs/{p}/"
    raw_lots = tree_blob(ROOT, rev, folder + "lots.json", optional=True)
    sources = [tree_blob(ROOT, rev, name, optional=True) for name in
               (folder + "chain_plan.json", f"pilot/orchestrator/chain_plans/{p}.json")]
    plans = [raw for raw in sources if raw is not None]
    if raw_lots is None or not plans:
        return None, {}
    if any(raw != plans[0] for raw in plans):
        raise ValueError("F1C_PLAN_COPIES_DIVERGE")
    lots = decode(raw_lots)
    from pilot.orchestrator.intake import validate, canonical as intake_canonical
    analysis_raw = tree_blob(ROOT, rev, folder + "analysis.json", optional=True)
    if analysis_raw is None:
        raise ValueError("F1C_ANALYSIS_UNAVAILABLE")
    analysis, request_sha = validate(decode(analysis_raw), tree_blob(ROOT, rev, folder + "request.md"))
    if (lots.get("request_id") != p or lots.get("request_sha256") != request_sha
            or lots.get("analysis_sha256") != hashlib.sha256(intake_canonical(analysis)).hexdigest()):
        raise ValueError("F1C_PLAN_ANALYSIS_MISMATCH")
    bindings = validate_plan(decode(plans[0]), lots, p)
    if not bindings:
        raise ValueError("F1C_PLAN_EMPTY")
    from pilot.orchestrator.lot_recovery import parse
    policy = tree_blob(ROOT, rev, "pilot/orchestrator/lot_recovery.json", optional=True)
    tasks = {b["task_name"]: (lot, b) for lot in lots["lots"]
             for b in (bindings[lot["id"]],)}
    if policy is not None:
        for (request, lot_id), row in parse(policy).items():
            if request != p:
                continue
            old, new = row["original_task"], row["successor_task"]
            if old not in tasks or tasks[old][0]["id"] != lot_id or new in tasks:
                raise ValueError("F1C_SUCCESSOR_BINDING_INVALID")
            tasks[new] = tasks[old]
    return lots, tasks


def _public_pack_binding(raw, spec, ctx, base):
    """Validate the public native-capture payload, not only its envelope hash."""
    from pilot.orchestrator.request_finalize import decode
    from pilot.audit.historical_evidence import tree_blob
    from programming_agent_runner.worker import WORKER_SYSTEM_INSTRUCTION
    from programming_agent_runner.worker_spec import path_matches_any
    from programming_agent_runner.worker_secrets import sensitive_path_reason
    from pilot.worker_v08.native_capture_client import task_pack_bytes
    packet = decode(raw)
    payload = packet["user_payload"]
    task_fields = ("task_id", "objective", "base_head_sha", "source_snapshot_sha256",
                   "write_path_patterns", "protected_path_patterns", "acceptance_commands",
                   "allow_deletions", "max_patch_bytes", "max_changed_files")
    workspace = payload["workspace"]
    if (set(packet) != {"system_instruction", "user_payload"}
            or packet["system_instruction"] != WORKER_SYSTEM_INSTRUCTION
            or task_pack_bytes(packet["system_instruction"], payload) != raw
            or set(payload) != {"task", "attempt", "workspace", "previous_feedback"}
            or payload["task"] != {k: spec[k] for k in task_fields}
            or type(payload["attempt"]) is not int or payload["attempt"] != 1
            or payload["previous_feedback"] is not None
            or set(workspace) != {"files", "current_changed_paths", "current_patch"}
            or workspace["current_changed_paths"] != [] or workspace["current_patch"] != ""):
        raise ValueError("F1C_PACK_SPEC_MISMATCH")
    paths = git("ls-tree", "-r", "--name-only", base).splitlines()
    expected = {path for path in paths if path_matches_any(path, spec["context_path_patterns"])}
    if any(sensitive_path_reason(path) or path.startswith(("pilot/holdouts/", "pilot/native_proposals/"))
           for path in expected):
        raise ValueError("F1C_PACK_PRIVATE_SCOPE")
    seen = set()
    for row in workspace["files"]:
        path = row["path"]
        if set(row) != {"path", "sha256", "binary", "content"} or path in seen or path not in expected:
            raise ValueError("F1C_PACK_CONTEXT_SCOPE")
        seen.add(path)
        content = tree_blob(ROOT, base, path)
        if row["sha256"] != hashlib.sha256(content).hexdigest():
            raise ValueError("F1C_PACK_CONTEXT_HASH")
        try:
            decoded = content.decode("utf-8")
        except UnicodeError:
            if row["binary"] is not True or row["content"] is not None:
                raise ValueError("F1C_PACK_CONTEXT_BYTES")
        else:
            if row["binary"] is not False or row["content"] != decoded:
                raise ValueError("F1C_PACK_CONTEXT_BYTES")
    if seen != expected or not set(ctx) <= seen:
        raise ValueError("F1C_PACK_CONTEXT_INCOMPLETE")


def _task_conditions(p, rev, history_rows, intake):
    """Read the first committed, complete package, not a later regenerated hash.
    New task identities are allowed; changes to already sealed inputs are not
    silently interpreted as the same evaluation.
    """
    from pilot.audit.historical_evidence import tree_blob, EvidenceError
    from pilot.orchestrator.task_pack_publication import paths_for, verify_published_pair
    import tempfile
    from pilot.orchestrator.native_submission_contract import canonical, proposal_submission_contract
    inputs, drift, missing = [], [], []
    tasks = set(tasks_of(p, rev))
    # Resolve both historical and current plans, including retired bindings.
    planned = {}
    from pilot.orchestrator.lot_recovery import parse, append_only
    initial_policy = tree_blob(ROOT, intake, "pilot/orchestrator/lot_recovery.json", optional=True)
    previous_policy = parse(initial_policy) if initial_policy is not None else {}
    for sha, paths in reversed(history_rows):
        if "pilot/orchestrator/lot_recovery.json" in paths:
            raw = tree_blob(ROOT, sha, "pilot/orchestrator/lot_recovery.json", optional=True)
            policy = parse(raw) if raw is not None else {}
            append_only(previous_policy, policy)
            previous_policy = policy
        if any(path in paths for path in (f"pilot/runs/{p}/chain_plan.json",
                f"pilot/orchestrator/chain_plans/{p}.json",
                f"pilot/runs/{p}/lots.json", "pilot/orchestrator/lot_recovery.json")):
            _, bindings = _plan_at(p, sha)
            for name, pair in bindings.items():
                if name in planned and planned[name][1] != pair[1]:
                    missing.append(name + ":TASK_PLAN_BINDING_CHANGED")
                planned.setdefault(name, pair)
    lots, current = _plan_at(p, rev)
    if lots is None:
        missing.append("CHAIN_PLAN_UNAVAILABLE")
    for name, pair in current.items():
        if name in planned and planned[name][1] != pair[1]:
            missing.append(name + ":TASK_PLAN_BINDING_CHANGED")
        planned.setdefault(name, pair)
    tasks.update(planned)
    prefix = f"pilot/runs/{p}/proposal_requests/"
    # Discover retired tasks as well as the current plan. Do not read hidden
    # exams; public registration bytes already bind the independent exam.
    for _, paths in history_rows:
        for path in paths:
            match = re.fullmatch(re.escape(prefix) + r"([a-z][a-z0-9_-]{0,31})[.]task-pack[.]json", path)
            if match:
                tasks.add(match[1])
    for task in sorted(tasks):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", task):
            missing.append("TASK_ID_UNRESOLVED")
            continue
        pack, meta = paths_for(p, task)
        reg = f"pilot/worker_v08/native_tasks/{task}.json"
        context = f".lf/worker-context/{task}/"
        # The first *published package* is the seal boundary, not the
        # registration draft (which intentionally changes before export).
        versions = [sha for sha, paths in reversed(history_rows) if pack in paths]
        if task not in planned:
            missing.append(task + ":TASK_PLAN_BINDING_UNRESOLVED")
            continue
        if not versions:
            present = [tree_blob(ROOT, rev, path, optional=True) is not None
                       for path in (pack, meta, reg)]
            missing.append(task + (":TASK_PACK_INCONSISTENT" if any(present[:2])
                                   else ":TASK_PACK_PENDING_PUBLICATION" if present[2]
                                   else ":TASK_NOT_YET_REGISTERED"))
            continue
        sealed = versions[0]
        try:
            parents = git("show", "-s", "--format=%P", sealed).split()
            if (len(parents) != 2 or not re.fullmatch(r"Merge PR #[1-9][0-9]* via sandbox-train",
                    git("show", "-s", "--format=%s", sealed).strip())
                    or git("log", "-1", "--format=%ae", parents[1], "--", pack).strip() != BOT_EMAIL):
                raise ValueError("F1C_PACK_PUBLICATION_UNRESOLVED")
            raw = {path: tree_blob(ROOT, sealed, path) for path in (pack, meta, reg)}
            if any(tree_blob(ROOT, parents[1], path) != raw[path] for path in raw):
                raise ValueError("F1C_PACK_PUBLICATION_UNRESOLVED")
            from pilot.orchestrator.request_finalize import decode
            companion, registration = decode(raw[meta]), decode(raw[reg])
            _, historical = _plan_at(p, sealed)
            if task not in historical:
                raise ValueError("F1C_TASK_PLAN_BINDING_UNRESOLVED")
            lot, binding = historical[task]
            from pilot.orchestrator.native_lot_registration import canonical as cp34_canonical
            state = decode(tree_blob(ROOT, sealed, f"pilot/runs/{p}/state.json"))
            sealed_lots, _ = _plan_at(p, sealed)
            if state.get("lots_sha256") != hashlib.sha256(cp34_canonical(sealed_lots)).hexdigest():
                raise ValueError("F1C_STATE_PLAN_MISMATCH")
            spec = registration["task_spec"]
            from pilot.orchestrator.worker_template_contract import validate_template_worker
            from pilot.orchestrator.native_lot_binding import map_profile
            validate_template_worker({"task_spec": spec}, lot["area"])
            if (companion.get("lot_id") != lot["id"]
                    or sorted(spec["write_path_patterns"]) != sorted(lot["write_paths"])
                    or companion.get("profile") != map_profile(lot["profile_code"], lot["area"])):
                raise ValueError("F1C_TASK_LOT_MISMATCH")
            template_path = binding["template_path"]
            template = decode(tree_blob(ROOT, sealed, template_path))
            if (registration.get("template_path") != template_path
                    or registration.get("template_sha256") != hashlib.sha256(
                        cp34_canonical(template["task_spec"])).hexdigest()):
                raise ValueError("F1C_TEMPLATE_ATTESTATION_UNRESOLVED")
            # Registration enriches the context and acceptance list. The original
            # acceptance commands must remain, and scope must match the plan.
            original_spec = template["task_spec"]
            if (original_spec.get("task_id") != "LF-WORKER-NATIVE-" + binding["task_name"].upper()
                    or any(original_spec.get(k) != spec[k] for k in
                           ("objective", "write_path_patterns", "allow_deletions", "max_patch_bytes",
                            "max_changed_files", "max_context_bytes", "max_attempts"))
                    or any(cmd not in spec["acceptance_commands"]
                           for cmd in original_spec["acceptance_commands"])):
                raise ValueError("F1C_ACCEPTANCE_MISMATCH")
            base = spec["base_head_sha"]
            pack_sha = companion["task_pack_sha256"]
            if (not _SHA40.fullmatch(base) or not _SHA64.fullmatch(spec["source_snapshot_sha256"])
                    or companion.get("base_head_sha") != base or spec.get("task_id") != "LF-WORKER-NATIVE-" + task.upper()
                    or not _SHA64.fullmatch(registration["holdout_sha256"])
                    or type(spec.get("max_attempts")) is not int or spec["max_attempts"] != 1
                    or not isinstance(companion.get("lot_id"), str)):
                raise ValueError("F1C_TASK_BINDING_INVALID")
            expected_submission = proposal_submission_contract(task, spec)
            if "submission" in companion and companion["submission"] != expected_submission:
                raise ValueError("F1C_SUBMISSION_CONTRACT_DRIFT")
            # Reuse T18's actual pack/companion verification against immutable
            # public bytes; no checkout, no export, no model.
            with tempfile.TemporaryDirectory(prefix="lf-f1c-pack-") as tmp:
                for path in (pack, meta, reg):
                    target = Path(tmp) / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(raw[path])
                verify_published_pair(Path(tmp), p, task, pack_sha)
                from pilot.worker_v08.native_run import load_registration
                validated, _ = load_registration(Path(tmp), task)
                if validated != spec:
                    raise ValueError("F1C_REGISTRATION_MISMATCH")
            # The sealed base need not itself be first-parent (CP3.4 commits
            # context on a preparation branch); it must be an ancestor.
            ancestor = subprocess.run(["git", "-C", str(ROOT), "merge-base",
                                       "--is-ancestor", base, sealed],
                                      capture_output=True, timeout=20)
            if ancestor.returncode == 1:
                raise ValueError("F1C_TASK_BASE_UNRESOLVED")
            ancestor.check_returncode()
            draft = decode(tree_blob(ROOT, base, reg))
            from copy import deepcopy
            expected_record = deepcopy(draft)
            expected_record["task_spec"]["base_head_sha"] = base
            expected_record["task_spec"]["source_snapshot_sha256"] = spec["source_snapshot_sha256"]
            if expected_record != registration:
                raise ValueError("F1C_CP34_SEAL_DRIFT")
            ctx_paths = git("ls-tree", "-r", "--name-only", base, "--", context).splitlines()
            if not {context + name for name in ("profile.md", "skills.md", "receipt.json")} <= set(ctx_paths):
                raise ValueError("F1C_TASK_CONTEXT_UNRESOLVED")
            ctx = {path: hashlib.sha256(tree_blob(ROOT, base, path)).hexdigest()
                   for path in ctx_paths}
            if (set(git("ls-tree", "-r", "--name-only", sealed, "--", context).splitlines()) != set(ctx)
                    or any(hashlib.sha256(tree_blob(ROOT, sealed, path)).hexdigest() != sha
                           for path, sha in ctx.items())):
                raise ValueError("F1C_TASK_CONTEXT_DRIFT")
            receipt = decode(tree_blob(ROOT, base, context + "receipt.json"))
            if (receipt.get("schema_version") != "LF_WORKER_PINNED_CONTEXT_RECEIPT_V1"
                    or receipt.get("production_authority") is not False
                    or receipt.get("task_name") != task or receipt.get("area") != lot["area"]
                    or receipt.get("source_lot_paths") != sorted(lot["write_paths"])
                    or receipt.get("context_sha256") != {
                        name[len(context):]: sha for name, sha in ctx.items()
                        if name != context + "receipt.json"}
                    or not set(ctx) <= set(receipt["context_paths"])):
                raise ValueError("F1C_CONTEXT_RECEIPT_MISMATCH")
            _public_pack_binding(raw[pack], spec, ctx, base)
            # Public registration hash binds the original exam without
            # exposing its oracle hash or reading any encrypted file.
            exam_meta = (binding["holdout_metadata_path"] if task == binding["task_name"]
                         else f"pilot/runs/{p}/claude_meta/{task}.json")
            examiner = decode(tree_blob(ROOT, sealed, exam_meta))
            if (examiner.get("holdout_sha256") != registration["holdout_sha256"]
                    or examiner.get("holdout_ref") != registration.get("holdout_ref")
                    or examiner.get("holdout_ref") != f"pilot/holdouts/{task}.oracle.json.age"):
                raise ValueError("F1C_EXAM_BINDING_MISMATCH")
            # Read only public examiner metadata identity, not encrypted
            # holdout contents or their plaintext digests.
            from pilot.orchestrator.stale_exam import exam_paths
            exam_scope = set(exam_paths(p, task)) | {exam_meta, template_path}
            exam_tree = git("ls-tree", "-r", "-z", sealed, "--", *sorted(exam_scope))
            exam_entries = {line.split("\t", 1)[1] for line in exam_tree.split("\0")
                            if line.startswith(("100644 blob ", "100755 blob ")) and "\t" in line}
            if not {exam_meta, f"pilot/holdouts/{task}.oracle.json.age"} <= exam_entries:
                raise ValueError("F1C_EXAM_PROVENANCE_UNRESOLVED")
            row = {"task_id": task, "original_task_id": binding["task_name"],
                   "lot_id": companion["lot_id"],
                   "worker_max_attempts": spec["max_attempts"],
                   "sealed_at": sealed, "base_head_sha": base,
                   "source_snapshot_sha256": spec["source_snapshot_sha256"],
                   "task_pack_sha256": pack_sha,
                   "registration_sha256": hashlib.sha256(raw[reg]).hexdigest(),
                   "acceptance_commands_sha256": hashlib.sha256(canonical(spec["acceptance_commands"])).hexdigest(),
                   "exam_tree_sha256": hashlib.sha256(exam_tree.encode("utf-8")).hexdigest(),
                   "context_sha256": hashlib.sha256(canonical(ctx)).hexdigest()}
            inputs.append(row)
            seen = False
            for sha, paths in reversed(history_rows):
                if sha == sealed:
                    seen = True
                    continue
                if not seen:
                    continue
                affected = sorted(path for path in paths if path in (pack, reg)
                                  or path in exam_scope or path.startswith(context)
                                  or path.startswith(f"pilot/runs/{p}/templates/{task}.")
                                  or any(path.startswith(prefix + task + ".") for prefix in
                                         ("pilot/worker_v08/route_migrations/",
                                          "pilot/worker_v08/route_tool_defects/",
                                          "pilot/worker_v08/examiner_defects/",
                                          "pilot/worker_v08/intake_defects/")))
                # T18 may recover the exact same pair and T19 enrich public
                # submission instructions. Neither changes the frozen inputs.
                if meta in paths:
                    current = tree_blob(ROOT, sha, meta, optional=True)
                    if current is None:
                        affected.append(meta)
                    else:
                        previous = {k: v for k, v in companion.items() if k != "submission"}
                        try:
                            updated = decode(current)
                            if not isinstance(updated, dict):
                                raise ValueError("F1C_META_INVALID")
                        except ValueError:
                            affected.append(meta)
                            updated = {}
                        new = {k: v for k, v in updated.items() if k != "submission"}
                        if (previous != new or ("submission" in updated
                                               and updated["submission"] != expected_submission)):
                            affected.append(meta)
                if affected:
                    drift.append({"commit": sha, "paths": sorted(set(affected))})
        except EvidenceError as exc:
            if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
                raise RuntimeError("F1C_GIT_UNAVAILABLE") from exc
            missing.append(task + ":TASK_SEAL_INCONSISTENT")
        except (ValueError, KeyError, TypeError, AttributeError, UnicodeError):
            missing.append(task + ":TASK_SEAL_INCONSISTENT")
    return inputs, drift, missing


def _scoped_policy(p, tasks, rev, path):
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    raw = tree_blob(ROOT, rev, path, optional=True)
    if raw is None:
        return None
    if path.endswith("/lot_recovery.json"):
        from pilot.orchestrator.lot_recovery import parse
        return [v for (request, _), v in sorted(parse(raw).items()) if request == p]
    if path.endswith("/request_lifecycle_control.json"):
        from pilot.orchestrator.request_lifecycle import parse_control
        return parse_control(raw).get(p)
    data = decode(raw)
    if (not isinstance(data, dict) or set(data) != {"schema_version", "tasks"}
            or data["schema_version"] != "LF_NATIVE_FORMAT_ACTIVATION_V1"
            or not isinstance(data["tasks"], dict)):
        raise ValueError("F1C_FORMAT_POLICY_UNRESOLVED")
    return {task: data["tasks"][task] for task in sorted(tasks) if task in data["tasks"]}


def _exercise_end(p, rev, rows, api=None):
    from pilot.audit.historical_evidence import tree_blob, EvidenceError
    from pilot.orchestrator.request_finalize import terminal_outcome, FinalizationError

    class HistoricalView:
        def __init__(self, revision):
            self.revision = revision

        def at(self, revision):
            return HistoricalView(revision)

        def read(self, path):
            try:
                return tree_blob(ROOT, self.revision, path, optional=True)
            except EvidenceError as exc:
                if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
                    raise RuntimeError("F1C_GIT_UNAVAILABLE") from exc
                raise

    from pilot.orchestrator.request_finalize import DECIDED, read_state
    from pilot.orchestrator.request_lifecycle import _terminal_provenance, RequestStateError
    view = HistoricalView(rev)
    try:
        outcome = terminal_outcome(view, p)
    except FinalizationError:
        return rev, rows, [], "F1C_TERMINAL_EVIDENCE_UNRESOLVED"
    if outcome is None:
        return rev, rows, [], None
    if outcome["stage"] in DECIDED:
        if api is None:
            return rev, rows, [], "F1C_TERMINAL_AUTHORITY_UNRESOLVED"
        try:
            _terminal_provenance(p, read_state(view, p), view, api)
        except (RequestStateError, ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            return rev, rows, [], "F1C_TERMINAL_AUTHORITY_UNRESOLVED"
    folder = f"pilot/runs/{p}/"
    chronological = list(reversed(rows))
    for index, (sha, paths) in enumerate(chronological):
        if not any(path == "pilot/registry/implemented.json"
                   or path.startswith(folder + "evidence/")
                   or path in {folder + "state.json", folder + "lots.json",
                               folder + "H_REPORT.md"} for path in paths):
            continue
        try:
            historical = terminal_outcome(HistoricalView(sha), p)
        except FinalizationError:
            continue
        if historical == outcome:
            if historical["stage"] in DECIDED:
                try:
                    historical_view = HistoricalView(sha)
                    _terminal_provenance(p, read_state(historical_view, p), historical_view, api)
                except (RequestStateError, ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
                    continue
            # Same receipt fingerprint; later route maintenance is outside this
            # exercise. A changed terminal receipt is not accepted as the same one.
            from pilot.orchestrator.request_finalize import evidence_records
            records = evidence_records(HistoricalView(sha), p, outcome["planned"], outcome["merged"])
            return sha, list(reversed(chronological[:index+1])), records, None
        if historical is not None:
            return rev, rows, [], "F1C_TERMINAL_PROOF_DRIFT"
    return rev, rows, [], "F1C_TERMINAL_BOUNDARY_UNRESOLVED"


def exercise_conditions(p, rev, *, api=None, archive_reader=None):
    """F1.C evidence-only projection in T0; never a lifecycle/Worker gate.

    A condition change invalidates autonomous evaluation, not the legitimate
    implementation or automatic recovery of the request. F6 remains the
    certification authority; this report never grants it.
    """
    from pilot.audit.historical_evidence import EvidenceError, tree_blob
    result = {"status": "UNRESOLVED", "autonomy_certified": False,
              "request_id": p, "drift": [], "missing": [],
              "pg06_baseline_status": "BASELINE_EXECUTION_NOT_ATTESTED"}
    if not re.fullmatch(r"req-[1-9][0-9]*", p):
        return dict(result, status="LEGACY_UNACCREDITED")
    try:
        rev = git("rev-parse", "--verify", rev + "^{commit}").strip()
        remote = subprocess.run(["git", "-C", str(ROOT), "show-ref", "--verify",
                                 "--quiet", "refs/remotes/origin/main"],
                                capture_output=True, timeout=20)
        if remote.returncode == 1:
            raise ValueError("F1C_TRUSTED_MAIN_UNAVAILABLE")
        remote.check_returncode()
        main = git("rev-parse", "--verify", "refs/remotes/origin/main^{commit}").strip()
        if git("rev-parse", "--is-shallow-repository").strip() != "false":
            raise ValueError("F1C_HISTORY_SHALLOW")
        history = git("rev-list", "--first-parent", main).splitlines()
        if rev not in history:
            raise ValueError("F1C_REVISION_NOT_MAIN_HISTORY")
        intake, base, input_hashes = _intake(p, rev, history)
        result.update(intake_merge_sha=intake, baseline_head_sha=base,
                      baseline_tree_sha=git("rev-parse", base + "^{tree}").strip(),
                      route_sha256=_control_digest(base), request_input_sha256=input_hashes,
                      exercise_id=p + "@" + intake)
        rows = list(_history_paths(intake, rev, (".github", ".lf", "pilot", "analysis",
                                                 "standards", "vendor", *_CONTROL_FILES)))
        if api is None and (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
            from pilot.orchestrator.request_lifecycle import github_issue_api
            api = github_issue_api
            if archive_reader is None:
                from pilot.orchestrator.pg06_baseline import actions_archive
                archive_reader = actions_archive
        rev, rows, evidence, terminal_missing = _exercise_end(p, rev, rows, api)
        if terminal_missing:
            result["missing"].append(terminal_missing)
        result["exercise_end_sha"] = rev
        fixed = set(input_hashes)
        # Analysis and lots are generated only after intake: freeze the first
        # committed version, not an invented value at the start of the request.
        required = {f"pilot/runs/{p}/{name}" for name in ("analysis.json", "lots.json")}
        generated = required | {f"pilot/runs/{p}/{name}" for name in
                                ("chain_plan.json", "reuse_assessment.json", "atomized_inputs.json")}
        generated.add(f"pilot/orchestrator/chain_plans/{p}.json")
        own = set()
        # Index plan lifetimes from immutable first-parent history. A mere
        # task successor retains its original lot seal. Only the existing
        # verified retirement/replan mechanism may end a plan lifetime.
        plan_paths = (f"pilot/runs/{p}/chain_plan.json",
                      f"pilot/orchestrator/chain_plans/{p}.json")
        seal_events, retire_events = {}, {}
        active_plan, pending_retirement = None, None
        for sha, paths in reversed(rows):
            if any(path in generated for path in paths):
                try:
                    plan_doc, bindings = _plan_at(p, sha)
                except ValueError as exc:
                    if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
                        raise
                    result["missing"].append("F1C_PLAN_INCONSISTENT")
                    continue
                own.update(path for _, binding in bindings.values()
                           for path in (binding["template_path"], binding["holdout_metadata_path"])
                           if path.startswith("pilot/orchestrator/native_inputs/"))
                present = [path for path in plan_paths
                           if tree_blob(ROOT,sha,path,optional=True) is not None]
                if plan_doc is None:
                    if active_plan is not None and not present and active_plan[0] in paths:
                        pending_retirement = (sha,active_plan)
                        active_plan = None
                    continue
                if active_plan is None and present:
                    lot_ids = {lot["id"] for lot,_ in bindings.values()}
                    if pending_retirement is not None:
                        retired, (old_path, old_ids) = pending_retirement
                        verified = False
                        if api is not None and len(present)==1 and old_path==present[0]:
                            try:
                                from pilot.orchestrator.pg06_baseline import _seal
                                verified = _seal(ROOT,p,sha,api)[0]==sha
                            except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
                                pass
                        if verified:
                            retire_events[retired] = old_ids
                        else:
                            result["missing"].append("F1C_PLAN_RETIREMENT_PROVENANCE_UNRESOLVED")
                        pending_retirement = None
                    seal_events[sha] = lot_ids
                    active_plan = (present[0] if len(present)==1 else None,lot_ids)
        own.update(git("ls-tree", "-r", "--name-only", intake, "--",
                       f"pilot/orchestrator/evidence_inputs/{p}/").splitlines())
        first = {}
        # A packet introduced after its applicable plan was sealed is not an
        # original condition. Track first valid plan boundaries by lot, even
        # when no evidence packet was present then. Never reset on a mere
        # task successor (the original lot/plan remains frozen).
        lot_seals = {}
        late_packet_paths = set()
        evidence_prefix = f"pilot/orchestrator/evidence_inputs/{p}/"
        for path in sorted(own):
            raw = tree_blob(ROOT, intake, path, optional=True)
            if raw is not None:
                first[path] = {"commit": intake, "sha256": hashlib.sha256(raw).hexdigest()}
        for sha, paths in reversed(rows):
            changed = []
            for lot_id in retire_events.get(sha,()):
                lot_seals.pop(lot_id,None)
            for lot_id in seal_events.get(sha,()):
                lot_seals.setdefault(lot_id,sha)
            for path in paths:
                if _control_path(path) or path in fixed:
                    changed.append(path)
                elif path in generated or path in own or path.startswith(
                        f"pilot/orchestrator/evidence_inputs/{p}/"):
                    if path in first:
                        changed.append(path)
                    elif path.startswith(evidence_prefix) and (
                            path in late_packet_paths or (
                                (lot_id := path[len(evidence_prefix):].removesuffix(".json")) in lot_seals
                                and lot_seals[lot_id] != sha)):
                        changed.append(path)
                        late_packet_paths.add(path)
                        # Do not record late evidence among original conditions.
                    else:
                        raw = tree_blob(ROOT, sha, path, optional=True)
                        if raw is None:
                            raise ValueError("F1C_INPUT_PROVENANCE_UNRESOLVED")
                        first[path] = {"commit": sha, "sha256": hashlib.sha256(raw).hexdigest()}
            if changed:
                result["drift"].append({"commit": sha, "paths": sorted(changed)})
        result["generated_inputs"] = first
        if not required <= set(first):
            result["missing"].append("ANALYSIS_OR_LOTS_UNAVAILABLE")
        try:
            tasks, task_drift, missing = _task_conditions(p, rev, rows, intake)
        except ValueError as exc:
            if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
                raise RuntimeError("F1C_GIT_UNAVAILABLE") from exc
            tasks, task_drift, missing = [], [], ["F1C_PLAN_INCONSISTENT"]
        result.update(task_seals=tasks)
        result["drift"].extend(task_drift)
        result["missing"].extend(missing)
        task_names = {t["task_id"] for t in tasks} | set(tasks_of(p, rev))
        scoped = sorted(path for path in _DYNAMIC_FILES if path.endswith(
            ("lot_recovery.json", "request_lifecycle_control.json", "native_format_activation.json")))
        policies = {path: _scoped_policy(p, task_names, intake, path) for path in scoped}
        result["initial_scoped_policies"] = dict(policies)
        for sha, paths in reversed(rows):
            for path in set(paths) & set(scoped):
                observed = _scoped_policy(p, task_names, sha, path)
                if observed != policies[path]:
                    result["drift"].append({"commit": sha, "paths": [path]})
                    policies[path] = observed
        if not tasks:
            result["missing"].append("NO_SEALED_TASK")
        result["observed_revision"] = rev
        result["observed_route_sha256"] = _control_digest(rev)
        if result["route_sha256"] != result["observed_route_sha256"] and not any(
                _control_path(path) for row in result["drift"] for path in row["paths"]):
            raise ValueError("F1C_CONTROL_HISTORY_INCOMPLETE")
        # PG06 build/lint observations are distinct from a Git tree identity.
        # Neither the existing C1 producer nor an unauthenticated C4 candidate
        # constitutes a verified baseline execution receipt.
        result["pg06_baseline_status"] = "BASELINE_EXECUTION_NOT_ATTESTED"
        result["pg06_candidates"] = []
        result["pg06_receipt_status"] = "AUTHENTIC_PREMUTATION_COMMAND_RECEIPTS_UNAVAILABLE"
        result["pg06_command_receipts"] = []
        from pilot.orchestrator.pg06_baseline import (
            s0_inventory, selected_receipts, historical_inputs, historical_projection,
            lot_receipts, candidate_receipt_match)
        from pilot.orchestrator.request_lifecycle import RequestStateError
        from pilot.orchestrator.pg37_evidence import digest, run_stage
        result["pg06_plan_history"]=[]
        result["pg06_s0_inventory"]={"status":"NOT_ATTESTED"}
        if api is not None and archive_reader is not None:
            try:
                inventory=s0_inventory(ROOT,base,intake,api=api,archive_reader=archive_reader)
                result["pg06_s0_inventory"]=inventory
                if selected_receipts(inventory):
                    result["pg06_receipt_status"]="AUTHENTIC_EXACT_BASE_COMMAND_RECEIPTS_READ_BACK"
            except (ValueError,RequestStateError,KeyError,TypeError,OSError,subprocess.SubprocessError):
                result["pg06_receipt_status"]="AUTHENTIC_PREMUTATION_COMMAND_RECEIPTS_UNRESOLVED"
        # Resolve each original plan, not only the final plan, and never
        # substitute S0 observations into S1.
        for plan_sha,paths in reversed(rows):
            if not set(paths)&{f"pilot/runs/{p}/chain_plan.json",f"pilot/orchestrator/chain_plans/{p}.json"}:
                continue
            try:
                plan_doc,_=_plan_at(p,plan_sha)
                if plan_doc is None or not isinstance(plan_doc.get("pg06_source_inputs"),dict):
                    continue
                if api is None:
                    raise ValueError("F1C_BASELINE_PLAN_PLATFORM_PROVENANCE_UNAVAILABLE")
                bound=historical_inputs(ROOT,p,plan_sha,api=api,archive_reader=archive_reader)
                entry={key:bound[key] for key in ("plan_sha","s0","h","s1","s0_tree","s1_tree","seal_cutoff","handoff_acceptance","composition_status","missing_by_lot")}
                entry["s0_readback"]=bound.get("s0_readback",{"status":"NOT_ATTESTED"})
                entry["s1_readback"]=bound.get("s1_readback",{"status":"NOT_ATTESTED"})
                if "composition_reason" in bound:
                    entry["composition_reason"]=bound["composition_reason"]
                if not any(x.get("plan_sha")==entry["plan_sha"] for x in result["pg06_plan_history"]):
                    result["pg06_plan_history"].append(entry)
                for lot in bound["lots"]["lots"]:
                    _,summary=historical_projection(bound,lot)
                    if summary["command_receipts"]:
                        result["pg06_command_receipts"].append({"lot_id":lot["id"],"plan_sha":bound["plan_sha"],"snapshot":"S1","receipts":summary["command_receipts"]})
            except (ValueError,RequestStateError,KeyError,TypeError,OSError,subprocess.SubprocessError):
                result["pg06_plan_history"].append({"plan_sha":plan_sha,"status":"PLAN_PROVENANCE_UNRESOLVED"})
        for record in evidence:
            stage=record["stages"]["PG-06"]
            payload=stage.get("evidence",{})
            candidate=payload.get("baseline_candidate") if isinstance(payload,dict) else None
            if candidate is None:
                continue
            try:
                if api is None:
                    raise ValueError("F1C_PG06_PLAN_PROVENANCE_UNRESOLVED")
                bound=historical_inputs(ROOT,p,rev,lot_id=record["lot_id"],merge_sha=record["merge_sha"],
                                        api=api,archive_reader=archive_reader)
                lot=next(x for x in bound["lots"]["lots"] if x["id"]==record["lot_id"])
                original=bound["packets"][lot["id"]]
                effective,summary=historical_projection(bound,lot)
                if (effective is None or record["packet_sha256"]!=digest(original)
                        or stage.get("evidence_sha256")!=digest(payload)
                        or run_stage("PG-06",effective)!=payload
                        or record.get("pg06_plan_binding")!=summary
                        or candidate.get("target_binding",{}).get("base_head_sha")!=bound["s1"]
                        or candidate.get("receipts_authenticated") is not False
                        or candidate.get("production_authority") is not False):
                    raise ValueError("F1C_PG06_PACKET_PROVENANCE_UNRESOLVED")
                corroborated=(candidate_receipt_match(candidate,lot,bound["s1_receipts"])
                              and record.get("pg06_command_readback",{}).get("command_receipts")==summary["command_receipts"])
                result["pg06_candidates"].append({"lot_id":lot["id"],"merge_sha":record["merge_sha"],
                    "base_head_sha":bound["s1"],"candidate_sha256":candidate["candidate_sha256"],
                    "baseline_digest":candidate["baseline_digest_recorded"],"packet_commit":bound["plan_sha"],
                    "packet_sha256":record["packet_sha256"],"receipts_authenticated":False,
                    "external_command_receipts_corroborated":corroborated})
            except (ValueError,RequestStateError,KeyError,TypeError,OSError,StopIteration,subprocess.SubprocessError):
                result["missing"].append("F1C_PG06_PACKET_PROVENANCE_UNRESOLVED")
        # Receipt readback does not grant authority to the original C1-C4
        # producer chain. Missing PG01/C3 inputs and incompatible PG05 target
        # remain unresolved; never promote a partial command observation.
        result["status"] = ("INVALIDATED_CONDITION_DRIFT" if result["drift"]
                            else "CONDITIONS_UNRESOLVED" if result["missing"]
                            else "GIT_CONDITIONS_BOUND_BASELINE_UNATTESTED")
    except EvidenceError as exc:
        if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
            raise RuntimeError("F1C_GIT_UNAVAILABLE") from exc
        result["missing"].append("F1C_PROVENANCE_UNRESOLVED")
        if result["drift"]:
            result["status"] = "INVALIDATED_CONDITION_DRIFT"
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError) as exc:
        code = str(exc)
        result["missing"].append(code if re.fullmatch(r"F1C_[A-Z_]+", code)
                                 else "F1C_PROVENANCE_UNRESOLVED")
        if result["drift"]:
            result["status"] = "INVALIDATED_CONDITION_DRIFT"
    return result


def report(p: str, rev: str = "HEAD", with_labels: bool = True, *,
           api=None, archive_reader=None) -> dict:
    if not SLUG.fullmatch(p):
        raise SystemExit("REQUEST_ID_INVALID")
    rev = git("rev-parse", "--verify", rev + "^{commit}").strip()
    if with_labels and api is None and (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")) and os.environ.get("GITHUB_REPOSITORY"):
        from pilot.orchestrator.request_lifecycle import github_issue_api
        from pilot.orchestrator.pg06_baseline import actions_archive
        api = github_issue_api
        archive_reader = actions_archive
    freeze = exercise_conditions(p, rev, api=api, archive_reader=archive_reader)
    cutoff = freeze.get("exercise_end_sha", rev)
    data = collect(p, cutoff, (x["task_id"] for x in freeze.get("task_seals", [])))
    terminal = terminal_projection(p, rev, freeze, api)
    labels, runs = [], []
    missing = list(data["missing"])
    scope_limitations = ["GLOBAL_SWEEPS_AND_EXTERNAL_INTERVENTIONS_NOT_EXHAUSTIVELY_ATTRIBUTABLE"]
    missing.extend(x for x in freeze.get("missing", [])
                   if x.startswith("F1C_TERMINAL_") or "TASK_NOT_YET_REGISTERED" in x
                   or "PROVENANCE_UNRESOLVED" in x)
    times = terminal["times"]
    if with_labels and api is not None and times:
        from pilot.orchestrator.request_lifecycle import _stamp
        start = _stamp(times["issue_created_at"])
        end = _stamp(times["observed_end"]["merged_at"])
        try:
            prs, pr_missing = prs_in_scope(p, data, cutoff, api, start, end)
            missing.extend(pr_missing)
            labels = label_events(prs, api=api, start=start, end=end, request_issue=int(p[4:]))
            runs, run_missing = actions_history(p, data, prs, freeze, api, archive_reader, start, end)
            missing.extend(run_missing)
        except _READ_ERRORS:
            missing.append("PLATFORM_INTERVENTION_SCOPE_UNRESOLVED")
    else:
        missing.append("PLATFORM_INTERVENTIONS_NOT_OBSERVED")
    missing.extend(x["code"] for x in labels if x.get("verdict") == "UNKNOWN")
    # No causal relationship to global sweeps, external chat, or tooling-only
    # commits is inferred merely from overlap in time.
    if not times:
        missing.append("INTERVENTION_TIME_WINDOW_UNATTESTED")
    interventions = [r for r in data["rows"] + labels + runs if r.get("verdict") == "INTERVENTION"]
    summary: dict[str, list[str]] = {}
    for r in interventions:
        summary.setdefault(r["code"], [])
        key = r.get("path") or r.get("source_ref") or f"PR #{r.get('pr')}"
        if key not in summary[r["code"]]:
            summary[r["code"]].append(key)
    native = [row for row in runs if row["workflow"] == "worker-native.yml"]
    cost_missing = [row["source_ref"] for row in native if row.get("incremental_api_usd") is None]
    native_observed = sum(row.get("incremental_api_usd") == 0 for row in native)
    costs = {"native_incremental_api_usd": 0 if native and not cost_missing and not missing else None,
             "observed_native_incremental_api_usd": 0 if native_observed else None,
             "native_receipts_observed": native_observed,
             "missing_native_cost_refs": cost_missing,
             "subscription_usd": None, "exercise_total_usd": None,
             "status": "PARTIAL" if native else "UNATTESTED"}
    return {
        "schema_version": "LF_INTERVENTION_REPORT_V1",
        "request_id": p, "revision": rev, "exercise_conditions": freeze,
        "exercise_revision": cutoff, "terminal": terminal,
        "tasks": data["tasks"],
        "intervencion_manual": "SI" if interventions else "UNKNOWN",
        "intervention_count": None,
        "bounded_source_count": len(interventions) if not missing else None,
        "intervention_scope_limitations": scope_limitations,
        "observed_intervention_count": len(interventions),
        "intervention_missing": sorted(set(missing)),
        "by_code": {k: sorted(v) for k, v in sorted(summary.items())},
        "label_events": labels, "actions_history": runs, "costs": costs,
        "rows": data["rows"],
        "notes": ["PAULO_O_GPT: Paulo y GPT comparten identidad de GitHub; no se distinguen.",
                  "ALLOWED_HUMAN, CONSTRUCTOR_EXPECTED y EXAMINER_EXPECTED no cuentan como intervención.",
                  "Los hallazgos de aprobación prevista se separan de los actos operativos; no todo acto humano es un rescate.",
                  "Los eventos externos, sweeps globales y mantenimiento sin vínculo causal no se atribuyen por coincidencia temporal.",
                  "Los costes nativos observados son incrementales; no acreditan suscripción, consumo externo ni factura.",
                  "El historial de proofs es observacional; no sustituye el presupuesto efectivo gobernado."],
    }


def markdown(r: dict) -> str:
    count = r["intervention_count"]
    detail = (f"{count} hallazgos" if count is not None else
              f"total no acreditado; {r.get('observed_intervention_count', 0)} hallazgos observados")
    lines = [f"# Informe de intervenciones — `{r['request_id']}`", "",
             f"**INTERVENCION_MANUAL: {r['intervencion_manual']}** ({detail}) "
             f"· revisión `{r['revision'][:12]}` · tareas: {', '.join(r['tasks']) or '—'}", ""]
    freeze = r.get("exercise_conditions")
    if freeze is not None:
        lines += ["## Condiciones del ejercicio (F1.C)", "",
                  f"**{freeze['status']}** — no constituye certificación autónoma.", "",
                  f"Intake: `{freeze.get('intake_merge_sha', 'NO_ACREDITADO')}`",
                  f"Baseline Git: `{freeze.get('baseline_head_sha', 'NO_ACREDITADO')}`",
                  f"Árbol baseline: `{freeze.get('baseline_tree_sha', 'NO_ACREDITADO')}`",
                  f"Versión de ruta: `{freeze.get('route_sha256', 'NO_ACREDITADA')}`",
                  f"PG06: {freeze.get('pg06_baseline_status', 'NO_ACREDITADO')}", ""]
        for path, digest in sorted(freeze.get("request_input_sha256", {}).items()):
            lines.append(f"- Entrada `{path}`: `{digest}`")
        for path, item in sorted(freeze.get("generated_inputs", {}).items()):
            lines.append(f"- Entrada generada `{path}` @ `{item['commit']}`: `{item['sha256']}`")
        for path, policy in sorted(freeze.get("initial_scoped_policies", {}).items()):
            lines.append(f"- Política inicial `{path}`: " + json.dumps(policy, sort_keys=True, ensure_ascii=True))
        for seal in freeze.get("task_seals", []):
            lines.append("- Sello de tarea: " + json.dumps(seal, sort_keys=True, ensure_ascii=True))
        lines.append("PG06 receipts: " + freeze.get("pg06_receipt_status", "NO_ACREDITADOS"))
        s0=freeze.get("pg06_s0_inventory", {})
        lines.append("- S0 inventario CI: " + s0.get("status","NOT_ATTESTED"))
        for attempt in s0.get("attempts",[]):
            lines.append(f"  - Run {attempt['run_id']} / intento {attempt['run_attempt']}: {attempt['status']}")
        for plan in freeze.get("pg06_plan_history",[]):
            lines.append("- Plan: " + json.dumps({k:v for k,v in plan.items() if k!="s1_readback"},sort_keys=True,ensure_ascii=True))
            inv=plan.get("s1_readback",{})
            lines.append("  - S1 readback: " + inv.get("status","NOT_ATTESTED"))
            for attempt in inv.get("original",{}).get("attempts",[]):
                lines.append(f"  - Run {attempt['run_id']} / intento {attempt['run_attempt']}: {attempt['status']}")
        for receipt in freeze.get("pg06_command_receipts", []):
            lines.append("- Recibos CI por lote: " + json.dumps(receipt, sort_keys=True, ensure_ascii=True))
        for baseline in freeze.get("pg06_candidates", []):
            lines.append("- PG06-C4: " + json.dumps(baseline, sort_keys=True, ensure_ascii=True))
        for item in freeze["drift"]:
            lines.append("- Drift en `" + item["commit"] + "`: " + ", ".join("`"+p+"`" for p in item["paths"]))
        for reason in freeze["missing"]:
            lines.append("- Evidencia pendiente: " + reason)
        lines.append("")
    terminal = r.get("terminal")
    if terminal is not None:
        lines += ["## Resultado y cobertura terminal (F1.D)", "",
                  "Resultado: " + terminal["stage"],
                  "Estado observado: " + str(terminal["observed_stage"]),
                  "Lotes planificados / integrados: " + str(terminal["planned_count"]) + " / " +
                  str(terminal["integrated_count"]), ""]
        for lot in terminal["lots"]:
            lines.append("- Lote: " + json.dumps(lot, ensure_ascii=True, sort_keys=True))
        lines += ["H_REPORT SHA-256: " + str(terminal["report_sha256"]),
                  "Presupuesto efectivo terminal (si existe): " +
                  json.dumps(terminal["exhaustion"], ensure_ascii=True, sort_keys=True),
                  "Tiempos (segundos de calendario, no suma de tiempos de cómputo): " +
                  json.dumps(terminal["times"], ensure_ascii=True, sort_keys=True), ""]
        for reason in terminal["missing"]:
            lines.append("- Evidencia terminal pendiente: " + reason)
        lines += ["", "## Intervenciones y ejecuciones acreditables", "",
                  "Hallazgos observados: " + str(r["observed_intervention_count"]),
                  "Total de hallazgos: " + str(r["intervention_count"]), ""]
        for event in r["label_events"] + r["actions_history"]:
            lines.append("- " + json.dumps(event, ensure_ascii=True, sort_keys=True))
        for row in r["rows"]:
            if row["verdict"] == "INTERVENTION":
                lines.append("- Git: " + json.dumps(row, ensure_ascii=True, sort_keys=True))
        for reason in r["intervention_scope_limitations"]:
            lines.append("- Límite de cobertura: " + reason)
        for reason in r["intervention_missing"]:
            lines.append("- Cobertura de intervención pendiente: " + reason)
        lines += ["", "## Costes", "",
                  json.dumps(r["costs"], ensure_ascii=True, sort_keys=True), "",
                  "null / None significa no acreditado; no equivale a cero.", ""]
    if r["by_code"]:
        lines += ["| Código | Rutas / PR |", "|---|---|"]
        for code, paths in r["by_code"].items():
            lines.append(f"| `{code}` | {'<br>'.join('`'+x+'`' for x in paths)} |")
        lines.append("")
    auto = sum(1 for x in r["rows"] if x["verdict"] == "AUTOMATIC")
    tool = sorted({x["path"] for x in r["rows"] if x["verdict"] == "TOOLING"})
    exam = sum(1 for x in r["rows"] if x["verdict"] == "EXAMINER_EXPECTED")
    lines += [f"Automático: {auto} · Examinador (previsto): {exam} · Pedido (previsto): "
              f"{sum(1 for x in r['rows'] if x['verdict'] == 'ALLOWED_HUMAN')}", ""]
    if tool:
        lines += ["Cambios de herramientas de la ruta hechos durante el pedido (no cuentan): "
                  + ", ".join("`" + x + "`" for x in tool), ""]
    lines += ["> " + n for n in r["notes"]]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    choice = ap.add_mutually_exclusive_group(required=True)
    choice.add_argument("--request")
    choice.add_argument("--prepare-terminal-reports", type=Path)
    ap.add_argument("--rev", default="HEAD")
    ap.add_argument("--no-labels", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--markdown")
    a = ap.parse_args()
    if a.prepare_terminal_reports is not None:
        # Read-only entrypoint: the existing F1.B preparation function,
        # never the administrative close action. The caller job has read-only
        # permissions and publishes the same reports artifact as before.
        from pilot.orchestrator.request_finalize import prepare
        prepare(a.prepare_terminal_reports)
        return 0
    r = report(a.request, a.rev, not a.no_labels)
    raw = json.dumps(r, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if a.out:
        Path(a.out).write_text(raw, encoding="utf-8")
    if a.markdown:
        Path(a.markdown).write_text(markdown(r), encoding="utf-8")
    print(json.dumps({"request_id": r["request_id"], "intervencion_manual": r["intervencion_manual"],
                      "by_code": {k: len(v) for k, v in r["by_code"].items()}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
