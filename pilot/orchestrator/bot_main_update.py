"""CHG-0809 (H1): governed update from main of a red bot PR.

A bot PR whose CI failed for a cause already fixed on main stays red: T20
retries the same HEAD once, and that HEAD never contains the fix. This
recovery runs in the CP3.6 sweep right after T20 and, only when T20 is spent
for that HEAD and main has moved, merges current main into the bot branch with
the Train's own updater (local merge, CAMBIOS render, C9 checks, non-forced
push), then dispatches CI (and the exam rehearsal when the PR needs it) for the
new HEAD. Policy C and the Train then judge the new HEAD as any other.

Trust rules (owner decision 04/12/2026, design B, answer 2):
- only the CP3.6 sweep calls it, with the workflow token;
- only open bot PRs on base main, in a family whose content does not depend on
  the base SHA; generated T7 branches are regenerated instead (existing path);
- only after T20's one retry of this exact HEAD failed, or (CHG-0838) when the
  HEAD's CI passed but its standards job never executed the C9 baseline step
  because the branch carries a ci.yml from before that gate: Policy C blocks
  it with C9_BASELINE_NOT_RUN and, its CI being green, nothing else would
  ever move it;
- only when main has commits the HEAD lacks;
- only when every commit the branch adds is a bot commit;
- once per (PR, main SHA) and at most MAX_UPDATES per PR (comment ledger,
  written before the push, so an uncertain push still counts).

The same sweep also re-dispatches the Train for a labeled bot PR of these
families whose latest Train run failed only because it could not observe a
consistent state (RETRYABLE_TRAIN_BLOCKS), never for a verdict on the PR:
once per failed Train run, at most TRAIN_RETRY_MAX per PR, and only while no
Train run is pending (a new dispatch would replace a pending one). The Train
re-checks everything and, when main moved, merges it with its own updater
(CAMBIOS render included), so a PR kept by CP3.6 with
CONFLICT_ONLY_GENERATED_CHANGES_INDEX is integrated by the Train itself.

CHG-1235: two more stops that were not a verdict on the PR, for any labeled
same-repository PR and with the same ledger and limit:
- a failed check (CHECK_FAILED) that ran again and passed on the same HEAD:
  the proof is a newer execution of that same check, never the log text, and
  no other check of that HEAD may be failing or missing;
- GitHub's request limit (API_RATE_LIMIT), once it is renewed and only while
  the PR keeps the HEAD the Train was reading.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import time

from pilot.auto_integrate import C9_BASELINE_STEP, STANDARDS_CHECK, accepted_branch_kind
from pilot.generated_ci_selection import last_executed_ci_run
from pilot.orchestrator.bot_ci_retry import SHA, MAX, _comment_rows, _listed, _marker, is_bot
from pathlib import Path

# CHG-1211 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

MAX_UPDATES = 3
BOT_EMAIL = f"41898282+{route_identity.ACTIONS_BOT}@users.noreply.github.com"
MARK = re.compile(r"<!-- LF_T20_MAIN_UPDATE:([1-9][0-9]*):([0-9a-f]{40}):([0-9a-f]{40}):([1-9][0-9]*) -->")
# Families updated from main. generated-t7 content is pinned to its base
# (auto_integrate.verify_generated_content) and is regenerated instead.
# exam: owner answer 3, enabled only after the rehearsal proves it.
UPDATABLE = frozenset({"request", "registration", "integration",
                       "implemented-registry", "exam-retire"})
EXAM_UPDATE_ENABLED = False
TRAIN_RETRY_MAX = 3
TRAIN_RETRY_MARK = re.compile(r"<!-- LF_TRAIN_RETRY:([1-9][0-9]*):([1-9][0-9]*) -->")
# Train blocks that say "could not observe a consistent state now" and never
# judge the PR. Any other block keeps Policy C's TRAIN_FAILED_REQUIRES_REVIEW.
RETRYABLE_TRAIN_BLOCKS = frozenset({"REQUEST_STATE_UNRESOLVED",
                                    "POST_PUSH_HEAD_VISIBILITY_TIMEOUT",
                                    "CHECK_WAIT_TIMEOUT"})
TRAIN_BLOCKED = re.compile(r"\bTRAIN_BLOCKED ([A-Z][A-Z0-9_]*)")
FAILED_CHECK_BLOCKS = frozenset({"CHECK_FAILED", "EXTRA_CHECK_FAILED"})
RATE_LIMIT_BLOCK = "API_RATE_LIMIT"
RATE_LIMIT_MARGIN_SECONDS = 60
TRAIN_DETAIL = re.compile(r"\bTRAIN_BLOCKED [A-Z][A-Z0-9_]* (\{[^\r\n]*\})")
TRAIN_OWN_CHECK = "merge"         # the Train's own job (sandbox_train.TRAIN_OWN_CHECKS)
CHECK_PAGES = 10
TRAIN_PENDING = ("queued", "in_progress", "waiting", "requested", "pending")
REHEARSAL_PATHS = re.compile(
    r"pilot/(?:worker_v08/native_tasks/[a-z][a-z0-9_-]{0,31}\.json"
    r"|holdouts/[a-z][a-z0-9_-]{0,31}\.(?:oracle|reference)\.json\.age)\Z")


def updatable(kind: str | None) -> bool:
    return kind in UPDATABLE or (kind == "exam" and EXAM_UPDATE_ENABLED)


def ledger(rows, number: int) -> list[tuple[str, str]]:
    """(old head, main SHA) of every update already recorded for this PR."""
    found = []
    for row in rows:
        if not isinstance(row, dict) or not is_bot((row.get("user") or {}).get("login")):
            continue
        for match in MARK.finditer(str(row.get("body") or "")):
            if int(match.group(1)) == number:
                found.append((match.group(2), match.group(3)))
    return found


def train_retries(rows, number: int) -> list[int]:
    """Failed Train run ids already re-dispatched for this PR."""
    found = []
    for row in rows:
        if not isinstance(row, dict) or not is_bot((row.get("user") or {}).get("login")):
            continue
        for match in TRAIN_RETRY_MARK.finditer(str(row.get("body") or "")):
            if int(match.group(1)) == number:
                found.append(int(match.group(2)))
    return found


def train_block(log) -> str | None:
    """The one TRAIN_BLOCKED code of a Train log; None when absent or ambiguous."""
    if not isinstance(log, str) or len(log) > 5_000_000:
        return None
    codes = set(TRAIN_BLOCKED.findall(log))
    return codes.pop() if len(codes) == 1 else None


def train_detail(log) -> dict | None:
    """The JSON object that follows the Train's TRAIN_BLOCKED code."""
    found = set(TRAIN_DETAIL.findall(log)) if isinstance(log, str) else set()
    if len(found) != 1:
        return None
    try:
        value = json.loads(found.pop())
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _checks(api, sha: str) -> list[dict] | None:
    """Every execution of every GitHub Actions check of this HEAD, or None."""
    rows = []
    for page in range(1, CHECK_PAGES + 1):
        answer = api(f"commits/{sha}/check-runs?filter=all&per_page=100&page={page}")
        batch = answer.get("check_runs") if isinstance(answer, dict) else None
        if not isinstance(batch, list) or type(answer.get("total_count")) is not int:
            return None
        rows += batch
        if len(batch) < 100:
            break
    if len(rows) != answer["total_count"]:
        return None
    rows = [r for r in rows if isinstance(r, dict) and r.get("head_sha") == sha
            and "app/" + str((r.get("app") or {}).get("slug")) in route_identity.ACTIONS_BOT_ALIASES
            and r.get("name") != TRAIN_OWN_CHECK]
    return rows if all(type(r.get("id")) is int for r in rows) else None


