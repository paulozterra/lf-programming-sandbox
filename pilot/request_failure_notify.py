#!/usr/bin/env python3
"""T9.1 independent failed-run watchdog; no execution of code from failed runs."""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[1]))
from pilot.config.project_config import storage_path, storage
import argparse
import importlib.util
import json
import os
import re

import sys
from pathlib import Path
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[0] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)
# The policy/watchdog are loaded in isolated python -I run_path tests too.
# Resolve this pinned module from the trusted script directory, never cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from generated_ci_selection import last_executed_ci_run
from native_registration_family import is_native_registration, registration_family

REPO = route_identity.ROUTE_REPO
ROUTES = {
    "T7 main request auto-admission (trusted, no model)": "PEDIDO_T7_FALLIDO",
    "T9 issue request intake": "PEDIDO_INTAKE_FALLIDO",
    "ci": "PEDIDO_CI_FALLIDO",
    "CP3.6 chain after Train merge or spent native failure": "PEDIDO_CADENA_FALLIDA",
    "LF policy C auto-integrate": "PEDIDO_POLITICA_C_FALLIDA",
    "T9 request terminal status and intervention report": "PEDIDO_FINALIZE_FALLIDO",
    "CP3.7 pinned PG06-PG14 evidence and H_REPORT": "PEDIDO_EVIDENCIA_FALLIDA",
    "LF Worker native (trusted workflow_run or manual, no API)": "PEDIDO_WORKER_FALLIDO",
    "CP3.5 native verified patch to draft PR": "PEDIDO_INTEGRACION_FALLIDA",
    "T9.2 trusted Train handoff dispatch": "PEDIDO_RELEVO_FALLIDO",
}
TIMEOUT_MINUTES = {
    "T7 main request auto-admission (trusted, no model)": 30,
    "T9 issue request intake": 25,
    "CP3.6 chain after Train merge or spent native failure": 40,
    "LF policy C auto-integrate": 27,
    "T9 request terminal status and intervention report": 27,
    "ci": 60,
    "CP3.7 pinned PG06-PG14 evidence and H_REPORT": 40,
    "LF Worker native (trusted workflow_run or manual, no API)": 40,
    "CP3.5 native verified patch to draft PR": 30,
    "T9.2 trusted Train handoff dispatch": 25,
}
SLUG = re.compile(r"(?:req-|lf/request/req-)([1-9][0-9]*)\b")


def route_name(run: dict) -> str:
    """Use trusted workflow identity, not GitHub's dynamic run-name."""
    path = str(run.get("path") or "").split("@")[0]
    if (path == ".github/workflows/t7-request.yml"
            and run.get("event") in ("workflow_dispatch", "push")):
        return "T7 main request auto-admission (trusted, no model)"
    mapping = {
        ".github/workflows/train-handoff.yml":
            "T9.2 trusted Train handoff dispatch",
        ".github/workflows/chain-lots.yml":
            "CP3.6 chain after Train merge or spent native failure",
        ".github/workflows/pg37-evidence.yml":
            "CP3.7 pinned PG06-PG14 evidence and H_REPORT",
        ".github/workflows/worker-native.yml":
            "LF Worker native (trusted workflow_run or manual, no API)",
        ".github/workflows/native-verified-integration.yml":
            "CP3.5 native verified patch to draft PR",
    }
    if path in mapping:
        return mapping[path]
    return str(run.get("name") or "")


def verified_stage_issue(api, run: dict) -> int | None:
    """Bind stage titles to a trusted merged PR's actual changed paths.

    Never parse arbitrary PR text or a user's suggested issue number. In
    particular CP3.6 PR 177 resolves to req-175 through the verified diff.
    """
    path = str(run.get("path") or "").split("@")[0]
    if path not in (".github/workflows/chain-lots.yml",
                    ".github/workflows/train-handoff.yml"):
        return None
    if run.get("event") != "workflow_dispatch":
        return None
    title = str(run.get("display_title") or "")
    if path == ".github/workflows/train-handoff.yml":
        match = re.fullmatch(r"Train handoff PR ([1-9][0-9]*)", title)
        if match:
            number, claimed = int(match.group(1)), None
        else:
            return None
    else:
        match = re.fullmatch(r"CP3[.]6 (?:req-([1-9][0-9]*) )?PR ([1-9][0-9]*)", title)
        if match is None:
            return None
        claimed, number = match.group(1), int(match.group(2))
    pr = api.api("GET", f"/pulls/{number}")
    if (pr.get("number") != number or pr.get("merged") is not True
            or pr.get("merge_commit_sha") != run.get("head_sha")
            or pr.get("base", {}).get("ref") != "main"
            or pr.get("base", {}).get("repo", {}).get("full_name") != REPO
            or pr.get("head", {}).get("repo", {}).get("full_name") != REPO
            or pr.get("user", {}).get("login") != route_identity.ACTIONS_BOT):
        return None
    branch = str(pr.get("head", {}).get("ref") or "")
    if not (re.fullmatch(r"lf/generated-t7/[0-9a-f]{12}(?:-req-[1-9][0-9]*)?", branch)
            or re.fullmatch(r"lf/native-integration/[a-z][a-z0-9_-]{0,31}-run-[1-9][0-9]*", branch)):
        return None
    files = api.api("GET", f"/pulls/{number}/files?per_page=100")
    if not isinstance(files, list) or len(files) >= 100:
        return None
    slugs = {m.group(1) for item in files if isinstance(item, dict)
             and (m := re.fullmatch(
                 r"pilot/runs/(req-[1-9][0-9]*)/(?:analysis|state|lots|chain_plan)[.]json",
                 str(item.get("filename") or "")))}
    # An integration PR can change application code only. The task -> slug
    # mapping is independently derived from a pinned plan on main.
    if not slugs and branch.startswith("lf/native-integration/"):
        task = branch[len("lf/native-integration/"):].rsplit("-run-", 1)[0]
        slugs = request_for_task(task)
    if len(slugs) != 1:
        return None
    slug = next(iter(slugs))
    if claimed and slug != f"req-{claimed}":
        return None
    return int(slug[4:])


