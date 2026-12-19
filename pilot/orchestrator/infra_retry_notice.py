"""CHG-1041: one short line on the request issue for each automatic relaunch.

Owner, 18/12/2026: «que la ruta relance sola lo que falló por
infraestructura»; each automatic relaunch leaves on the request issue the
step that failed, the original run and the new one, so the owner sees it
without asking. Used by T21 (CP3.6) and by any other infrastructure relaunch
of the route (CHG-1040).

The relaunch itself is already single (each caller has its own ledger), so
the line is written once, right after the dispatch: no comment read. The new
run is looked up by its exact run-name in the workflow's dispatch listing, at
most ``TRIES`` uncached reads a few seconds apart; if it is not listed yet,
the line names the run-name instead of a number. Never blocks the relaunch.
"""
from __future__ import annotations

MARKER = "LF_INFRA_RETRY"
TRIES = 3
WAIT_SECONDS = (4, 8)
URL = "https://github.com/{repo}/actions/runs/{id}"


def marker(key: str) -> str:
    return f"<!-- {MARKER}:{key} -->"


def body(*, repo: str, key: str, step: str, original_run_id: int, new_run_id: int | None,
         title: str) -> str:
    original = URL.format(repo=repo, id=int(original_run_id))
    new = (URL.format(repo=repo, id=int(new_run_id)) if new_run_id is not None
           else f"`{title}` (todavía sin número)")
    return (f"{marker(key)}\nRelanzamiento automático por infraestructura (sin cobrar intento): "
            f"falló «{step}» en {original}; nueva corrida: {new}.")


def find_new_run(read, *, workflow: str, title: str, after_id: int, sleep) -> int | None:
    """The id of the dispatch run named ``title`` created after ``after_id``."""
    for attempt in range(TRIES):
        if attempt:
            sleep(WAIT_SECONDS[min(attempt - 1, len(WAIT_SECONDS) - 1)])
        listing = read(f"actions/workflows/{workflow}/runs?event=workflow_dispatch&per_page=20")
        rows = listing.get("workflow_runs") if isinstance(listing, dict) else None
        found = [row["id"] for row in rows or [] if isinstance(row, dict)
                 and row.get("display_title") == title and type(row.get("id")) is int
                 and row["id"] > after_id]
        if found:
            return max(found)
    return None


def announce(*, repo: str, issue: int, key: str, step: str, original_run_id: int, workflow: str,
             title: str, read, comment, sleep) -> dict:
    """Write the line; returns the outcome row (never raises for a lookup)."""
    try:
        new_id = find_new_run(read, workflow=workflow, title=title, after_id=original_run_id,
                              sleep=sleep)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        new_id = None
    comment(int(issue), body(repo=repo, key=key, step=step, original_run_id=original_run_id,
                             new_run_id=new_id, title=title))
    return {"status": "INFRA_RETRY_NOTICE_POSTED", "key": key, "issue": int(issue),
            "source_run_id": original_run_id, "new_run_id": new_id}