def failed_checks_passed_later(api, detail, sha: str) -> bool:
    """CHG-1235: True only when every check the Train saw failing on this
    exact HEAD ran again afterwards and passed, and nothing else is failing or
    missing. A check that never passed again is a real failure: False."""
    if not isinstance(detail, dict) or not detail:
        return False
    rows = _checks(api, sha)
    if rows is None:
        return False
    latest = {}
    for row in rows:
        if row["id"] > latest.get(row["name"], {"id": 0})["id"]:
            latest[row["name"]] = row
    for name, seen in detail.items():
        old = seen.get("id") if isinstance(seen, dict) else None
        if (not any(r["id"] == old and r["name"] == name for r in rows)
                or latest[name]["id"] <= old or latest[name].get("conclusion") != "success"):
            return False
    if any(r.get("status") != "completed" or r.get("conclusion") not in ("success", "skipped", "neutral")
           for r in latest.values()):
        return False
    return all(latest.get(name, {}).get("conclusion") == "success"
               for name in route_identity.REQUIRED_PR_CHECKS)


def recovered(api, code, detail, sha: str, now: float) -> str | None:
    """CHG-1235: "RETRY", "WAIT" or None (a verdict, or no proof)."""
    if code in FAILED_CHECK_BLOCKS:
        return "RETRY" if failed_checks_passed_later(api, detail, sha) else None
    if code == RATE_LIMIT_BLOCK and isinstance(detail, dict):
        reset = detail.get("reset")
        if detail.get("head") != sha or type(reset) is not int:
            return None
        return "RETRY" if now >= reset + RATE_LIMIT_MARGIN_SECONDS else "WAIT"
    return None