def request_for_task(task: str) -> set[str]:
    """Resolve a registered task only through committed request plans."""
    from pathlib import Path
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", task):
        return set()
    root = Path(__file__).resolve().parents[1]
    slugs = set()
    for plan in (storage_path("requests_root", root=root)).glob("req-*/chain_plan.json"):
        if plan.is_symlink() or plan.parent.is_symlink():
            continue
        try:
            records = json.loads(plan.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        for row in records.get("bindings", []):
            registered = row.get("task_name") if isinstance(row, dict) else None
            if isinstance(registered, str) and (registered == task or
                    re.fullmatch(re.escape(registered) + r"(?:[2-9]|[1-9][0-9]+)", task)):
                slugs.add(plan.parent.name)
    return slugs


def _worker_title_task(run: dict) -> str | None:
    """The task named by a worker/integration run's versioned run-name."""
    path = str(run.get("path") or "").split("@")[0]
    title = str(run.get("display_title") or "")
    if path == ".github/workflows/native-verified-integration.yml":
        if not title.startswith("CP3.5 "):
            return None
        title = title[6:]
    elif path != ".github/workflows/worker-native.yml":
        return None
    task = None
    if (m := re.fullmatch(r"lf-native-([a-z][a-z0-9_-]{0,31})-a[123]-[0-9a-f]{40}", title)):
        task = m.group(1)
    elif (m := re.fullmatch(r"lf-native-(?:req-[1-9][0-9]*-)?([a-z][a-z0-9_-]{0,31})-a[123]", title)):
        task = m.group(1)
    elif (m := re.fullmatch(r"lf-native-auto-lf/native-proposal/([a-z][a-z0-9_-]{0,31})-[0-9a-f]{40}", title)):
        task = m.group(1)
    elif (m := INFRA_RETRY_TITLE.fullmatch(title)):
        # CHG-1040: T21's relaunch is notified like any Worker run ("si
        # vuelve a fallar, que avise como hoy").
        task = m.group(1)
    return task


# CHG-1040 (owner, 18/12/2026): T21 relaunches once a Worker run that failed
# before the admission. Its run-name is the relaunch ledger.
INFRA_RETRY_TITLE = re.compile(r"lf-native-infra-retry-([a-z][a-z0-9_-]{0,31})-([0-9a-f]{40})")
AUTO_TITLE = re.compile(r"lf-native-auto-lf/native-proposal/([a-z][a-z0-9_-]{0,31})-([0-9a-f]{40})")
INFRA_RELAUNCHED = "RUTA_INFRA_RELANZADA"
INFRA_PENDING = "RUTA_INFRA_RELANZAMIENTO_PENDIENTE"


def infra_retry_deferral(api, run: dict, jobs: list[dict], now: datetime | None = None) -> str | None:
    """CHG-1040: hold the notice of an automatic Worker run that failed
    before the admission while T21 relaunches it (or still can).

    * a relaunch ``lf-native-infra-retry-<task>-<sha>`` exists: the original
      is not notified (CHG-1041 already wrote its line on the issue); the
      relaunch, if it fails, is notified as always;
    * no relaunch yet and the run ended less than RETRY_GRACE_SECONDS ago:
      not yet (a later sweep looks again);
    * otherwise None: notified exactly as before.

    Classified by step position only (native_infra_retry.pre_admission_failure).
    One extra read (the Worker run listing), only for such a run."""
    if (route_name(run) != "LF Worker native (trusted workflow_run or manual, no API)"
            or run.get("event") != "workflow_run" or run.get("conclusion") != "failure"):
        return None
    match = AUTO_TITLE.fullmatch(str(run.get("display_title") or ""))
    if match is None or not isinstance(jobs, list) or len(jobs) != 1:
        return None
    try:
        from pilot.orchestrator.native_infra_retry import RETRY_GRACE_SECONDS, pre_admission_failure
    except Exception:  # never block a notice on the classifier
        return None
    if pre_admission_failure(jobs[0]) is None:
        return None
    task, sha = match.groups()
    listing = api.api("GET", "/actions/workflows/worker-native.yml/runs?per_page=100")
    rows = listing.get("workflow_runs") if isinstance(listing, dict) else None
    if not isinstance(rows, list):
        return None
    if any(isinstance(row, dict) and row.get("event") == "workflow_dispatch"
           and row.get("display_title") == f"lf-native-infra-retry-{task}-{sha}" for row in rows):
        return INFRA_RELAUNCHED
    try:
        ended = datetime.fromisoformat(str(run.get("updated_at")).replace("Z", "+00:00"))
    except ValueError:
        return None
    now = now or datetime.now(timezone.utc)
    if timedelta(0) <= now - ended < timedelta(seconds=RETRY_GRACE_SECONDS):
        return INFRA_PENDING
    return None


CP35_PATH = ".github/workflows/native-verified-integration.yml"


def _cp35_rows(api, event: str) -> list[dict]:
    listing = api.api("GET", "/actions/workflows/native-verified-integration.yml/runs"
                             f"?event={event}&per_page=100")
    rows = listing.get("workflow_runs") if isinstance(listing, dict) else None
    return [row for row in rows or [] if isinstance(row, dict) and type(row.get("id")) is int]


def _cp35_source(api, run: dict) -> int | None:
    """The Worker PASS run a CP3.5 run integrates (its title names it)."""
    from pilot.orchestrator.native_integration_replay import REPLAY_TITLE
    title = str(run.get("display_title") or "")
    match = REPLAY_TITLE.fullmatch(title)
    if match:
        return int(match.group(1))
    listing = api.api("GET", "/actions/workflows/worker-native.yml/runs?status=success&per_page=100")
    rows = listing.get("workflow_runs") if isinstance(listing, dict) else None
    found = [row["id"] for row in rows or [] if isinstance(row, dict)
             and type(row.get("id")) is int and "CP3.5 " + str(row.get("display_title")) == title]
    return found[0] if len(found) == 1 else None


def integration_retry_deferral(api, run: dict, jobs: list[dict],
                               now: datetime | None = None) -> str | None:
    """CHG-1233: hold the notice of a CP3.5 run that stopped before judging or
    publishing anything while CP3.6 relaunches it (or still can). Same answers
    and same one hour as infra_retry_deferral. The last allowed relaunch, or
    one that never came, is notified as always. Two reads, only for such a run."""
    if (str(run.get("path") or "").split("@")[0] != CP35_PATH
            or run.get("conclusion") != "failure" or type(run.get("id")) is not int
            or not isinstance(jobs, list) or len(jobs) != 1):
        return None
    try:
        from pilot.orchestrator.native_infra_retry import RETRY_GRACE_SECONDS
        from pilot.orchestrator.native_integration_replay import (
            MAX_RELAUNCHES, replay_title, unjudged_failure)
    except Exception:  # never block a notice on the classifier
        return None
    if unjudged_failure(jobs[0]) is None:
        return None
    source = _cp35_source(api, run)
    if source is None:
        return None
    relaunches = [row for row in _cp35_rows(api, "workflow_dispatch")
                  if row.get("display_title") == replay_title(source)]
    # A cancelled relaunch delivered nothing and has no notice of its own: it
    # spends the limit but never replaces this notice.
    later = [row for row in relaunches if row["id"] > run["id"]]
    if any(row.get("conclusion") not in ("cancelled", "skipped") for row in later):
        return INFRA_RELAUNCHED
    if len(relaunches) >= MAX_RELAUNCHES:
        return None
    try:
        # After a cancelled relaunch, the hour for the next one starts again.
        ended = max(datetime.fromisoformat(str(row.get("updated_at")).replace("Z", "+00:00"))
                    for row in [run, *later])
    except (ValueError, TypeError):
        return None
    now = now or datetime.now(timezone.utc)
    if timedelta(0) <= now - ended < timedelta(seconds=RETRY_GRACE_SECONDS):
        return INFRA_PENDING
    return None


def bound_integration_relaunch(api, run: dict) -> dict:
    """CHG-1233: a failed relaunch "CP3.5 recovery native-run-N" names no task,
    so its notice was lost. Give it the title of the automatic integration it
    relaunches, only when that one failed too. A conflict replay (T46) comes
    from an integration that succeeded and keeps its own notice."""
    from pilot.orchestrator.native_integration_replay import REPLAY_TITLE, WORKER_PATH
    match = REPLAY_TITLE.fullmatch(str(run.get("display_title") or ""))
    if str(run.get("path") or "").split("@")[0] != CP35_PATH or match is None:
        return run
    source = api.api("GET", f"/actions/runs/{match.group(1)}")
    if (not isinstance(source, dict) or source.get("conclusion") != "success"
            or str(source.get("path") or "").split("@")[0] != WORKER_PATH):
        return run
    title = "CP3.5 " + str(source.get("display_title") or "")
    if any(row.get("display_title") == title and row.get("conclusion") == "failure"
           for row in _cp35_rows(api, "workflow_run")):
        return dict(run, display_title=title)
    return run


def task_stage_issue(run: dict) -> int | None:
    """Bind worker and integration run titles to committed chain-plan tasks.

    The task is not a user-written PR title: it is the workflow's versioned
    run-name expression, and the matching plan must be unique.
    """
    task = _worker_title_task(run)
    if task is None:
        return None
    slugs = request_for_task(task)
    if len(slugs) != 1:
        return None
    return int(next(iter(slugs))[4:])


def verified_pg37_issue(api, run: dict) -> int | None:
    """Correlate CP3.7 to one bot-produced analysis PR via its source branch."""
    if str(run.get("path") or "").split("@")[0] != ".github/workflows/pg37-evidence.yml":
        return None
    title = str(run.get("display_title") or "")
    branch = title.removeprefix("CP3.7 ")
    if not re.fullmatch(r"lf/generated-t7/[0-9a-f]{12}(?:-req-[1-9][0-9]*)?", branch):
        return None
    prs = api.api("GET", f"/pulls?state=all&head={route_identity.head_filter(branch)}&per_page=100")
    if not isinstance(prs, list) or len(prs) >= 100:
        return None
    # The PR *list* endpoint does not guarantee a 'merged' boolean.
    # Fetch the exact PR detail before trusting its Train provenance.
    candidates = [row for row in prs if
                  row.get("head", {}).get("ref") == branch
                  and row.get("user", {}).get("login") == route_identity.ACTIONS_BOT
                  and type(row.get("number")) is int]
    if len(candidates) != 1:
        return None
    pr = api.api("GET", f"/pulls/{candidates[0]['number']}")
    if (pr.get("merged") is not True
            or pr.get("head", {}).get("ref") != branch
            or pr.get("user", {}).get("login") != route_identity.ACTIONS_BOT
            or pr.get("base", {}).get("ref") != "main"
            or pr.get("base", {}).get("repo", {}).get("full_name") != REPO
            or pr.get("head", {}).get("repo", {}).get("full_name") != REPO):
        return None
    files = api.api("GET", f"/pulls/{pr['number']}/files?per_page=100")
    if not isinstance(files, list) or len(files) >= 100:
        return None
    slugs = {m.group(1) for item in files if isinstance(item, dict)
             and (m := re.fullmatch(
                 r"pilot/runs/(req-[1-9][0-9]*)/(?:analysis|state|lots|chain_plan)[.]json",
                 str(item.get("filename") or "")))}
    return int(next(iter(slugs))[4:]) if len(slugs) == 1 else None


def resolve_issue(run: dict) -> int | None:
    """Only system-derived issue references; never mine arbitrary PR titles."""
    candidates = set()
    branch = re.fullmatch(r"lf/request/req-([1-9][0-9]*)",
                          str(run.get("head_branch") or ""))
    if branch:
        candidates.add(int(branch.group(1)))
    for pr in run.get("pull_requests") or []:
        if not isinstance(pr, dict):
            continue
        head = pr.get("head") or {}
        if not isinstance(head, dict):
            continue
        remote = head.get("repo") or {}
        if isinstance(remote, dict) and remote.get("full_name") not in (None, REPO):
            continue
        match = re.fullmatch(r"lf/request/req-([1-9][0-9]*)",
                             str(head.get("ref") or ""))
        if match:
            candidates.add(int(match.group(1)))
    title = str(run.get("display_title") or "")
    # The intake's run-name comes directly from github.event.issue.number.
    if run.get("name") == "T9 issue request intake":
        match = re.fullmatch(r"T9 intake req-([1-9][0-9]*)", title)
    elif route_name(run) == "T7 main request auto-admission (trusted, no model)":
        # workflow_dispatch title T7 <slug> is generated by the trusted
        # workflow from inputs.slug. Never mine arbitrary user-controlled titles.
        trusted_path = (str(run.get("path") or "").split("@")[0]
                        == ".github/workflows/t7-request.yml")
        name = str(run.get("name") or "")
        consistent = name == title or name == "T7 main request auto-admission (trusted, no model)"
        match = (re.fullmatch(r"T7 req-([1-9][0-9]*)", title)
                 if run.get("event") == "workflow_dispatch" and trusted_path
                 and consistent else None)
    elif route_name(run) == "CP3.6 chain after Train merge or spent native failure":
        match = re.fullmatch(r"CP3[.]6 req-([1-9][0-9]*) PR [1-9][0-9]*", title)
    elif run.get("name") == "LF policy C auto-integrate":
        match = re.fullmatch(r"Policy C lf/request/req-([1-9][0-9]*)", title)
    else:
        match = None
    if match:
        candidates.add(int(match.group(1)))
    return next(iter(candidates)) if len(candidates) == 1 else None


def generated_ci_issue(api, run: dict) -> int | None:
    """Bind failed CI from a generated branch to the original request.

    Bot authorship, branch, and exact run SHA are independently checked
    against the GitHub PR API. Never infer identity from a PR title/body.
    """
    if (str(run.get("path") or "").split("@")[0] != ".github/workflows/ci.yml"
            or run.get("conclusion") not in ("failure", "timed_out")):
        return None
    branch = run.get("head_branch")
    sha = run.get("head_sha")
    if not isinstance(branch, str) or not isinstance(sha, str) or not re.fullmatch(
            r"[0-9a-f]{40}", sha):
        return None
    direct = re.fullmatch(r"lf/request/req-([1-9][0-9]*)", branch)
    family, _task = registration_family(branch)
    register = family in ("registration", "auxiliary")
    integration = re.fullmatch(
        r"lf/native-integration/([a-z][a-z0-9_-]{0,31})-run-[1-9][0-9]*", branch)
    t7 = re.fullmatch(r"lf/generated-t7/[0-9a-f]{12}(?:-req-[1-9][0-9]*)?", branch)
    # CHG-0810 (H2): every bot family Policy C accepts maps to its request.
    exam = (re.fullmatch(r"lf/exam/([a-z][a-z0-9_-]{0,31})", branch)
            or re.fullmatch(r"lf/exam-retire/([a-z][a-z0-9_-]{0,31})-[0-9a-f]{12}", branch))
    registry = re.fullmatch(r"lf/implemented-registry/[0-9a-f]{12}", branch)
    if not any((direct, register, integration, t7, exam, registry)):
        return None
    prs = api.api("GET", f"/pulls?state=all&head={route_identity.head_filter(branch)}&per_page=100")
    if not isinstance(prs, list) or len(prs) >= 100:
        return None
    matches = [pr for pr in prs if isinstance(pr, dict)
               and (pr.get("user") or {}).get("login") == route_identity.ACTIONS_BOT
               and (pr.get("head") or {}).get("ref") == branch
               and (pr.get("head") or {}).get("sha") == sha
               and (pr.get("head") or {}).get("repo", {}).get("full_name") == REPO
               and type(pr.get("number")) is int]
    if len(matches) != 1:
        return None
    return bot_branch_request(api, branch, matches[0]["number"], sha)


REGISTRY_PATH = "pilot/registry/implemented.json"
_TASK = r"[a-z][a-z0-9_-]{0,31}"
_T7 = r"lf/generated-t7/[0-9a-f]{12}(?:-req-[1-9][0-9]*)?"
_T7_OWNED = r"pilot/runs/(req-[1-9][0-9]*)/(?:analysis|state|lots|chain_plan)[.]json"
_RUN_FILE = r"pilot/runs/(req-[1-9][0-9]*)/.+"


def _pr_files(api, number: int) -> list | None:
    files = api.api("GET", f"/pulls/{number}/files?per_page=100")
    return files if isinstance(files, list) and len(files) < 100 else None


def _unique_slug(files: list | None, pattern: str) -> int | None:
    if files is None:
        return None
    slugs = {m.group(1) for row in files if isinstance(row, dict)
             and (m := re.fullmatch(pattern, str(row.get("filename") or "")))}
    return int(next(iter(slugs))[4:]) if len(slugs) == 1 else None


def _plan_lots(slug: str) -> set[str]:
    """Lot ids bound in a request's committed chain plan (trusted checkout)."""
    plan = storage_path("requests_root", root=Path(__file__).resolve().parents[1]) / slug / "chain_plan.json"
    if plan.is_symlink() or plan.parent.is_symlink():
        return set()
    try:
        records = json.loads(plan.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return set()
    if not isinstance(records, dict) or records.get("request_id") not in (None, slug):
        return set()
    return {row["lot_id"] for row in records.get("bindings", [])
            if isinstance(row, dict) and isinstance(row.get("lot_id"), str)}


def _registry_entries(api, ref: str) -> list | None:
    import base64
    try:
        item = api.api("GET", f"/contents/{REGISTRY_PATH}?ref={ref}")
        data = json.loads(base64.b64decode(item["content"], validate=False))
    except (KeyError, TypeError, ValueError, urllib.error.HTTPError):
        return None
    entries = data.get("entries") if isinstance(data, dict) else None
    return entries if isinstance(entries, list) else None


def registry_request(api, sha: str) -> int | None:
    """CHG-0820: the request of the entries an implemented-registry PR adds or
    changes against main. Each entry names its request and lot; the lot must be
    bound in that request's committed chain plan, and all must agree."""
    if not re.fullmatch(r"[0-9a-f]{40}", str(sha)):
        return None
    head, main = _registry_entries(api, sha), _registry_entries(api, "main")
    if head is None or main is None:
        return None
    # CHG-0883: an earlier entry that only gains superseded_by is a
    # consequence of the correcting entry the PR adds; that entry names the
    # request, so the mark alone attributes nothing. CHG-0922: when the PR
    # adds no entry, the new mark's successor names it (below).
    def canon(row):
        if isinstance(row, dict):
            row = {k: v for k, v in row.items() if k != "superseded_by"}
        return json.dumps(row, sort_keys=True)
    known = {canon(row) for row in main}
    added = [row for row in head if canon(row) not in known]
    # CHG-0922: a registry PR can carry only new marks (the code that marks
    # changed after the correcting entry was already on main). Each new mark
    # names its successor's merge; the successor entry names the request.
    before = {canon(row): row.get("superseded_by") or [] for row in main
              if isinstance(row, dict)}
    for row in head:
        if not isinstance(row, dict) or canon(row) not in before:
            continue
        marks = row.get("superseded_by") or []
        if not isinstance(marks, list):
            return None
        for mark in marks:
            if mark in before[canon(row)]:
                continue
            successors = [x for x in head if isinstance(x, dict) and isinstance(mark, dict)
                          and x.get("merge_sha") == mark.get("merge_sha")]
            if not successors:
                return None
            added += [x for x in successors if x not in added]
    slugs = set()
    for row in added:
        slug = row.get("request") if isinstance(row, dict) else None
        if (not isinstance(slug, str) or not re.fullmatch(r"req-[1-9][0-9]*", slug)
                or row.get("lot") not in _plan_lots(slug)):
            return None
        slugs.add(slug)
    return int(next(iter(slugs))[4:]) if len(slugs) == 1 else None


def bot_branch_request(api, branch: str, number: int, sha: str,
                       files: list | None = None) -> int | None:
    """CHG-0820: the request of a verified bot PR, from the governed source of
    its branch family, never from its title or body:

    - lf/request/req-N: the branch itself;
    - native registration (and its auxiliaries), native integration, exam and
      exam retirement: the task in the branch, bound to exactly one request
      in the committed chain plans (lot registry: task_name -> request);
    - generated T7: the request files it writes (analysis/state/lots/plan);
    - implemented registry: its own request files if any (CHG-0810), else the
      request of the registry entries it adds, checked against the lot plan.
    The caller has already matched the PR (bot author, branch, HEAD, repo)."""
    branch = str(branch or "")
    direct = re.fullmatch(r"lf/request/req-([1-9][0-9]*)", branch)
    if direct:
        return int(direct.group(1))
    family, registered_task = registration_family(branch)
    task = registered_task if family in ("registration", "auxiliary") else None
    for pattern in (r"lf/native-integration/(" + _TASK + r")-run-[1-9][0-9]*",
                    r"lf/exam/(" + _TASK + r")",
                    r"lf/exam-retire/(" + _TASK + r")-[0-9a-f]{12}"):
        if task is None and (m := re.fullmatch(pattern, branch)):
            task = m.group(1)
    if task is not None:
        slugs = request_for_task(task)
        return int(next(iter(slugs))[4:]) if len(slugs) == 1 else None
    t7 = re.fullmatch(_T7, branch)
    registry = re.fullmatch(r"lf/implemented-registry/[0-9a-f]{12}", branch)
    if not (t7 or registry):
        return None
    files = _pr_files(api, number) if files is None else files
    if t7:
        return _unique_slug(files, _T7_OWNED)
    legacy = _unique_slug(files, _RUN_FILE)
    if legacy is not None:
        return legacy
    if files is not None and [row.get("filename") for row in files
                              if isinstance(row, dict)] == [REGISTRY_PATH]:
        return registry_request(api, sha)
    return None


def error_code(run: dict, jobs: list[dict]) -> str:
    name = route_name(run)
    base = run.get("failure_code") or ROUTES.get(name, "PEDIDO_RUTA_FALLIDA")
    # Conservatively stable codes: job outcomes are evidence, not guessed HTTP codes.
    if any(job.get("conclusion") == "timed_out" for job in jobs):
        return "PEDIDO_WORKFLOW_TIMEOUT"
    if run.get("conclusion") == "timed_out":
        return "PEDIDO_WORKFLOW_TIMEOUT"
    return base


def notification(run: dict, jobs: list[dict]) -> tuple[int, str, str] | None:
    if route_name(run) not in ROUTES or run.get("conclusion") not in ("failure", "timed_out"):
        return None
    if run.get("repository", {}).get("full_name") != REPO:
        return None
    head_repo = run.get("head_repository") or {}
    if (isinstance(head_repo, dict) and head_repo.get("full_name") not in (None, REPO)):
        return None
    issue = resolve_issue(run)
    if issue is None:
        return None
    code = error_code(run, jobs)
    url = run.get("html_url")
    if not isinstance(url, str) or not url.startswith("https://github.com/" + REPO + "/actions/runs/"):
        return None
    return issue, code, url


class Github:
    def __init__(self, token: str, read_token: str = ""):
        if not token:
            raise ValueError("RUTA_NOTIFIER_TOKEN_MISSING")
        self.token = token
        # CHG-0739: GETs use the route's read-only App token when the workflow
        # exposes LF_GH_READ_TOKEN; otherwise this same token. Writes never.
        # (Imported here: the module's own import closure stays unchanged.)
        from pilot.github_tokens import app_read_token
        self.read_token = read_token or app_read_token() or token

    def api(self, method: str, path: str, body=None):
        # CHG-0810: the only ".." allowed is the three-dot range of a compare
        # between two exact commit SHAs (H2's main_update_blocked).
        if not path.startswith("/") or (".." in path and not re.fullmatch(
                r"/compare/[0-9a-f]{40}\.\.\.[0-9a-f]{40}", path)):
            raise ValueError("RUTA_NOTIFIER_INVALID_PATH")
        content = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            "https://api.github.com/repos/" + REPO + path, method=method, data=content,
            headers={"Authorization": "Bearer " + (self.read_token if method == "GET"
                                                   else self.token),
                     "Accept": "application/vnd.github+json",
                     "Content-Type": "application/json",
                     "X-GitHub-Api-Version": "2022-11-28",
                     "User-Agent": "LF-request-failure-watchdog"})
        with urllib.request.urlopen(req, timeout=25) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("RUTA_NOTIFIER_API_OVERSIZE")
        return json.loads(data) if data else {}

    def pages(self, path):
        result = []
        for page in range(1, 11):
            sep = "&" if "?" in path else "?"
            part = self.api("GET", f"{path}{sep}per_page=100&page={page}")
            if not isinstance(part, list):
                raise ValueError("RUTA_NOTIFIER_INVALID_PAGE")
            result.extend(part)
            if len(part) < 100:
                return result
        raise ValueError("RUTA_NOTIFIER_PAGINATION")


def notification_lifecycle(api, number):
    """A watchdog notice is a request mutation, not merely observation."""
    from pilot.orchestrator.request_lifecycle import request_state, OPEN, inactive_reason, RequestStateError
    try:
        state = request_state(f"req-{number}", lambda path: api.api("GET", "/" + path))
        return None if state == OPEN else inactive_reason(state)
    except RequestStateError:
        return "REQUEST_STATE_UNRESOLVED"


T7_ROUTE = "T7 main request auto-admission (trusted, no model)"
BOT_LOGINS = (route_identity.ACTIONS_BOT, *route_identity.ACTIONS_BOT_ALIASES)


# CHG-1219 (E1-c): the T7 step that fails the run after the destination gate
# took a request out of it (.github/workflows/t7-request.yml).
DESTINATION_GATE_STEP = "Fail the run when the destination gate blocked a request"


def destination_gate_only(jobs) -> bool:
    """True when the only failed step of the run is the destination gate's.
    Any other failed step (or none, or odd data): False, notify as before."""
    failed = []
    for job in jobs or []:
        if not isinstance(job, dict):
            return False
        for step in job.get("steps") or []:
            if not isinstance(step, dict):
                return False
            if step.get("conclusion") in ("failure", "timed_out", "cancelled"):
                failed.append(step.get("name"))
    return failed == [DESTINATION_GATE_STEP]


def t7_admitted_on_remote(api, number: int) -> str | None:
    """CHG-0808 (H3): why req-<number> is already admitted by T7 on the remote
    (its analysis on main, or an open generated T7 PR touching its folder).
    Any doubt (API error, odd data) answers None: notify as before (rule 8)."""
    folder = f"pilot/runs/req-{number}"
    try:
        for name in ("analysis.json", "state.json"):
            try:
                found = api.api("GET", f"/contents/{folder}/{name}?ref=main")
            except urllib.error.HTTPError as error:
                if error.code != 404:
                    return None
                continue
            if isinstance(found, dict) and found.get("type") == "file":
                return "MAIN_ANALYSIS"
        for pr in api.pages("/pulls?state=open"):
            if not (isinstance(pr, dict) and type(pr.get("number")) is int
                    and str((pr.get("head") or {}).get("ref") or "").startswith("lf/generated-t7/")
                    and (pr.get("user") or {}).get("login") in BOT_LOGINS):
                continue
            files = api.pages(f"/pulls/{pr['number']}/files")
            if any(isinstance(row, dict) and str(row.get("filename") or "").startswith(folder + "/")
                   for row in files):
                return f"GENERATED_PR_OPEN:{pr['number']}"
    except Exception:  # noqa: BLE001 - doubt keeps the historical notice
        return None
    return None


def emit(api: Github, run: dict, jobs: list[dict]) -> str:
    # CI for a generated branch can have no issue in its run-name. Resolve
    # its bot PR and committed task/plan before using the standard notifier.
    linked_ci = generated_ci_issue(api, run)
    if linked_ci is not None:
        run = dict(run, head_branch=f"lf/request/req-{linked_ci}")
    # For post-Train stages, the run's branch is main; use the real merged
    # PR's files instead of pretending main is an lf/request/ branch.
    stage = route_name(run)
    path = str(run.get("path") or "").split("@")[0]
    if (path in (".github/workflows/chain-lots.yml",
                 ".github/workflows/train-handoff.yml")
            and run.get("event") == "workflow_dispatch"):
        linked = verified_stage_issue(api, run)
        if linked is None:
            return "RUTA_NO_ISSUE_ASSOCIATION"
        run = dict(run, head_branch=f"lf/request/req-{linked}")
    elif path in (".github/workflows/worker-native.yml",
                    ".github/workflows/native-verified-integration.yml"):
        linked = task_stage_issue(run)
        if linked is None:
            return "RUTA_NO_ISSUE_ASSOCIATION"
        run = dict(run, head_branch=f"lf/request/req-{linked}")
    elif path == ".github/workflows/pg37-evidence.yml":
        linked = verified_pg37_issue(api, run)
        if linked is None:
            return "RUTA_NO_ISSUE_ASSOCIATION"
        run = dict(run, head_branch=f"lf/request/req-{linked}")
    hit = notification(run, jobs)
    if hit is None:
        return "RUTA_NO_ISSUE_ASSOCIATION"
    number, code, url = hit
    trusted_origin = run.get("name") != "T9 issue request intake"
    if trusted_origin:
        # Branch-title strings alone are insufficient: verify the original
        # lf/request/ PR was created by the trusted bot, including after merge.
        prs = api.api("GET", f"/pulls?state=all&head={route_identity.ROUTE_OWNER}:lf/request/req-{number}&per_page=100")
        if not isinstance(prs, list) or not any(
                isinstance(pr, dict) and isinstance(pr.get("user"), dict)
                and pr["user"].get("login") == route_identity.ACTIONS_BOT
                and isinstance(pr.get("head"), dict)
                and pr["head"].get("ref") == f"lf/request/req-{number}"
                for pr in prs):
            return "RUTA_PR_ORIGEN_NO_CONFIABLE"
    issue = api.api("GET", f"/issues/{number}")
    if issue.get("pull_request") or issue.get("state") != "open":
        return "RUTA_ISSUE_NOT_OPEN"
    labels = {x.get("name") for x in issue.get("labels", [])}
    # The issue must have come through the T9 template, not an arbitrary number.
    if "lf-request" not in labels and not trusted_origin:
        return "RUTA_ISSUE_NOT_LF_REQUEST"
    # T51: source ID + terminal conclusion is the idempotence key.
    # The existing bot issue comments are the durable store; accept legacy
    # T9.1 markers too, so a rollout cannot re-notify earlier failures.
    conclusion = run.get("conclusion")
    if conclusion not in ("failure", "timed_out"):
        return "RUTA_NO_ISSUE_ASSOCIATION"
    marker = f"<!-- LF_ROUTE_FAILURE_RUN:{run['id']}:{conclusion} -->"
    legacy = f"<!-- LF_ROUTE_FAILURE_RUN:{run['id']} -->"
    comments = api.pages(f"/issues/{number}/comments")
    if any((marker in str(c.get("body", "")) or legacy in str(c.get("body", "")))
           for c in comments if c.get("user", {}).get("login") == route_identity.ACTIONS_BOT):
        return "RUTA_ALREADY_NOTIFIED"
    # CHG-1219 (E1-c): a T7 run failed only by its destination gate was already
    # notified by T7 itself (the code, once per request and code, and the
    # blocked label). No second comment; the label is already there.
    if (stage == T7_ROUTE and destination_gate_only(jobs)
            and route_identity.LABEL_REQUEST_BLOCKED in labels
            and any(f"<!-- LF_DESTINATION_BLOCK:req-{number}:" in str(c.get("body", ""))
                    for c in comments if c.get("user", {}).get("login") == route_identity.ACTIONS_BOT)):
        return "RUTA_DESTINO_YA_AVISADO"
    stop = notification_lifecycle(api, number)
    if stop:
        return stop
    # CHG-0808 (H3): a failed T7 of a request whose admission already exists
    # (the other T7 run of the same merge did it) does not block the request.
    admitted = t7_admitted_on_remote(api, number) if stage == T7_ROUTE else None
    if admitted is not None:
        api.api("POST", f"/issues/{number}/comments", {"body": (
            f"{marker}\nT7 duplicado inofensivo: `T7_DUPLICADO_INOFENSIVO` ({admitted}).\n"
            f"Corrida: {url}\nLa admisión del pedido ya existe; no se bloquea el pedido.")})
        return "RUTA_T7_DUPLICADO_INOFENSIVO"
    # T17 only comments on generated PR CI failures; it must not add labels.
    if "lf-request-blocked" not in labels and linked_ci is None:
        try:
            api.api("POST", f"/issues/{number}/labels",
                    {"labels": ["lf-request-blocked"]})
        except urllib.error.HTTPError as error:
            if error.code not in (404, 422):
                raise
            # On first use bootstrap the repository label, then retry.
            stop = notification_lifecycle(api, number)
            if stop:
                return stop
            try:
                api.api("POST", "/labels", {
                    "name": "lf-request-blocked",
                    "color": "B60205",
                    "description": "La ruta del pedido requiere intervención"})
            except urllib.error.HTTPError as race:
                if race.code != 422:
                    raise
            stop = notification_lifecycle(api, number)
            if stop:
                return stop
            api.api("POST", f"/issues/{number}/labels",
                    {"labels": ["lf-request-blocked"]})
    ci_link = run.get("main_ci_url")
    extra = (f"CI exacto de main: {ci_link}\n" if isinstance(ci_link, str)
             and ci_link.startswith("https://github.com/" + REPO + "/actions/runs/") else "")
    stop = notification_lifecycle(api, number)
    if stop:
        return stop
    # F4.3 (CHG-0791): a failed Worker run is split by its S1 verdict.
    defect, why = (s1_defect_type(comments, _worker_title_task(run), run.get("id"))
                   if code == WORKER_CODE else (None, None))
    body, ekb_code, info = notice(code, defect, why, marker, url, extra, run.get("id"))
    api.api("POST", f"/issues/{number}/comments", {"body": body})
    if info:
        report(info)
    if ekb_code is not None:
        ekb_candidate(ekb_code, run, number)
    return "RUTA_NOTIFIED"


# ---------------------------------------------------------------------------
# F4.3 (CHG-0791): PEDIDO_WORKER_FALLIDO split by the S1 defect_type
# ---------------------------------------------------------------------------
WORKER_CODE = "PEDIDO_WORKER_FALLIDO"
# Owner decision (02/12 and 03/12): the builder's own errors never go to the
# route EKB; examiner and infrastructure defects get their own catalogue rows;
# anything not conclusive keeps the historical behaviour (rule 8).
WORKER_EKB_BY_DEFECT = {
    "DEFECTO_EXAMEN": "PEDIDO_WORKER_FALLIDO_EXAMEN",
    "DEFECTO_INFRAESTRUCTURA": "PEDIDO_WORKER_FALLIDO_INFRAESTRUCTURA",
}
PROPOSAL_DEFECT = "DEFECTO_PROPUESTA"


def s1_defect_type(comments: list, task: str | None, run_id) -> tuple[str | None, str]:
    """The S1 defect_type of one Worker run, from its canonical S2 verdict.

    Only bot comments that re-render byte for byte (native_s2_signal.parse_verdict)
    count. Returns (defect, reason); defect is None when it cannot be determined."""
    if not isinstance(task, str) or type(run_id) is not int:
        return None, "TASK_OR_RUN_UNKNOWN"
    try:
        worker = str(Path(__file__).resolve().parent / "worker_v08")
        if worker not in sys.path:
            sys.path.insert(0, worker)
        from native_s2_signal import parse_verdict
    except Exception:  # never block the notice on the reader
        return None, "S2_READER_UNAVAILABLE"
    found = set()
    for comment in comments or []:
        try:
            value = parse_verdict(comment)
        except Exception:
            value = None
        if value is not None and value["task"] == task and value["run_id"] == run_id:
            found.add(value["defect_type"])
    if not found:
        return None, "S2_VERDICT_MISSING"
    if len(found) > 1:
        return None, "S2_VERDICT_CONFLICT"
    defect = found.pop()
    if defect == PROPOSAL_DEFECT or defect in WORKER_EKB_BY_DEFECT:
        return defect, "S2_VERDICT"
    return None, "S2_DEFECT_" + defect


def notice(code: str, defect: str | None, why: str | None, marker: str, url: str,
           extra: str, run_id=None) -> tuple[str, str | None, str | None]:
    """Pure: (comment body, EKB code or None, information line or None)."""
    classic = (f"{marker}\nRuta bloqueada: `{code}`.\nCorrida: {url}\n"
               + extra + "El pedido permanece abierto para revisión.")
    if code != WORKER_CODE:
        return classic, code, None
    if defect == PROPOSAL_DEFECT:
        return (f"{marker}\nLa propuesta no pasó la verificación: `{code}` "
                f"(dictamen S1 `{PROPOSAL_DEFECT}`).\nCorrida: {url}\n"
                + extra + "El pedido permanece abierto para revisión."), None, None
    if defect in WORKER_EKB_BY_DEFECT:
        return classic, WORKER_EKB_BY_DEFECT[defect], None
    return classic, code, f"DEFECT_TYPE_INDETERMINADO:{why or 'UNKNOWN'}:{run_id}"


def report(info: str) -> None:
    """Make an undetermined split visible in the watchdog output (never blocks)."""
    print(info, file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write(info + "\n")
        except OSError:
            pass


def ekb_candidate(code: str, run: dict, number: int) -> None:
    """T56: hand the notified failure to the trusted EKB step (file only).

    Written once per newly notified run (the marker above is idempotent), so
    the EKB recurrence count follows real failures. Never blocks notifying."""
    path = os.environ.get("LF_ROUTE_EKB_CANDIDATES")
    if not path or not isinstance(run.get("id"), int):
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"code": code, "run_id": run["id"],
                                     "request": f"req-{number}"}) + "\n")
    except OSError:
        pass


