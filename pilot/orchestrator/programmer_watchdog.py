#!/usr/bin/env python3
"""CHG-1030: the programmer watchdog, notices only (continuity design CHG-1025, PR 3).

Owner decision P2 (17/12/2026): only the owner changes a lot's programmer,
with the label ``lf-programmer-claude``; the route only says when a lot waits.
Run by the scheduled route watchdog (``request-failure-watchdog.yml``, every
10 minutes), like the UX routine's ``UX_RUTINA_SIN_RESPUESTA``:

* ``LOTE_SIN_PROPUESTA``: a registered lot of an open request has been ready
  for 1 hour with no push to ``lf/native-proposal/<task>`` or
  ``lf/native-precheck/<task>``. "Ready" is the later of its registration on
  main and the end of its last failed Worker attempt (a lot with attempts
  left is ready again). GPT, when it works, pushes within minutes.
* ``PROGRAMADOR_SIN_RESPUESTA``: a lot the owner assigned to Claude has been
  ready for 2 hours and the programmer routine has not claimed it
  (``LF_PROGRAMMER_CLAIM:<task>:`` on the request issue, CHG-1031).

It never changes the programmer, never labels, never stops anything: one
comment on the request issue, once per lot and readiness.

CHG-1039: while T21 can still relaunch a Worker run that failed before the
admission (native_infra_retry.retry_pending, at most RETRY_GRACE_SECONDS
after it ended), the lot is not waiting. The grace is not longer than
``LOT_HOURS``, so no notice of this watchdog can fall inside it: the sweep
needs no jobs read for it (asserted by test_chg1039_infra_retry_wait).

API budget (LF-ROUTE-GITHUB-ACTIONS-API-QUOTA). Candidates come from the
trusted main checkout and ``git`` (registration, plan state, implemented
registry, remote branch heads): 0 REST calls. Only with a candidate past its
threshold: 1 listing of open issues; only with such a candidate on an open
request and a push after it became ready: 1 Worker run listing; only inside
the alert window (one hour after the threshold, so a stale lot is not read
every 10 minutes forever): 1 page of the issue's comments since it became
ready and, when the notice is missing, 1 comment.

CHG-1150: a lot whose last attempt passed is no longer the programmer's work
(``passed``, the one rule shared by this watchdog, the wake step, the
programmer queue and the claim check): its native integration branch
``lf/native-integration/<task>-run-<id>`` exists (read with the same
``git ls-remote`` as the proposal heads) or the bot's canonical S2 verdict of
its last attempt says ``NINGUNO`` (read from comments a caller already has).
Until the implemented registry takes the lot out of ``candidates`` (that can
take more than an hour), it is neither waiting nor claimable. No new call. Reads use the route's
read-only App token when the workflow exposes it (CHG-1015). Prints
``API_CALLS:WATCHDOG_PROGRAMMER:<n>``.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from pilot.config.project_config import storage_path
from pilot.orchestrator import programmer_assignment as pa

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
LOT_CODE = "LOTE_SIN_PROPUESTA"
ROUTINE_CODE = "PROGRAMADOR_SIN_RESPUESTA"
CLAIM = "LF_PROGRAMMER_CLAIM"
LOT_HOURS = 1
ROUTINE_HOURS = 2
WINDOW_HOURS = 1
BOT = route_identity.ACTIONS_BOT
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
REQUEST = re.compile(r"req-([1-9][0-9]*)\Z")
RUNNING = ("queued", "in_progress", "waiting", "requested", "pending")
REGISTRY = "pilot/registry/implemented.json"
INTEGRATION = "lf/native-integration/"
PASSED_INTEGRATION = "NATIVE_INTEGRATION"
PASSED_S2 = "S2_NINGUNO"
S2_MARKER = "LF_S2_VERDICT"
RUNS = "actions/workflows/worker-native.yml/runs?per_page=100"


def marker(code: str, task: str, ready: int) -> str:
    return f"<!-- {code}:{task}:{ready} -->"


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True, timeout=120).stdout


def candidates(root: Path, git, *, request: str | None = None,
               programmer: str | None = None) -> list[dict]:
    """Registered lots of planned requests, not in the implemented registry.

    Local files only: ``state.json`` stage ``LOTS_PLANNED``, the request's
    issue in ``request_meta.json``, its proposal requests and their
    registration on main."""
    registry = _json(root / REGISTRY) or {}
    implemented = {(row.get("request"), row.get("lot")) for row in registry.get("entries", [])
                   if isinstance(row, dict)}
    runs = storage_path("requests_root", root=root)
    found = []
    for folder in sorted(runs.glob("req-*") if request is None else [runs / request]):
        match = REQUEST.fullmatch(folder.name)
        state = _json(folder / "state.json") or {}
        meta = _json(folder / "request_meta.json") or {}
        if (match is None or state.get("stage") != "LOTS_PLANNED"
                or meta.get("issue") != int(match.group(1))):
            continue
        for path in sorted((folder / "proposal_requests").glob("*.proposal-request.json")):
            row = _json(path) or {}
            task, lot = row.get("task_name"), row.get("lot_id")
            if not isinstance(task, str) or not TASK.fullmatch(task) or (folder.name, lot) in implemented:
                continue
            registration = storage_path("registrations_root", task + ".json", root=root)
            if registration.is_symlink() or not registration.is_file():
                continue
            who = pa.programmer(folder.name, task, root=root)
            if programmer is not None and who != programmer:
                continue  # no git read for a lot of the other programmer
            stamp = git("log", "-1", "--format=%ct", "--", registration.relative_to(root).as_posix()).strip()
            if not stamp.isdigit():
                continue
            found.append({"request": folder.name, "issue": meta["issue"], "task": task, "lot": lot,
                          "registered": int(stamp),
                          "programmer": who})
    return found


def _s2_verdict(comment, task: str) -> dict | None:
    """The canonical S2 verdict of ``task`` in ``comment`` (bot only), or None."""
    if not isinstance(comment, dict) or not str(comment.get("body") or "").startswith(
            f"<!-- {S2_MARKER}:{task}:"):
        return None
    worker = str(ROOT / "pilot/worker_v08")
    if worker not in sys.path:
        sys.path.insert(0, worker)
    import native_s2_signal
    value = native_s2_signal.parse_verdict(comment)
    return value if value is not None and value.get("task") == task else None


def passed(task: str, refs, comments=None) -> str | None:
    """CHG-1150: why the lot's last attempt passed, or None.

    The one rule for "this lot is no longer the programmer's work", shared by
    the programmer queue (``passed``), the claim check (``CLAIM_PASSED``), this
    watchdog and the wake step (``readiness``). Either signal is enough:

    * ``NATIVE_INTEGRATION``: a ``lf/native-integration/<task>-run-<id>``
      branch exists. CP3.5 opens it only from a verified native PASS, it stays
      after the Train merge, and while it is open (CI, Train, or attempt 3
      waiting for human review) no new attempt is asked (CP3.6,
      ``pending_lot_integrations``). ``refs`` are the branch names of
      ``head_commits`` (same ``git ls-remote``).
    * ``S2_NINGUNO``: the bot's canonical S2 verdict
      (``native_s2_signal.parse_verdict``) of the task's last attempt (highest
      attempt, then run) says ``NINGUNO``: the attempt passed visible and
      hidden evaluation. ``comments`` are the request issue's comments the
      caller already read; None when it has none.

    A failed attempt, a block or an attempt still waiting for its verdict
    give None: they keep their state."""
    pattern = re.compile(re.escape(INTEGRATION + task) + r"-run-[1-9][0-9]*\Z")
    if any(pattern.fullmatch(str(ref)) for ref in refs or ()):
        return PASSED_INTEGRATION
    verdicts = [v for v in (_s2_verdict(c, task) for c in comments or ()) if v is not None]
    if verdicts and max(verdicts, key=lambda v: (v["attempt"], v["run_id"]))["defect_type"] == "NINGUNO":
        return PASSED_S2
    return None


def integration_refs(git, task: str) -> set[str]:
    """The task's native integration branches (``git ls-remote``, no REST)."""
    return {line.split("\t")[1].removeprefix("refs/heads/")
            for line in git("ls-remote", "--heads", "origin", f"{INTEGRATION}{task}-run-*").splitlines()
            if "\t" in line}