WHY = {
    "CHECK_FAILED": "un control falló y después pasó en el mismo HEAD: era inestable",
    "EXTRA_CHECK_FAILED": "un control falló y después pasó en el mismo HEAD: era inestable",
    RATE_LIMIT_BLOCK: "se agotó el límite de llamadas a GitHub, que ya se renovó",
}


def _train_runs(api):
    response = api("actions/workflows/sandbox-train.yml/runs?per_page=100")
    runs = response.get("workflow_runs") if isinstance(response, dict) else None
    if not isinstance(runs, list):
        raise ValueError("TRAIN_RETRY_RUNS_UNAVAILABLE")
    return [r for r in runs if isinstance(r, dict) and type(r.get("id")) is int
            and (r.get("path") or "").split("@")[0] == ".github/workflows/sandbox-train.yml"]


def _latest_train(runs, number, branch, repo):
    """The PR's latest Train: dispatched (named by number) or started by its
    label (GitHub names only the branch). Skipped runs are other labels."""
    mine = [r for r in runs if (
        r.get("event") == "workflow_dispatch" and r.get("head_branch") == "main"
        and r.get("display_title") == f"sandbox-train PR #{number}") or (
        r.get("event") == "pull_request" and r.get("head_branch") == branch
        and (r.get("head_repository") or {}).get("full_name") == repo
        and r.get("conclusion") != "skipped")]
    return max(mine, key=lambda r: r["id"], default=None)