def notify_global_cp36_sweep(api: Github, run: dict) -> str:
    """Report a failed trusted-main CP3.6 sweep even without one source PR.

    Notification is comment-only; a single reusable route-alert issue is used
    when there are no verifiably affected open LF requests.
    """
    if (route_name(run) != "CP3.6 chain after Train merge or spent native failure"
            or run.get("event") != "workflow_dispatch"
            or run.get("conclusion") not in ("failure", "timed_out")
            or run.get("head_branch") != "main"
            or not re.fullmatch(r"CP3[.]6 [1-9][0-9]*",
                                str(run.get("display_title") or ""))
            or type(run.get("id")) is not int):
        return "RUTA_NOT_GLOBAL_CP36_SWEEP"
    marker = f"<!-- LF_CP36_GLOBAL_SWEEP:{run['id']} -->"
    link = (run.get("html_url") if isinstance(run.get("html_url"), str)
            and run["html_url"].startswith("https://github.com/" + REPO + "/actions/runs/")
            else "https://github.com/" + REPO + "/actions/runs/" + str(run["id"]))
    targets = []
    for issue in api.pages("/issues?state=open&labels=lf-request"):
        if not isinstance(issue, dict) or issue.get("pull_request") or issue.get("state") != "open":
            continue
        number = issue.get("number")
        if type(number) is not int or number <= 0:
            continue
        # A real route request must already be present on trusted main.
        try:
            source = api.api("GET", f"/contents/pilot/runs/req-{number}/request_meta.json?ref=main")
            import base64
            raw = base64.b64decode(source["content"], validate=False)
            meta = json.loads(raw)
        except (KeyError, TypeError, ValueError, urllib.error.HTTPError):
            continue
        if isinstance(meta, dict) and meta.get("issue") == number and not notification_lifecycle(api, number):
            targets.append(number)
    request_targets = set(targets)
    if not targets:
        title = "[LF ROUTE ALERT] CP3.6 global sweep"
        alerts = api.pages("/issues?state=open")
        matches = [x for x in alerts if isinstance(x, dict)
                   and x.get("title") == title and not x.get("pull_request")]
        if matches:
            targets = [matches[0]["number"]]
        else:
            created = api.api("POST", "/issues", {
                "title": title,
                "body": "Alerta única de la ruta LF para fallos globales de CP3.6. "
                        "No contiene datos sensibles ni crea etiquetas."})
            targets = [created["number"]]
    for number in sorted(set(targets)):
        comments = api.pages(f"/issues/{number}/comments")
        if any(marker in str(item.get("body", "")) for item in comments
               if isinstance(item, dict)):
            continue
        if number in request_targets and notification_lifecycle(api, number):
            continue
        api.api("POST", f"/issues/{number}/comments", {
            "body": marker + "\nCP3.6: fallo global del barrido; ningún pedido "
                    "debe quedar sin alerta. Corrida: " + link
                    + "\nSin etiquetas nuevas. Revisar integridad del main y el workflow."})
    return "RUTA_GLOBAL_CP36_NOTIFIED"


