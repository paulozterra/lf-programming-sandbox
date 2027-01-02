"""CHG-1042: one relaunch of a T40 rehearsal that failed on infrastructure.

Owner decision, 18/12/2026 (pending P1 and P2 of REINTENTO_INFRA.md): if the
T40 rehearsal (``exam-rehearsal.yml``) of a registration draft
(``lf/native-registration/*``) or of an exam PR (``exam/*``) fails in a step
before «Rehearse this authorized task with the original Worker», it gets one
relaunch (``rerun-failed-jobs``, only while ``run_attempt == 1``), without
retiring the exam nor spending its budget; if it fails again, today's
behavior (E2 retire or loop stop for a registration, CHG-1026 for an exam PR).

``run_attempt == 1`` is read as "the first attempt that ran jobs": a
registration draft's T40 usually waits for the owner's approval
(``action_required``, no job ran) and runs as attempt 2 (18/12: run
50371387068, approved at 19:35). Such an attempt is the first execution and
gets the one relaunch; any earlier attempt that ran jobs means it already had
its chance.

Before that step the rehearsal has not run the Worker nor decrypted anything:
checkouts, runtime setup and the request lifecycle check. The failure is
classified by the POSITION of the failed step, never by the log text. The
step lists below are the single source; test_chg1042_t40_infra_rerun compares
them with exam-rehearsal.yml. The ledger is GitHub's own attempts: a run
with an earlier attempt that ran jobs is never relaunched again.

Public GitHub metadata only: nothing here reads, decrypts or infers an exam.
"""
from __future__ import annotations
import importlib.util

from datetime import datetime, timezone
from pathlib import Path

# CHG-1206 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REHEARSE_STEP = "Rehearse this authorized task with the original Worker"
REHEARSE_JOB_PREFIX = "rehearse_task ("
AGGREGATE_JOB = "rehearse"
SELECT_JOB = "select"
RUNNER_STEPS = ("Set up job", "Initialize containers")
# The select job's checkouts only (its selection step is route logic).
SELECT_INFRA_STEPS = (
    "Checkout trusted main for selection",
    "Checkout candidate data for selection",
)
# rehearse_task: every step before REHEARSE_STEP, in order.
PRE_REHEARSE_STEPS = (
    "Checkout trusted main control code",
    "Checkout PR or main as data only (no execution)",
    "Bootstrap guard (rehearsal tool must already be on trusted main)",
    "Set up Python",
    "Install pinned shared Python acceptance runtime (T13)",
    "Set up Java 21 for EX6 (SHA pinned)",
    "Maven Central mirror with Central fallback (T57)",
    "Link JDK 21 and Maven into the vendored Worker's fixed PATH (EX6)",
    "Verify isolated Worker command environment uses Java 21 and Maven (EX6)",
    "Set up Node 22 for isolated Worker",
    "Expose Node, npm and PostgreSQL client in Worker fixed PATH",
    "Smoke-test isolated Node, npm, Java and disposable PostgreSQL",
    "Install fixed Playwright Chromium headless for FRONTEND acceptance",
    "Install age v1.3.2 from SHA-256 pinned GitHub Releases tarball",
    "Prepare the product's Maven cache before the exam is decrypted (CHG-1146)",
    "Check live request lifecycle for this task",
    "Open the exam of a product's lot in a step that runs no product code (CHG-1248)",
)
REHEARSAL_PATH = ".github/workflows/exam-rehearsal.yml"
REPO = route_identity.ROUTE_REPO
MARKER = "LF_T40_INFRA_RERUN"
# A first attempt older than this is never relaunched (GitHub refuses reruns
# of old runs, and a relaunch that cannot be dispatched must not hold the
# retire forever): after it, today's behavior.
RERUN_WINDOW_HOURS = 24
# Earlier attempts that may only be the owner's approval (action_required).
MAX_APPROVAL_ATTEMPTS = 2
RERUN = "RERUN"
PENDING = "PENDING"
TODAY = "TODAY"