def heads(git, tasks: list[str], requests: list[str]) -> dict[str, int]:
    """Commit time of the remote proposal/precheck heads of ``tasks`` and of
    the block drafts of ``requests`` (``git ls-remote`` + a shallow fetch of
    those commits: git protocol, no REST call)."""
    return {ref: when for ref, (_, when) in head_commits(git, tasks, requests).items()}


def head_commits(git, tasks: list[str], requests: list[str]) -> dict[str, tuple[str, int]]:
    """{branch: (sha, commit time)} for the heads ``heads`` reads."""
    if not tasks:
        return {}
    # CHG-1150: the integration branches ride on the same ls-remote (``passed``).
    patterns = ([f"lf/native-proposal/{t}" for t in tasks] + [f"lf/native-precheck/{t}" for t in tasks]
                + [f"{INTEGRATION}{t}-run-*" for t in tasks]
                + [f"lf/chain-blocked/{r}-*" for r in requests])
    rows = [line.split("\t") for line in git("ls-remote", "--heads", "origin", *patterns).splitlines()
            if "\t" in line]
    refs = {ref.removeprefix("refs/heads/"): sha for sha, ref in rows
            if re.fullmatch(r"[0-9a-f]{40}", sha)}
    if not refs:
        return {}
    shas = sorted(set(refs.values()))
    git("fetch", "--quiet", "--no-tags", "--depth=1", "origin", *shas)
    times = {}
    for line in git("show", "-s", "--format=%H %ct", *shas).splitlines():
        sha, _, stamp = line.partition(" ")
        if stamp.isdigit():
            times[sha] = int(stamp)
    return {ref: (sha, times[sha]) for ref, sha in refs.items() if sha in times}