REGISTRY_ALERT_TITLE = "[LF ROUTE ALERT] registro de implementados"


def notify_registry_unattributed(api: Github, run: dict) -> str:
    """CHG-0922: failed CI of a bot implemented-registry PR that no open
    request can take (registry_request finds none, or its issue is closed)
    is never silent: one comment per run on a single reusable route-alert
    issue, comment-only, no labels and no PR content."""
    branch, sha = str(run.get("head_branch") or ""), str(run.get("head_sha") or "")
    if (str(run.get("path") or "").split("@")[0] != ".github/workflows/ci.yml"
            or run.get("conclusion") not in ("failure", "timed_out")
            or not re.fullmatch(r"lf/implemented-registry/[0-9a-f]{12}", branch)
            or not re.fullmatch(r"[0-9a-f]{40}", sha)
            or type(run.get("id")) is not int):
        return "RUTA_NOT_REGISTRY_PR"
    prs = api.api("GET", f"/pulls?state=all&head={route_identity.head_filter(branch)}&per_page=100")
    if not isinstance(prs, list) or len(prs) >= 100:
        return "RUTA_NOT_REGISTRY_PR"
    matches = [pr for pr in prs if isinstance(pr, dict)
               and (pr.get("user") or {}).get("login") == route_identity.ACTIONS_BOT
               and (pr.get("head") or {}).get("ref") == branch
               and (pr.get("head") or {}).get("sha") == sha
               and (pr.get("head") or {}).get("repo", {}).get("full_name") == REPO
               and type(pr.get("number")) is int]
    if len(matches) != 1:
        return "RUTA_NOT_REGISTRY_PR"
    number = matches[0]["number"]
    marker = f"<!-- LF_REGISTRY_CI_UNATTRIBUTED:{run['id']} -->"
    alerts = [x for x in api.pages("/issues?state=open") if isinstance(x, dict)
              and x.get("title") == REGISTRY_ALERT_TITLE and not x.get("pull_request")]
    if alerts:
        target = alerts[0]["number"]
        if any(marker in str(item.get("body", "")) for item in api.pages(f"/issues/{target}/comments")
               if isinstance(item, dict)):
            return "RUTA_REGISTRY_ALERT_ALREADY_NOTIFIED"
    else:
        target = api.api("POST", "/issues", {
            "title": REGISTRY_ALERT_TITLE,
            "body": "Alerta única de la ruta LF para PRs del registro de implementados que "
                    "ningún pedido abierto puede recibir. Sin datos sensibles ni etiquetas."})["number"]
    link = "https://github.com/" + REPO + "/actions/runs/" + str(run["id"])
    api.api("POST", f"/issues/{target}/comments", {
        "body": marker + f"\n`REGISTRO_SIN_PEDIDO`: falló el CI del PR #{number} del registro de "
                "implementados y ningún pedido abierto lo puede recibir. Corrida: " + link
                + "\nRevisar el PR; el registro solo entra por su rama gobernada."})
    return "RUTA_REGISTRY_ALERT_NOTIFIED"