def workflow_steps(text: str) -> tuple[list[str], list[str]]:
    """(select steps, rehearse_task steps before REHEARSE_STEP) of an
    exam-rehearsal.yml text, for the alignment test."""
    import yaml
    jobs = yaml.safe_load(text)["jobs"]
    select = [str(s.get("name") or s.get("uses") or "") for s in jobs[SELECT_JOB]["steps"]]
    task = [str(s.get("name") or s.get("uses") or "") for s in jobs["rehearse_task"]["steps"]]
    if task.count(REHEARSE_STEP) != 1:
        raise ValueError("T40_REHEARSE_STEP_NOT_UNIQUE")
    return select, task[:task.index(REHEARSE_STEP)]


def _steps(job) -> list[dict] | None:
    steps = job.get("steps") if isinstance(job, dict) else None
    if not isinstance(steps, list):
        return None
    rows = [s for s in steps if isinstance(s, dict)]
    if len(rows) != len(steps) or any(type(s.get("number")) is not int for s in rows):
        return None
    return rows


def _first_failed(rows: list[dict]) -> dict | None:
    failed = [s for s in rows if s.get("conclusion") == "failure"]
    return min(failed, key=lambda s: s["number"]) if failed else None


def _task_job_infra(job) -> str | None:
    rows = _steps(job)
    if rows is None:
        return None
    rehearse = [s for s in rows if s.get("name") == REHEARSE_STEP]
    if len(rehearse) != 1 or rehearse[0].get("conclusion") != "skipped":
        return None
    first = _first_failed(rows)
    if (first is None or first["number"] >= rehearse[0]["number"]
            or first.get("name") not in RUNNER_STEPS + PRE_REHEARSE_STEPS):
        return None
    return first["name"]


def _select_job_infra(job) -> str | None:
    rows = _steps(job)
    if rows is None:
        return None
    first = _first_failed(rows)
    if first is None or first.get("name") not in RUNNER_STEPS + SELECT_INFRA_STEPS:
        return None
    return first["name"]


def pre_rehearsal_failure(jobs) -> str | None:
    """The failed step when the attempt failed only before the rehearsal,
    else None. Every failed job must be the aggregate ``rehearse`` or a job
    that failed before the rehearsal (a ``rehearse_task`` job before
    REHEARSE_STEP, or the ``select`` job in its checkouts); at least one of
    those. Any other failed job, or any doubt, is not infrastructure."""
    if not isinstance(jobs, list) or not jobs:
        return None
    found = None
    for job in jobs:
        if not isinstance(job, dict):
            return None
        name = str(job.get("name") or "")
        if job.get("conclusion") != "failure":
            continue
        if name == AGGREGATE_JOB:
            continue
        if name.startswith(REHEARSE_JOB_PREFIX) and name.endswith(")"):
            step = _task_job_infra(job)
        elif name == SELECT_JOB:
            step = _select_job_infra(job)
        else:
            return None
        if step is None:
            return None
        found = found or step
    return found


def jobs_path(run: dict) -> str:
    return f"actions/runs/{int(run['id'])}/attempts/{int(run['run_attempt'])}/jobs?per_page=100"


def rerun_path(run: dict) -> str:
    return f"actions/runs/{int(run['id'])}/rerun-failed-jobs"


def rehearsal_run(run, head_sha: str | None = None) -> bool:
    """A T40 run of this repository's pull request (optionally on head_sha)."""
    head = (run.get("head_repository") or {}) if isinstance(run, dict) else {}
    return (isinstance(run, dict) and type(run.get("id")) is int and type(run.get("run_attempt")) is int
            and str(run.get("path") or "").split("@")[0] == REHEARSAL_PATH
            and (run.get("repository") or {}).get("full_name") == REPO
            and isinstance(head, dict) and head.get("full_name") == REPO
            and run.get("event") == "pull_request"
            and (head_sha is None or run.get("head_sha") == head_sha))


def _recent(run: dict, now: datetime | None) -> bool:
    try:
        moment = datetime.fromisoformat(str(run.get("updated_at")).replace("Z", "+00:00"))
    except ValueError:
        return False
    if moment.tzinfo is None:
        return False
    now = now or datetime.now(timezone.utc)
    return (now - moment).total_seconds() <= RERUN_WINDOW_HOURS * 3600