def _stamp(text) -> int | None:
    try:
        return int(dt.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def runs_by_task(listing) -> dict[str, list[dict]]:
    from pilot.orchestrator.programmer_label import RUN_TASK, AUTO_TASK
    found: dict[str, list[dict]] = {}
    rows = listing.get("workflow_runs") if isinstance(listing, dict) else None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        title = str(row.get("display_title") or row.get("name") or "")
        match = RUN_TASK.fullmatch(title) or AUTO_TASK.fullmatch(title)
        if match:
            found.setdefault(match.group(1), []).append(row)
    return found


def readiness(lot: dict, refs: dict[str, int], runs: dict[str, list[dict]] | None, *,
              now: int | None = None, read_jobs=None) -> int | None:
    """When the lot last became ready for a proposal, or None when it is not
    waiting (a run in progress, a passed attempt, a newer push or block).

    CHG-1039: with ``read_jobs`` (and ``now``), a last result that failed
    before the Worker's admission while T21's single relaunch is still
    possible is not "ready" either (native_infra_retry.retry_pending): same
    attempt, same claim, no new proposal asked."""
    task, ready = lot["task"], lot["registered"]
    if passed(task, refs):
        return None  # CHG-1150: its last attempt passed; the registry has not caught up yet
    pushed = max([refs.get("lf/native-proposal/" + task, 0), refs.get("lf/native-precheck/" + task, 0)])
    blocked = max([t for ref, t in refs.items()
                   if ref.startswith("lf/chain-blocked/" + lot["request"] + "-")] or [0])
    if blocked >= ready:
        return None  # an exhaustion draft newer than the lot waits for the owner
    if pushed < ready:
        return ready
    if runs is None:
        return None
    rows = runs.get(task, [])
    if any(row.get("status") in RUNNING for row in rows):
        return None
    done = [row for row in rows if row.get("status") == "completed"]
    if not done:
        return None  # pushed, and no Worker run to judge (precheck, or older runs)
    last = max(done, key=lambda row: _stamp(row.get("updated_at")) or 0)
    if last.get("conclusion") == "success":
        return None  # verified: the lot goes to integration
    ended = _stamp(last.get("updated_at"))
    if ended is None or pushed >= ended:
        return None
    if read_jobs is not None and now is not None:
        from pilot.orchestrator.native_infra_retry import retry_pending
        if retry_pending(task, last, rows, now=now, ended=ended, read_jobs=read_jobs):
            return None
    return max(ready, ended)


def due(lot: dict, ready: int, now: int) -> list[str]:
    codes = []
    age = now - ready
    if LOT_HOURS * 3600 <= age < (LOT_HOURS + WINDOW_HOURS) * 3600:
        codes.append(LOT_CODE)
    if lot["programmer"] == "claude" and ROUTINE_HOURS * 3600 <= age < (ROUTINE_HOURS + WINDOW_HOURS) * 3600:
        codes.append(ROUTINE_CODE)
    return codes


def body(code: str, lot: dict, ready: int) -> str:
    when = dt.datetime.fromtimestamp(ready, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    who = pa.DISPLAY[pa.AUTHORS[lot["programmer"]]]
    task = lot["task"]
    if code == LOT_CODE:
        text = [f"**`{LOT_CODE}`**: el lote `{lot['lot']}` (`{task}`, programador: {who}) está listo desde "
                f"{when} y lleva más de {LOT_HOURS} h sin push en `lf/native-proposal/{task}` ni en "
                f"`lf/native-precheck/{task}`.",
                "",
                "Solo es un aviso: la ruta no cambia de programador. Si el programador no tiene uso, el owner "
                f"puede asignar los lotes del pedido a Claude con la etiqueta `{pa.OWNER_LABEL}` "
                "(o quitarla para volver a GPT). Los intentos gastados del lote se conservan."]
    else:
        text = [f"**`{ROUTINE_CODE}`**: el lote `{lot['lot']}` (`{task}`) está asignado a Claude y listo desde "
                f"{when}, y la rutina del programador no lo reclamó en {ROUTINE_HOURS} h "
                f"(sin comentario `{CLAIM}:{task}:`).",
                "",
                "Revisa que la rutina «Programador LF» esté creada y activa con su entorno sin claves "
                "(`pilot/orchestrator/PROGRAMADOR_AUTOMATICO.md`) y que no esté sin cuota. "
                "Este aviso no cambia el lote ni su programador."]
    return "\n".join([marker(code, task, ready), *text])


def sweep(root: Path, *, now: int, git, gh_read, gh_post, repo: str) -> list[str]:
    lots = candidates(root, git)
    waiting = [lot for lot in lots if now - lot["registered"] >= LOT_HOURS * 3600]
    if not waiting:
        return ["WATCHDOG_PROGRAMMER_NONE"]
    issues = gh_read(f"repos/{repo}/issues?state=open&per_page=100")
    open_numbers = {row.get("number") for row in issues or []
                    if isinstance(row, dict) and not row.get("pull_request")}
    waiting = [lot for lot in waiting if lot["issue"] in open_numbers]
    if not waiting:
        return ["WATCHDOG_PROGRAMMER_NONE"]
    refs = heads(git, sorted({lot["task"] for lot in waiting}), sorted({lot["request"] for lot in waiting}))
    runs = None
    if any(max(refs.get("lf/native-proposal/" + lot["task"], 0),
               refs.get("lf/native-precheck/" + lot["task"], 0)) >= lot["registered"]
           and not passed(lot["task"], refs) for lot in waiting):  # CHG-1150: a passed lot needs no runs
        runs = runs_by_task(gh_read(f"repos/{repo}/{RUNS}"))
    out = []
    for lot in waiting:
        ready = readiness(lot, refs, runs)
        codes = due(lot, ready, now) if ready is not None else []
        if not codes:
            out.append(f"{lot['task']}:WATCHDOG_PROGRAMMER_OK")
            continue
        since = dt.datetime.fromtimestamp(ready, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        comments = gh_read(f"repos/{repo}/issues/{lot['issue']}/comments?since={since}&per_page=100") or []
        mine = [str(c.get("body", "")) for c in comments
                if isinstance(c, dict) and (c.get("user") or {}).get("login") == BOT]
        texts = [str(c.get("body", "")) for c in comments if isinstance(c, dict)]
        if passed(lot["task"], refs, comments):
            out.append(f"{lot['task']}:WATCHDOG_PROGRAMMER_PASSED")
            continue
        for code in codes:
            if code == ROUTINE_CODE and any(f"{CLAIM}:{lot['task']}:" in t for t in texts):
                out.append(f"{lot['task']}:{code}_CLAIMED")
                continue
            if any(marker(code, lot["task"], ready) in t for t in mine):
                out.append(f"{lot['task']}:{code}_ALREADY_SENT")
                continue
            gh_post(f"repos/{repo}/issues/{lot['issue']}/comments", {"body": body(code, lot, ready)})
            out.append(f"{lot['task']}:{code}")
    return out


def _gh(args: list[str], payload: dict | None = None):
    from pilot.github_tokens import gh_read_env
    argv = ["gh", "api", *args] + (["--input", "-"] if payload is not None else [])
    done = subprocess.run(argv, input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60, env=gh_read_env(argv))
    if done.returncode != 0:
        raise RuntimeError("WATCHDOG_PROGRAMMER_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", action="store_true", required=True)
    parser.add_argument("--dry-run", action="store_true",
                        help="read and decide, never comment (rehearsal)")
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("WATCHDOG_PROGRAMMER_REPO_INVALID", file=sys.stderr)
        return 1
    calls = [0]

    def read(path):
        calls[0] += 1
        return _gh([path])

    def post(path, payload):
        if args.dry_run:
            print("DRY_RUN_WOULD_COMMENT:" + path + ":" + payload["body"].splitlines()[0])
            return None
        calls[0] += 1
        return _gh(["-X", "POST", path], payload)

    def git(*a):
        return _git(ROOT, *a)

    try:
        try:
            # History for the registration times (the Actions checkout is
            # shallow); git protocol, best effort, never on a full clone.
            if _git(ROOT, "rev-parse", "--is-shallow-repository").strip() == "true":
                since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)).strftime("%Y-%m-%d")
                _git(ROOT, "fetch", "--quiet", "--no-tags", f"--shallow-since={since}", "origin", "main")
        except subprocess.SubprocessError:
            pass
        for line in sweep(ROOT, now=int(dt.datetime.now(dt.timezone.utc).timestamp()),
                          git=git, gh_read=read, gh_post=post, repo=repo):
            print(line)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError,
            pa.AssignmentError) as exc:
        print("WATCHDOG_PROGRAMMER_FAILED:" + type(exc).__name__)
        print(f"API_CALLS:WATCHDOG_PROGRAMMER:{calls[0]}")
        return 1
    print(f"API_CALLS:WATCHDOG_PROGRAMMER:{calls[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
