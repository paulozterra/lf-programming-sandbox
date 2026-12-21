#!/usr/bin/env python3
"""CHG-1045: the route announces an examiner claim that nobody works on.

Fact (20/12/2026): an examiner claim (label ``examiner-working`` and the
comment "escribiendo el examen") had no expiry. If the session that claimed
died, the task stayed in flight forever and the request stopped with no
notice; only the owner could free it by hand. #1540 showed the other half: a
living session worked 71 minutes (22:30:56 to 23:42:19) with no public sign
in between, so nobody could tell a living session from a dead one.

Run by the scheduled route watchdog (``request-failure-watchdog.yml``, every
10 minutes), like the programmer's ``LOTE_SIN_PROPUESTA``. For each open
``exam-request`` issue labelled ``examiner-working`` (not ``examiner-blocked``)
it applies ``examiner_claim.claim_status``:

* ``EXAMINADOR_RECLAMO_VENCIDO``: the claim had no signal of life for more
  than 90 minutes. One comment per claim (marker
  ``LF_EXAMINER_CLAIM_EXPIRED:<task>:<claim id>``, no exam content) and the
  label ``exam-retry``, which wakes the examiner's event routine; the queue
  offers the task again and the next run goes on from the vueltas spent.
* ``EXAMINADOR_RECLAMO_VENCIDO_TOPE``: it expired again after two announced
  expiries in the round. One comment, no label: the owner decides (the same
  way as ``examiner-blocked``: remove ``examiner-working``, put ``exam-retry``).

A live claim, a claim posted before this procedure (no liveness marker) and a
task without a claim comment are left alone, as before. D22: before writing,
the exam's request must be OPEN (``request_lifecycle.request_state``).
It never removes a label and never touches ``examiner-blocked``.

API budget (LF-ROUTE-GITHUB-ACTIONS-API-QUOTA): 1 listing of the open issues
labelled ``examiner-working`` per sweep (read token); 1 comments page per
such issue; only for an expiry not yet announced: the D22 reads and 2 writes
(comment and label). Prints ``API_CALLS:WATCHDOG_EXAMINER_CLAIM:<n>``.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from pilot.orchestrator import examiner_claim as ec
from pilot.orchestrator.examiner_queue import (BLOCKED_LABEL, RETRY_LABEL, WORKING_LABEL,
                                               parse_request)

ROOT = Path(__file__).resolve().parents[2]
CODE = "EXAMINADOR_RECLAMO_VENCIDO"
LIMIT_CODE = "EXAMINADOR_RECLAMO_VENCIDO_TOPE"


def body(code: str, row: dict, status: dict) -> str:
    claim = status["expired_claim"]
    spent = status["rounds_spent"]
    since = status.get("last_signal", "?")
    if code == CODE:
        return "\n".join([
            f"<!-- LF_EXAMINER_CLAIM_EXPIRED:{row['task']}:{claim} -->",
            f"**`{CODE}`**: el reclamo del examinador sobre `{row['task']}` (comentario {claim}) "
            f"no da señal de vida desde {since}, hace más de {ec.EXPIRY_MINUTES} min.",
            "",
            f"La tarea vuelve a la cola del examinador; la próxima corrida sigue desde la vuelta "
            f"{spent + 1} de {ec.MAX_ROUNDS} (vueltas gastadas: {spent}). Si la sesión anterior "
            "sigue viva, se retira sola al comprobar su reclamo. Se agrega `exam-retry`.",
        ])
    return "\n".join([
        f"<!-- LF_EXAMINER_CLAIM_EXPIRED_LIMIT:{row['task']}:{claim} -->",
        f"**`{LIMIT_CODE}`**: el reclamo del examinador sobre `{row['task']}` (comentario {claim}) "
        f"volvió a vencer, sin señal de vida desde {since}, después de {ec.MAX_RETAKES} "
        "retomas automáticas en esta vuelta.",
        "",
        "La ruta no la vuelve a ofrecer: decide el owner (como con `examiner-blocked`: quitar "
        f"`{WORKING_LABEL}` y poner `{RETRY_LABEL}`). Vueltas gastadas: {spent} de {ec.MAX_ROUNDS}.",
    ])


def sweep(*, now: dt.datetime, gh_read, gh_post, request_open, repo: str) -> list[str]:
    issues = gh_read(f"repos/{repo}/issues?state=open&labels={WORKING_LABEL}&per_page=100")
    if not isinstance(issues, list):
        raise ValueError("ISSUES_INVALID")
    out = []
    for issue in issues:
        row = parse_request(issue)
        if row is None or row["blocked"] or not row["working"]:
            continue
        comments = gh_read(f"repos/{repo}/issues/{row['issue']}/comments?per_page=100")
        if not isinstance(comments, list):
            raise ValueError("COMMENTS_INVALID")
        status = ec.claim_status(comments, row["task"], now)
        state = status["status"]
        if state not in ("EXPIRED", "EXPIRED_LIMIT"):
            out.append(f"{row['task']}:CLAIM_{state}")
            continue
        if status.get("announced") or status.get("holder") is None:
            out.append(f"{row['task']}:{CODE if state == 'EXPIRED' else LIMIT_CODE}_ALREADY_SENT")
            continue
        if not request_open(row["request"]):
            out.append(f"{row['task']}:REQUEST_NOT_OPEN")
            continue
        code = CODE if state == "EXPIRED" else LIMIT_CODE
        gh_post(f"repos/{repo}/issues/{row['issue']}/comments", {"body": body(code, row, status)})
        if state == "EXPIRED":
            gh_post(f"repos/{repo}/issues/{row['issue']}/labels", {"labels": [RETRY_LABEL]})
        out.append(f"{row['task']}:{code}")
    return out or ["WATCHDOG_EXAMINER_CLAIM_NONE"]


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _gh(args: list[str], payload: dict | None = None):
    from pilot.github_tokens import gh_read_env
    argv = ["gh", "api", *args] + (["--input", "-"] if payload is not None else [])
    done = subprocess.run(argv, input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60, env=gh_read_env(argv))
    if done.returncode != 0:
        raise RuntimeError("WATCHDOG_EXAMINER_CLAIM_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", action="store_true", required=True)
    parser.add_argument("--dry-run", action="store_true",
                        help="read and decide, never write (rehearsal)")
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("WATCHDOG_EXAMINER_CLAIM_REPO_INVALID", file=sys.stderr)
        return 1
    calls = [0]

    def read(path):
        calls[0] += 1
        return _gh([path])

    def post(path, payload):
        if args.dry_run:
            text = payload.get("body") or json.dumps(payload)
            print("DRY_RUN_WOULD_WRITE:" + path + ":" + text.splitlines()[-1 if "labels" in payload else 1][:160])
            return None
        calls[0] += 1
        return _gh(["-X", "POST", path], payload)

    def request_open(slug):
        from pilot.orchestrator.request_lifecycle import OPEN, request_state

        def api(path):
            calls[0] += 1
            return _gh([f"repos/{repo}/{path}"])
        try:
            return request_state(slug, api, root=ROOT) == OPEN
        except Exception:      # unresolved: never write (D22)
            return False

    try:
        for line in sweep(now=_now(), gh_read=read, gh_post=post,
                          request_open=request_open, repo=repo):
            print(line)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError,
            subprocess.SubprocessError) as exc:
        print("WATCHDOG_EXAMINER_CLAIM_FAILED:" + type(exc).__name__)
        print(f"API_CALLS:WATCHDOG_EXAMINER_CLAIM:{calls[0]}")
        return 1
    print(f"API_CALLS:WATCHDOG_EXAMINER_CLAIM:{calls[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