def retry_transient_trains(listed, run, api, repo, api_list, *, allow_pr=None, now=None):
    """Re-dispatch the Train for labeled PRs whose latest Train failed only on
    a RETRYABLE_TRAIN_BLOCKS code (bot PRs) or on a stop recovered() proves
    over (any PR, CHG-1235). See the module docstring."""
    outcomes = []
    candidates = []
    for row in listed:
        if not isinstance(row, dict):
            continue
        number, branch, sha = row.get("number"), row.get("headRefName"), row.get("headRefOid")
        kind = accepted_branch_kind(branch) if isinstance(branch, str) else None
        if (type(number) is int and number >= 1 and isinstance(branch, str) and branch
                and SHA.fullmatch(str(sha))):
            candidates.append((number, branch, sha, kind, updatable(kind)
                               and is_bot((row.get("author") or {}).get("login"))))
    if not candidates:
        return outcomes
    runs = _train_runs(api)
    if any(r.get("status") in TRAIN_PENDING for r in runs):
        return outcomes           # a dispatch now would replace the pending run
    for number, branch, sha, kind, bot in candidates:
        try:
            latest = _latest_train(runs, number, branch, repo)
            if latest is None:
                continue
            if kind == "integration" and latest["event"] == "pull_request":
                continue          # T42 (auto_integrate) starts this Train again
            if latest.get("status") != "completed" or latest.get("conclusion") != "failure":
                continue
            detail = api(f"pulls/{number}")
            labels = {(x or {}).get("name") for x in detail.get("labels") or []
                      if isinstance(x, dict)}
            if (detail.get("number") != number or detail.get("state") != "open"
                    or detail.get("merged") is True or detail.get("draft") is True
                    or "ready-to-merge" not in labels
                    or (detail.get("head") or {}).get("sha") != sha
                    or (detail.get("head") or {}).get("ref") != branch
                    or ((detail.get("head") or {}).get("repo") or {}).get("full_name") != repo
                    or (detail.get("base") or {}).get("ref") != "main"
                    or (detail.get("base") or {}).get("repo", {}).get("full_name") != repo):
                continue
            bot = bot and is_bot((detail.get("user") or {}).get("login"))
            if allow_pr is not None and not allow_pr(number, branch):
                continue
            rows = _comment_rows(run, repo, number, api_list)
            done = train_retries(rows, number)
            if latest["id"] in done:
                continue
            log = run("gh", "run", "view", str(latest["id"]), "--repo", repo, "--log")
            code = train_block(log)
            why = "no pudo observar un estado consistente"
            if not (bot and code in RETRYABLE_TRAIN_BLOCKS
                    and latest["event"] == "workflow_dispatch"):
                state = recovered(api, code, train_detail(log), sha,
                                  time.time() if now is None else now)
                if state is None:
                    continue      # a verdict on the PR: Policy C's human review stays
                if state == "WAIT":
                    outcomes.append({"pr": number, "head_sha": sha,
                                     "status": "TRAIN_RETRY_WAITING", "reason": code})
                    continue
                why = WHY[code]
            if len(done) >= TRAIN_RETRY_MAX:
                outcomes.append({"pr": number, "head_sha": sha,
                                 "status": "TRAIN_RETRY_EXHAUSTED", "reason": code})
                continue
            if allow_pr is not None and not allow_pr(number, branch):
                continue
            marker = f"<!-- LF_TRAIN_RETRY:{number}:{latest['id']} -->"
            run("gh", "pr", "comment", str(number), "--repo", repo, "--body",
                marker + "\nT20_TRAIN_RETRY: el Train #" + str(latest["id"]) +
                " se detuvo con " + code + " (" + why + "; "
                "no es un veredicto sobre el PR). Se vuelve a despachar el Train, que "
                "revisa todo de nuevo y actualiza la rama desde main si hace falta. "
                "Reintento " + str(len(done) + 1) + " de " + str(TRAIN_RETRY_MAX) + ".")
            run("gh", "workflow", "run", "sandbox-train.yml", "--repo", repo,
                "--ref", "main", "-f", f"pr_number={number}")
            outcomes.append({"pr": number, "head_sha": sha, "status": "TRAIN_REDISPATCHED",
                             "failed_train": latest["id"], "reason": code})
            return outcomes       # one dispatch per sweep: the Train queue holds one
        except (ValueError, KeyError, TypeError):
            outcomes.append({"pr": number, "status": "BLOCKED",
                             "reason": "TRAIN_RETRY_LOCAL_ERROR"})
    return outcomes


def c9_baseline_not_run(api, run_id: int, sha: str) -> bool:
    """CHG-0838: True only when this CI run's standards job passed on this HEAD
    without executing the C9 baseline step (skipped or absent: a branch whose
    ci.yml predates the gate). Any doubt returns False and nothing happens."""
    response = api(f"actions/runs/{run_id}/jobs?per_page=100")
    jobs = response.get("jobs") if isinstance(response, dict) else None
    if (not isinstance(jobs, list) or type(response.get("total_count")) is not int
            or response["total_count"] != len(jobs)):
        return False
    found = [job for job in jobs if isinstance(job, dict) and job.get("name") == STANDARDS_CHECK]
    if len(found) != 1:
        return False
    job = found[0]
    if (job.get("head_sha") != sha or job.get("status") != "completed"
            or job.get("conclusion") != "success"):
        return False
    steps = [step for step in job.get("steps") or [] if isinstance(step, dict)
             and str(step.get("name", "")).startswith(C9_BASELINE_STEP)]
    return not steps or (len(steps) == 1 and steps[0].get("conclusion") == "skipped")