def decide(run: dict, jobs, now: datetime | None = None,
           first_executed: bool | None = None) -> tuple[str, str | None]:
    """(RERUN | PENDING | TODAY, failed step).

    PENDING: the run is not completed (a relaunch is running): nothing yet.
    RERUN: the first attempt that ran jobs failed only before the rehearsal,
    within RERUN_WINDOW_HOURS: relaunch once.
    TODAY: anything else, including a relaunch that failed again.

    ``first_executed``: no earlier attempt of the run ran a job. Attempt 1
    always is; a later attempt is only when every earlier one ended
    ``action_required`` (a registration draft waits for the owner's approval
    and runs as attempt 2: 18/12, run 50371387068). None means attempt 1."""
    if not rehearsal_run(run):
        return TODAY, None
    if run.get("status") != "completed":
        return PENDING, None
    first = run.get("run_attempt") == 1 if first_executed is None else first_executed
    if not first or run.get("conclusion") != "failure" or not _recent(run, now):
        return TODAY, None
    step = pre_rehearsal_failure(jobs)
    return (RERUN, step) if step is not None else (TODAY, None)


def attempt_jobs(read, run: dict) -> list | None:
    """The jobs of the run's current attempt (one read), or None."""
    found = read(jobs_path(run))
    rows = found.get("jobs") if isinstance(found, dict) else None
    return rows if isinstance(rows, list) else None


def first_executed_attempt(read, run: dict) -> bool:
    """No earlier attempt ran a job: attempt 1, or every earlier attempt
    ended ``action_required`` (at most MAX_APPROVAL_ATTEMPTS reads)."""
    attempt = run.get("run_attempt")
    if attempt == 1:
        return True
    if type(attempt) is not int or not 1 < attempt <= MAX_APPROVAL_ATTEMPTS + 1:
        return False
    for earlier in range(1, attempt):
        row = read(f"actions/runs/{int(run['id'])}/attempts/{earlier}")
        if not isinstance(row, dict) or row.get("conclusion") != "action_required":
            return False
    return True


def evaluate(read, run: dict, now: datetime | None = None) -> tuple[str, str | None]:
    """decide() with its reads: earlier attempts (only past attempt 1) and
    the jobs of the current attempt (only when it could be relaunched).
    ``read(path)`` returns parsed JSON; it may raise (the caller decides)."""
    if not rehearsal_run(run):
        return TODAY, None
    if run.get("status") != "completed":
        return PENDING, None
    if run.get("conclusion") == "action_required" and run.get("run_attempt") != 1:
        # A relaunch waiting for the owner's approval, like any registration
        # T40 today: not a new failure. Bounded by the same window.
        return (PENDING if _recent(run, now) else TODAY), None
    if run.get("conclusion") != "failure" or not _recent(run, now):
        return TODAY, None
    if not first_executed_attempt(read, run):
        return TODAY, None
    return decide(run, attempt_jobs(read, run), now, first_executed=True)


def check(read, job_id: int, head_sha: str, now: datetime | None = None) -> tuple[str, str | None, dict | None]:
    """For the CP3.6 sweep: from the failed check (job) the sweep found, the
    run it belongs to and the decision. ``read(path)`` returns parsed JSON
    and raises when GitHub cannot be read (then the caller retires nothing).
    Reads: the job, its run, then evaluate() (usually one or two more)."""
    job = read(f"actions/jobs/{int(job_id)}")
    run_id = job.get("run_id") if isinstance(job, dict) else None
    if type(run_id) is not int:
        return TODAY, None, None
    run = read(f"actions/runs/{run_id}")
    if not rehearsal_run(run, head_sha):
        return TODAY, None, None
    decision, step = evaluate(read, run, now)
    return decision, step, run


def already_announced(comments, task: str, run_id: int) -> bool:
    marker = f"<!-- {MARKER}:{task}:{int(run_id)} -->"
    return any(marker in str(c.get("body") or "") for c in comments or []
               if isinstance(c, dict) and (c.get("user") or {}).get("login") == route_identity.ACTIONS_BOT)


def line(*, repo: str, task: str, run_id: int, step: str, where: str, attempt: int = 1) -> str:
    url = f"https://github.com/{repo}/actions/runs/{int(run_id)}"
    return (f"<!-- {MARKER}:{task}:{int(run_id)} -->\n"
            f"Relanzamiento automático del ensayo T40 por infraestructura ({where}, sin retirar el examen ni "
            f"gastar su presupuesto): falló «{step}» en {url} (intento {int(attempt)}); se relanzan sus jobs "
            f"fallidos (intento {int(attempt) + 1}) en la misma corrida. Si vuelve a fallar, sigue lo de siempre.")
