"""CHG-0881: dry CP3.6 sweep for route-rehearsal.yml (kind sweep-dry).

Usage: python -I dry_sweep.py <tree> <main_sha> <out_json> <max_calls>

Runs the CP3.6 sweep code of <tree> (base or ref worktree) with real GitHub
reads and ZERO writes:

- every write (gh pr/issue/label/workflow mutations, gh api with a method,
  field or body, git push, git worktree add) is intercepted, never executed,
  and listed in the result;
- every gh invocation counts as one call; at <max_calls> the sweep stops with
  REHEARSAL_CALL_CAP_REACHED (a BaseException, so no phase can swallow it);
- the token of the job is read-only anyway (GITHUB_TOKEN with read
  permissions or the read-only App), a second barrier against writes.

Never imported by the route; only the rehearsal workflow runs it.
"""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

READ_GH = {("pr", "list"), ("pr", "view"), ("pr", "diff"), ("pr", "checks"),
           ("run", "list"), ("run", "view"), ("run", "download"),
           ("issue", "view"), ("issue", "list"), ("release", "view")}
WRITE_FLAGS = ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input")


class CallCapReached(BaseException):
    """Stops the sweep at the call cap; BaseException on purpose."""


def is_write(args) -> bool:
    args = [str(a) for a in args]
    if not args:
        return False
    if Path(args[0]).name == "git":
        return len(args) > 1 and (args[1] == "push" or args[1:3] == ["worktree", "add"])
    if Path(args[0]).name != "gh" or len(args) < 2:
        return False
    if args[1] == "api":
        return any(a in WRITE_FLAGS for a in args[2:])
    return tuple(args[1:3]) not in READ_GH


def is_gh(args) -> bool:
    return bool(args) and Path(str(list(args)[0])).name == "gh"


class Guard:
    def __init__(self, real, cap: int):
        self.real = real
        self.cap = cap
        self.calls = 0
        self.writes: list[str] = []

    def __call__(self, args, *a, **k):
        if isinstance(args, (list, tuple)) and is_write(args):
            self.writes.append(" ".join(str(x) for x in list(args)[:4]))
            if [str(x) for x in list(args)[:3]] == ["git", "worktree", "add"]:
                raise OSError("DRY_RUN_NO_WORKTREE")
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if isinstance(args, (list, tuple)) and is_gh(args):
            if self.calls >= self.cap:
                raise CallCapReached("REHEARSAL_CALL_CAP_REACHED")
            self.calls += 1
        return self.real(args, *a, **k)


def main(argv: list[str]) -> int:
    tree, main_sha, out, cap = Path(argv[0]).resolve(), argv[1], Path(argv[2]), int(argv[3])
    for extra in (tree / "pilot/worker_v08", tree / "pilot/orchestrator", tree):
        sys.path.insert(0, str(extra))
    guard = Guard(subprocess.run, cap)
    subprocess.run = guard
    status, error = "REHEARSAL_SWEEP_DONE", None
    calls: dict = {}
    result = None
    started = time.monotonic()
    try:
        import chain_lots  # noqa: E402  (the tree's own sweep)
        try:
            import pilot.orchestrator.sweep_api_budget as budget  # noqa: E402
        except ImportError:
            budget = None
        if hasattr(chain_lots, "check_main"):
            chain_lots.check_main = lambda: main_sha
        kwargs = {"sweep": True}
        if "base_sha" in inspect.signature(chain_lots.process).parameters:
            kwargs["base_sha"] = main_sha
        if budget is not None and hasattr(budget, "phase"):
            original = budget.phase

            @contextmanager
            def phase(name):
                with original(name):
                    try:
                        yield
                    finally:
                        active = budget.current()
                        print("PARTIAL", name, dict(active.calls) if active else None, flush=True)

            budget.phase = phase
            with budget.session() as session:
                try:
                    result = chain_lots.process(**kwargs)
                finally:
                    calls = dict(session.calls)
        else:
            result = chain_lots.process(**kwargs)
    except CallCapReached:
        status = "REHEARSAL_CALL_CAP_REACHED"
    except Exception as exc:  # the rehearsal records, never hides, a crash
        status, error = "REHEARSAL_SWEEP_CRASHED", f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        subprocess.run = guard.real
    outcomes = result if isinstance(result, list) else ([] if result is None else [result])
    out.write_text(json.dumps({
        "status": status, "error": error, "gh_calls": guard.calls, "cap": cap,
        "api_calls": calls, "api_calls_total": sum(v for v in calls.values() if isinstance(v, int)),
        "writes_intercepted": guard.writes, "writes_executed": 0,
        "outcomes": outcomes[:300], "seconds": round(time.monotonic() - started, 1),
    }, ensure_ascii=False, sort_keys=True, indent=1, default=str) + "\n", "utf-8")
    print(status, guard.calls, len(guard.writes), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