def _bot_commits_only(compare: dict) -> bool:
    commits = compare.get("commits")
    if not isinstance(commits, list) or not commits or len(commits) >= 250:
        return False
    for item in commits:
        commit = (item or {}).get("commit") or {}
        for who in ("author", "committer"):
            if ((commit.get(who) or {}).get("email") or "") != BOT_EMAIL:
                return False
    return True


def _needs_rehearsal(api_list, number: int) -> bool:
    files = api_list(f"pulls/{number}/files")
    if not isinstance(files, list):
        raise ValueError("MAIN_UPDATE_FILES_UNAVAILABLE")
    return any(isinstance(f, dict) and REHEARSAL_PATHS.fullmatch(str(f.get("filename") or ""))
               for f in files)


def default_updater(branch: str, head: str, main: str, repo: str) -> str:
    from pilot.sandbox_train_merge import update_branch_locally
    return update_branch_locally(branch, head, main, os.environ["GH_TOKEN"], repo)


def update_red_bot_prs(head_main, run, api, repo, api_list, *, allow_pr=None,
                       updater=default_updater):
    """Call once per CP3.6 sweep, after T20. Returns one outcome per acted PR."""
    from pilot.sandbox_train_merge import BranchConflict
    outcomes = []
    if not SHA.fullmatch(str(head_main)):
        return [{"status": "BLOCKED", "reason": "MAIN_UPDATE_MAIN_INVALID"}]
    listed = _listed(run, repo)
    for row in listed:
        if not isinstance(row, dict):
            continue
        number, branch, sha = row.get("number"), row.get("headRefName"), row.get("headRefOid")
        kind = accepted_branch_kind(branch) if isinstance(branch, str) else None
        if (type(number) is not int or number < 1 or kind is None
                or not SHA.fullmatch(str(sha))
                or not is_bot((row.get("author") or {}).get("login"))):
            continue
        if not updatable(kind):
            continue
        try:
            if allow_pr is not None and not allow_pr(number, branch):
                continue
            detail = api(f"pulls/{number}")
            if (detail.get("number") != number or detail.get("state") != "open"
                    or detail.get("merged") is True
                    or not is_bot((detail.get("user") or {}).get("login"))
                    or (detail.get("head") or {}).get("sha") != sha
                    or (detail.get("head") or {}).get("ref") != branch
                    or (detail.get("head") or {}).get("repo", {}).get("full_name") != repo
                    or (detail.get("base") or {}).get("ref") != "main"
                    or (detail.get("base") or {}).get("repo", {}).get("full_name") != repo):
                continue
            response = api(f"actions/workflows/ci.yml/runs?head_sha={sha}&per_page=100")
            records = response.get("workflow_runs")
            if not isinstance(records, list) or type(response.get("total_count")) is not int \
                    or response["total_count"] >= MAX:
                outcomes.append({"pr": number, "status": "BLOCKED",
                                 "reason": "MAIN_UPDATE_RUNS_INCOMPLETE"})
                continue
            eligible = [r for r in records if isinstance(r, dict)
                        and r.get("head_sha") == sha and r.get("head_branch") == branch
                        and r.get("event") in ("pull_request", "workflow_dispatch", "push")
                        and (r.get("path") or "").split("@")[0] == ".github/workflows/ci.yml"]
            latest = last_executed_ci_run(eligible)
            if (latest is None or latest.get("status") != "completed"
                    or type(latest.get("id")) is not int):
                continue
            red = latest.get("conclusion") in ("failure", "timed_out")
            gate = (not red and latest.get("conclusion") == "success"
                    and c9_baseline_not_run(api, latest["id"], sha))
            if not red and not gate:
                continue
            rows = _comment_rows(run, repo, number, api_list)
            # Red: T20 must be spent (its retry of this exact HEAD ran and failed).
            # Green without the C9 baseline step: T20 never acts on green CI.
            original = _marker(rows, number, sha)
            if red and (original is None or latest["id"] <= original):
                continue
            done = ledger(rows, number)
            if len(done) >= MAX_UPDATES:
                outcomes.append({"pr": number, "head_sha": sha,
                                 "status": "MAIN_UPDATE_EXHAUSTED"})
                continue
            if any(main == head_main for _, main in done):
                continue          # this main was already tried for this PR
            compare = api(f"compare/{head_main}...{sha}")
            if type(compare.get("behind_by")) is not int or compare["behind_by"] < 1:
                continue          # main brings nothing new: updating cannot help
            if not _bot_commits_only(compare):
                outcomes.append({"pr": number, "head_sha": sha,
                                 "status": "MAIN_UPDATE_SKIPPED_NON_BOT_COMMITS"})
                continue
            current = api(f"pulls/{number}")
            if ((current.get("head") or {}).get("sha") != sha
                    or current.get("state") != "open"):
                outcomes.append({"pr": number, "status": "MAIN_UPDATE_HEAD_MOVED"})
                continue
            if allow_pr is not None and not allow_pr(number, branch):
                continue
            marker = f"<!-- LF_T20_MAIN_UPDATE:{number}:{sha}:{head_main}:{latest['id']} -->"
            cause = (" falló (corrida #" + str(latest["id"]) + ") y main avanzó." if red else
                     " pasó el CI (corrida #" + str(latest["id"]) + ") sin ejecutar el paso "
                     "C9 baseline (C9_BASELINE_NOT_RUN: la rama trae un ci.yml anterior a "
                     "esa compuerta).")
            run("gh", "pr", "comment", str(number), "--repo", repo, "--body",
                marker + "\nT20_MAIN_UPDATE: " + ("el reintento T20 del HEAD " if red
                                                  else "el HEAD ") + sha + cause +
                " Se integra main " + head_main + " en la rama con el actualizador del "
                "Train y se vuelve a verificar el HEAD nuevo. Actualización " +
                str(len(done) + 1) + " de " + str(MAX_UPDATES) + ". Sin etiquetas.")
            try:
                new_head = updater(branch, sha, head_main, repo)
            except BranchConflict as exc:
                reason = str(exc)
                outcomes.append({"pr": number, "head_sha": sha,
                                 "status": ("MAIN_UPDATE_REF_MOVED" if reason in (
                                     "MAIN_MOVED_RETRY", "HEAD_MOVED_RETRY")
                                     else "MAIN_UPDATE_CONFLICT"),
                                 "reason": reason[:200]})
                continue
            if not SHA.fullmatch(str(new_head)) or new_head == sha:
                outcomes.append({"pr": number, "head_sha": sha,
                                 "status": "MAIN_UPDATE_NOTHING_MERGED"})
                continue
            if allow_pr is not None and not allow_pr(number, branch):
                continue
            # A workflow-token push starts no pull_request run: dispatch checks
            # for the new HEAD, as the Train does.
            run("gh", "workflow", "run", "ci.yml", "--repo", repo, "--ref", branch,
                "-f", f"pr_number={number}", "-f", f"pr_sha={new_head}")
            rehearsal = _needs_rehearsal(api_list, number)
            if rehearsal:
                run("gh", "workflow", "run", "exam-rehearsal.yml", "--repo", repo,
                    "--ref", branch, "-f", "task=")
            outcome = {"pr": number, "head_sha": sha, "new_head": new_head,
                       "main": head_main, "status": "MAIN_UPDATE_DISPATCHED",
                       "rehearsal": rehearsal}
            if gate:
                outcome["reason"] = "C9_BASELINE_NOT_RUN"
            outcomes.append(outcome)
        except (ValueError, KeyError, TypeError):
            outcomes.append({"pr": number, "status": "BLOCKED",
                             "reason": "MAIN_UPDATE_LOCAL_ERROR"})
    try:
        outcomes.extend(retry_transient_trains(listed, run, api, repo, api_list,
                                               allow_pr=allow_pr))
    except (ValueError, KeyError, TypeError):
        outcomes.append({"status": "BLOCKED", "reason": "TRAIN_RETRY_LOCAL_ERROR"})
    return outcomes