def notify_t20_retry_exhaustion(api: Github, run: dict) -> str:
    """Report a failed second CI from an authenticated one-HEAD bot retry.

    The first failed run is not exhaustion. The HEAD and latest *executed*
    CI are independently matched, and labels are never changed.
    """
    if ((str(run.get("path") or "").split("@")[0] != ".github/workflows/ci.yml")
            or run.get("event") != "workflow_dispatch"
            or run.get("status") != "completed"
            or run.get("conclusion") not in ("failure", "timed_out")
            or type(run.get("id")) is not int
            or not re.fullmatch(r"[0-9a-f]{40}", str(run.get("head_sha") or ""))):
        return "T20_NOT_RETRY_EXHAUSTION"
    sha, branch = run["head_sha"], str(run.get("head_branch") or "")
    if not branch.startswith("lf/"):
        return "T20_NOT_RETRY_EXHAUSTION"
    prs = api.api("GET", "/pulls?state=open&head=" + route_identity.head_filter(branch) + "&per_page=100")
    if not isinstance(prs, list) or len(prs) >= 100:
        return "T20_RETRY_PR_NOT_VERIFIED"
    matched = [p for p in prs if isinstance(p, dict)
               and (p.get("user") or {}).get("login") == route_identity.ACTIONS_BOT
               and (p.get("head") or {}).get("sha") == sha
               and (p.get("head") or {}).get("ref") == branch
               and (p.get("head") or {}).get("repo", {}).get("full_name") == REPO
               and (p.get("base") or {}).get("ref") == "main"
               and type(p.get("number")) is int]
    if len(matched) != 1:
        return "T20_NOT_RETRY_EXHAUSTION"
    pr = matched[0]["number"]
    # Only a bot-authored retry marker can authorize an exhaustion alert.
    comments = api.pages(f"/issues/{pr}/comments")
    marker = re.compile(
        r"<!-- LF_T20_CI_RETRY:" + str(pr) + ":" + sha +
        r":([1-9][0-9]*) -->")
    origins = [int(m.group(1)) for row in comments if isinstance(row, dict)
               and (row.get("user") or {}).get("login") == route_identity.ACTIONS_BOT
               for m in marker.finditer(str(row.get("body") or ""))]
    if len(set(origins)) != 1 or run["id"] <= origins[0]:
        return "T20_NOT_RETRY_EXHAUSTION"
    runs = api.api("GET", f"/actions/workflows/ci.yml/runs?head_sha={sha}&per_page=100")
    rows = runs.get("workflow_runs")
    if (not isinstance(rows, list) or type(runs.get("total_count")) is not int
            or runs["total_count"] >= 100):
        return "T20_RETRY_RUNS_UNVERIFIED"
    latest = last_executed_ci_run([
        row for row in rows if isinstance(row, dict)
        and row.get("head_sha") == sha and row.get("head_branch") == branch
        and row.get("event") in ("workflow_dispatch", "pull_request", "push")
        and (row.get("path") or "").split("@")[0] == ".github/workflows/ci.yml"])
    if latest is None or latest.get("id") != run["id"]:
        return "T20_RETRY_SUPERSEDED"
    # Match the issue from the bot PR's changed filenames, never from its
    # title, body, or a caller-controlled issue number.
    # CHG-0820: integration and registration PRs change only product files;
    # their request comes from the branch family's governed source. Both
    # sources must agree when both answer; the filename one is kept (rule 8).
    files = _pr_files(api, pr)
    legacy = _unique_slug(files, r"pilot/runs/(req-[1-9][0-9]*)/.*")
    governed = bot_branch_request(api, branch, pr, sha, files=files)
    if governed is not None and legacy is not None and governed != legacy:
        return "T20_RETRY_ISSUE_UNMAPPED"
    number = governed if governed is not None else legacy
    if number is None:
        return "T20_RETRY_ISSUE_UNMAPPED"
    slug = f"req-{number}"
    import base64
    try:
        metadata = api.api("GET", f"/contents/pilot/runs/{slug}/request_meta.json?ref=main")
        raw = base64.b64decode(metadata["content"], validate=False)
        source = json.loads(raw)
    except (KeyError, TypeError, ValueError, urllib.error.HTTPError):
        return "T20_RETRY_ISSUE_UNVERIFIED"
    if not isinstance(source, dict) or source.get("issue") != number:
        return "T20_RETRY_ISSUE_UNVERIFIED"
    issue = api.api("GET", f"/issues/{number}")
    if (issue.get("number") != number or issue.get("state") != "open"
            or issue.get("pull_request")
            or "lf-request" not in {l.get("name") for l in issue.get("labels", [])}):
        return "T20_RETRY_ISSUE_UNVERIFIED"
    done = f"<!-- LF_T20_CI_RETRY_EXHAUSTED:{pr}:{sha} -->"
    stuck_marker = f"<!-- LF_BOT_CI_STUCK:{pr}:{sha} -->"
    bodies = [str(row.get("body") or "") for row in api.pages(f"/issues/{number}/comments")
              if isinstance(row, dict)
              and (row.get("user") or {}).get("login") == route_identity.ACTIONS_BOT]
    notified = any(done in body for body in bodies)
    if notified and any(stuck_marker in body for body in bodies):
        return "T20_RETRY_EXHAUSTION_ALREADY_NOTIFIED"
    # CHG-0810 (H2): after T20, either T20_MAIN_UPDATE can still bring main
    # into the branch (in recovery, no label) or nothing automatic is left
    # (stuck: visible label). One notice per (PR, HEAD) and state.
    blocked = main_update_blocked(api, pr, sha, branch, comments)
    if notified and blocked in (None, "UNKNOWN"):
        return "T20_RETRY_EXHAUSTION_ALREADY_NOTIFIED"
    link = "https://github.com/" + REPO + "/actions/runs/" + str(run["id"])
    if blocked in (None, "UNKNOWN"):
        state = ("\nEstado: `PEDIDO_CI_BOT_EN_RECUPERACION`: T20_MAIN_UPDATE integrará main "
                 "en la rama en el próximo barrido CP3.6." if blocked is None else
                 "\nEstado de la recuperación no determinado; no se agregaron etiquetas.")
    else:
        state = ("\n" + stuck_marker + "\nEstado: `PEDIDO_CI_BOT_TRABADO` (" + blocked +
                 "): no queda recuperación automática para este HEAD. Se agrega "
                 "`lf-request-blocked`.")
    if notified:
        body = ("CI del PR del bot #" + str(pr) + ", HEAD " + sha + ". Corrida fallida: "
                + link + state)
    else:
        body = (done + "\nCI_RETRY_EXHAUSTED: CI del PR del bot #" + str(pr) +
                " volvió a fallar tras el único reintento por HEAD " + sha +
                ". Corrida fallida: " + link +
                ". No se volverá a despachar para ese HEAD. "
                "Revisar infraestructura/Playwright." + state)
    stop = notification_lifecycle(api, number)
    if stop:
        return stop
    if blocked not in (None, "UNKNOWN"):
        api.api("POST", f"/issues/{number}/labels", {"labels": ["lf-request-blocked"]})
    api.api("POST", f"/issues/{number}/comments", {"body": body})
    return ("T20_RETRY_EXHAUSTION_STUCK_NOTIFIED" if blocked not in (None, "UNKNOWN")
            else "T20_RETRY_EXHAUSTION_NOTIFIED")


def main_update_blocked(api, pr: int, sha: str, branch: str, pr_comments: list) -> str | None:
    """CHG-0810 (H2): why T20_MAIN_UPDATE (CHG-0809) cannot act on this red
    HEAD now, None if it can, "UNKNOWN" on any doubt (then no label: the
    historical behaviour, rule 8)."""
    try:
        from pilot.auto_integrate import accepted_branch_kind
        from pilot.orchestrator.bot_main_update import (BOT_EMAIL, MAX_UPDATES, ledger,
                                                         updatable)
        if not updatable(accepted_branch_kind(branch)):
            return "FAMILIA_SIN_ACTUALIZACION"
        done = ledger(pr_comments, pr)
        if len(done) >= MAX_UPDATES:
            return "ACTUALIZACIONES_AGOTADAS"
        main = api.api("GET", "/commits/main").get("sha")
        if not isinstance(main, str) or not re.fullmatch(r"[0-9a-f]{40}", main):
            return "UNKNOWN"
        if any(tried == main for _, tried in done):
            return "MAIN_YA_PROBADO"
        compare = api.api("GET", f"/compare/{main}...{sha}")
        if type(compare.get("behind_by")) is not int:
            return "UNKNOWN"
        if compare["behind_by"] < 1:
            return "MAIN_SIN_CAMBIOS"
        commits = compare.get("commits")
        if not isinstance(commits, list) or not commits or any(
                (((c or {}).get("commit") or {}).get(who) or {}).get("email") != BOT_EMAIL
                for c in commits for who in ("author", "committer")):
            return "COMMITS_NO_BOT"
        return None
    except Exception:  # noqa: BLE001 - doubt keeps the historical notice
        return "UNKNOWN"


def check_run(api: Github, run: dict) -> str:
    # T51 fast path: a successful/nonterminal source has no failure to
    # notify; avoid jobs, CI history, issue pages and global sweeps.
    if run.get("conclusion") not in ("failure", "timed_out"):
        return "RUTA_SOURCE_NOT_FAILED"
    exhausted = notify_t20_retry_exhaustion(api, run)
    if exhausted not in ("T20_NOT_RETRY_EXHAUSTION", "T20_RETRY_SUPERSEDED"):
        return exhausted
    # A webhook/scheduled sweep may see a later unexecuted action_required
    # event on the same generated PR SHA. Notify from the latest *executed*
    # CI only; never mark a newer successful PR as failed.
    branch = str(run.get("head_branch") or "")
    sha = str(run.get("head_sha") or "")
    generated = (
        is_native_registration(branch)
        or re.fullmatch(r"lf/native-integration/[a-z][a-z0-9_-]{0,31}-run-[1-9][0-9]*", branch)
        or re.fullmatch(r"lf/generated-t7/[0-9a-f]{12}(?:-req-[1-9][0-9]*)?", branch)
        or re.fullmatch(r"lf/request/req-[1-9][0-9]*", branch)
        or re.fullmatch(r"lf/exam/[a-z][a-z0-9_-]{0,31}", branch)
        or re.fullmatch(r"lf/exam-retire/[a-z][a-z0-9_-]{0,31}-[0-9a-f]{12}", branch)
        or re.fullmatch(r"lf/implemented-registry/[0-9a-f]{12}", branch)
    )
    if (generated and route_name(run) == "ci"
            and re.fullmatch(r"[0-9a-f]{40}", sha)):
        response = api.api("GET", f"/actions/workflows/ci.yml/runs?head_sha={sha}&per_page=100")
        rows = response.get("workflow_runs", [])
        if (not isinstance(rows, list) or response.get("total_count", 101) > 100):
            return "RUTA_CI_EVIDENCIA_INCOMPLETA"
        latest = last_executed_ci_run([
            row for row in rows if isinstance(row, dict)
            and row.get("head_branch") == branch and row.get("head_sha") == sha
            and row.get("event") in ("workflow_dispatch", "pull_request", "push")])
        if latest is None or latest.get("id") != run.get("id"):
            return "RUTA_CI_SUPERADA_O_NO_EJECUTADA"
    jobs_obj = api.api("GET", f"/actions/runs/{run['id']}/jobs?per_page=100")
    if (route_name(run) in ("CP3.6 chain after Train merge or spent native failure",
                                "T9.2 trusted Train handoff dispatch")
            and run.get("conclusion") == "failure"
            and re.fullmatch(r"[0-9a-f]{40}", str(run.get("head_sha") or ""))):
        # Mirror t4_admission's exact-SHA requirement. Absence/failed CI
        # is a real BASE_NO_VERDE prerequisite; never invent green status.
        sha = run["head_sha"]
        base = api.api("GET", f"/actions/workflows/ci.yml/runs?head_sha={sha}&per_page=100")
        rows = base.get("workflow_runs", [])
        eligible = [row for row in rows if isinstance(row, dict)
                    and row.get("head_sha") == sha
                    and row.get("head_branch") == "main"
                    and row.get("event") in ("push", "workflow_dispatch")]
        if not eligible or max(eligible, key=lambda r: (r.get("created_at", ""), r.get("id", 0))).get("conclusion") != "success":
            latest = max(eligible, key=lambda r: (r.get("created_at", ""), r.get("id", 0)), default=None)
            run = dict(run, failure_code="BASE_NO_VERDE",
                       main_ci_url=(latest or {}).get("html_url"))
    deferred = infra_retry_deferral(api, run, jobs_obj.get("jobs", []))
    if deferred is None:
        deferred = integration_retry_deferral(api, run, jobs_obj.get("jobs", []))
    if deferred is not None:
        return deferred
    outcome = emit(api, bound_integration_relaunch(api, run), jobs_obj.get("jobs", []))
    if outcome == "RUTA_NO_ISSUE_ASSOCIATION":
        fallback = notify_global_cp36_sweep(api, run)
        if fallback != "RUTA_NOT_GLOBAL_CP36_SWEEP":
            return fallback
    if outcome in ("RUTA_NO_ISSUE_ASSOCIATION", "RUTA_ISSUE_NOT_OPEN"):
        registry = notify_registry_unattributed(api, run)
        if registry != "RUTA_NOT_REGISTRY_PR":
            return registry
    return outcome


def audit_undispatched_requests(api: Github, all_runs: list[dict], now: datetime) -> list[str]:
    """Identify issues with a bot PR but no CI after a bounded intake interval.

    No alerts on existing successful/pending CI or an issue still awaiting approval.
    """
    results = []
    issues = api.api("GET", "/issues?state=open&labels=lf-request&per_page=100")
    for issue in issues:
        if issue.get("pull_request") or issue.get("state") != "open":
            continue
        n = issue.get("number")
        if type(n) is not int or n < 1:
            continue
        try:
            age = now - datetime.fromisoformat(
                issue["created_at"].replace("Z", "+00:00"))
        except (KeyError, ValueError, TypeError):
            continue
        if age < timedelta(minutes=25) or age > timedelta(hours=24):
            continue
        slug = f"req-{n}"
        branch = f"lf/request/{slug}"
        prs = api.api("GET", f"/pulls?state=all&head={route_identity.head_filter(branch)}&per_page=100")
        if not isinstance(prs, list) or not any(
                isinstance(pr, dict) and isinstance(pr.get("user"), dict)
                and pr["user"].get("login") == route_identity.ACTIONS_BOT
                and isinstance(pr.get("head"), dict)
                and pr["head"].get("ref") == branch
                for pr in prs):
            continue  # never infer an admitted request from an arbitrary PR
        if any(r.get("name") == "ci" and r.get("head_branch") == branch
               for r in all_runs):
            continue
        # Do not infer absence from the globally truncated run list.
        branch_runs = api.api("GET", f"/actions/workflows/ci.yml/runs?branch={branch}&per_page=5")
        if branch_runs.get("workflow_runs"):
            continue
        intake = [r for r in all_runs if r.get("name") == "T9 issue request intake"
                  and resolve_issue(r) == n]
        if not intake:
            continue
        last = max(intake, key=lambda r: r.get("id", 0))
        # Failure messages use the exact preceding intake run URL.
        run = dict(last, conclusion="failure",
                   failure_code="PEDIDO_CI_NO_DISPARADO")
        results.append(f"{n}:{emit(api, run, [])}")
    return results


def stalled_run(run: dict, now: datetime) -> dict | None:
    name = route_name(run)
    if name not in TIMEOUT_MINUTES or run.get("status") not in (
            "queued", "in_progress", "waiting", "requested", "pending"):
        return None
    try:
        created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, ValueError, TypeError):
        return None
    if now - created < timedelta(minutes=TIMEOUT_MINUTES[name]):
        return None
    return dict(run, conclusion="failure",
                failure_code="PEDIDO_WORKFLOW_SIN_AVANCE")


def result_class(result: str) -> str:
    if result == "RUTA_SOURCE_NOT_FAILED":
        return "RUTA_SOURCE_NOT_FAILED"
    if "ALREADY" in result or "DEDUP" in result or "SUPERSEDED" in result:
        return "DEDUPED"
    return "PROCESSED"


def arrival_record(source_run_id: int | None, run: dict | None, result: str) -> dict:
    """T52: one line per activation, to learn which arrival path really fires."""
    watchdog = os.environ.get("GITHUB_RUN_ID", "")
    path = str((run or {}).get("path") or "").split("@")[0]
    record = {
        "schema": "LF_WATCHDOG_ARRIVAL_V1",
        "watchdog_run_id": int(watchdog) if watchdog.isdigit() else None,
        "source_run_id": source_run_id,
        "source_workflow": path or (run or {}).get("name"),
        "arrival": os.environ.get("GITHUB_EVENT_NAME") or "unknown",
        "result": result,
        "result_class": "SWEEP" if source_run_id is None else result_class(result),
    }
    print("LF_WATCHDOG_ARRIVAL " + json.dumps(record, sort_keys=True))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write("| watchdog | source | workflow | arrival | result |\n"
                             "|---|---|---|---|---|\n"
                             f"| {record['watchdog_run_id']} | {source_run_id} | "
                             f"{record['source_workflow']} | {record['arrival']} | "
                             f"{record['result_class']} ({result}) |\n")
        except OSError:
            pass  # Observability never blocks notification.
    return record


class ReadOnlyGithub(Github):
    """F4.3 simulation: GETs only; any write is refused before the network."""

    def api(self, method: str, path: str, body=None):
        if method != "GET":
            raise ValueError("RUTA_SIMULACION_SOLO_LECTURA")
        return super().api(method, path, body)


def simulate(api, run_id: int) -> dict:
    """Read-only: what the watchdog would post and record for one Worker run.

    No label, comment or EKB candidate is written; open/already-notified
    checks are reported, not enforced, so a past run can be replayed."""
    run = api.api("GET", f"/actions/runs/{run_id}")
    jobs = api.api("GET", f"/actions/runs/{run_id}/jobs?per_page=100").get("jobs", [])
    task = _worker_title_task(run)
    if task is None:
        # The split only concerns Worker/CP3.5 runs; other routes are unchanged.
        return {"mode": "SIMULACION", "run_id": run_id, "result": "SIMULACION_SOLO_WORKER"}
    number = task_stage_issue(run)
    if number is None:
        return {"mode": "SIMULACION", "run_id": run_id, "result": "RUTA_NO_ISSUE_ASSOCIATION"}
    # CHG-1040: whether the notice waits for (or was replaced by) T21's
    # relaunch; reported, the rest of the simulation is unchanged.
    deferral = infra_retry_deferral(api, run, jobs)
    run = dict(run, head_branch=f"lf/request/req-{number}")
    hit = notification(run, jobs)
    if hit is None:
        return {"mode": "SIMULACION", "run_id": run_id, "result": "RUTA_NO_ISSUE_ASSOCIATION"}
    _, code, url = hit
    comments = api.pages(f"/issues/{number}/comments")
    conclusion = run.get("conclusion")
    marker = f"<!-- LF_ROUTE_FAILURE_RUN:{run['id']}:{conclusion} -->"
    defect, why = (s1_defect_type(comments, task, run.get("id"))
                   if code == WORKER_CODE else (None, None))
    body, ekb_code, info = notice(code, defect, why, marker, url, "", run.get("id"))
    already = any(marker in str(c.get("body", "")) for c in comments
                  if (c.get("user") or {}).get("login") == route_identity.ACTIONS_BOT)
    return {"mode": "SIMULACION", "run_id": run_id, "issue": number, "task": task,
            "code": code, "s1_defect_type": defect, "s1_reason": why,
            "body": body, "ekb_candidate": ekb_code, "info": info,
            "already_notified_in_issue": already, "infra_retry_deferral": deferral, "writes": []}


SOURCE_WAIT_SECONDS = 240
RUNNING = ("queued", "in_progress", "waiting", "requested", "pending")


def await_source_completion(api, run_id: int, *, wait=SOURCE_WAIT_SECONDS,
                            sleep=None, clock=None) -> dict:
    """CHG-0810 (H2): a run that wakes the watchdog from its own last step or
    job is still in progress when the watchdog starts. Wait, bounded, for the
    source to complete instead of reading it as 'not failed'."""
    import time
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    deadline = clock() + wait
    run = api.api("GET", f"/actions/runs/{run_id}")
    while run.get("status") in RUNNING and clock() < deadline:
        sleep(10)
        run = api.api("GET", f"/actions/runs/{run_id}")
    return run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--sweep", action="store_true")
    parser.add_argument("--simulate", action="store_true",
                        help="F4.3: read-only decision for --run-id; writes nothing")
    args = parser.parse_args()
    if os.environ.get("GITHUB_REPOSITORY") != REPO:
        raise ValueError("RUTA_NOTIFIER_REPOSITORY_INVALID")
    if args.simulate:
        if not args.run_id:
            raise ValueError("RUTA_SIMULACION_RUN_ID_REQUIRED")
        print(json.dumps(simulate(ReadOnlyGithub(os.environ.get("GH_TOKEN", "")), args.run_id),
                         ensure_ascii=False, indent=2, sort_keys=True))
        return
    api = Github(os.environ.get("GH_TOKEN", ""))
    if args.run_id:
        run = await_source_completion(api, args.run_id)
        result = check_run(api, run)
        print(result)
        arrival_record(args.run_id, run, result)
        return
    if not args.sweep:
        raise ValueError("RUTA_NOTIFIER_MODE_REQUIRED")
    arrival_record(None, None, "SWEEP")
    # Bot-token initiated workflows may not fire workflow_run; poll as backup.
    limit = datetime.now(timezone.utc) - timedelta(hours=24)
    all_runs = []
    for page in range(1, 5):
        batch = api.api("GET", f"/actions/runs?per_page=100&page={page}")
        items = batch.get("workflow_runs", [])
        all_runs.extend(items)
        if len(items) < 100:
            break
    for state in audit_undispatched_requests(api, all_runs, datetime.now(timezone.utc)):
        print(state)
    now = datetime.now(timezone.utc)
    for run in all_runs:
        stalled = stalled_run(run, now)
        if stalled is not None:
            print(run["id"], check_run(api, stalled))
    for run in all_runs:
        if route_name(run) not in ROUTES or run.get("conclusion") not in ("failure", "timed_out"):
            continue
        stamp = run.get("created_at", "")
        try:
            if datetime.fromisoformat(stamp.replace("Z", "+00:00")) < limit:
                continue
        except ValueError:
            continue
        print(run["id"], check_run(api, run))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, urllib.error.HTTPError, urllib.error.URLError) as exc:
        print("RUTA_NOTIFICACION_FALLIDA:" + str(exc), file=sys.stderr)
        raise SystemExit(1)
