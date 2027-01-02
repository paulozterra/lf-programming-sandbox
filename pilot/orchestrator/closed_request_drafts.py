#!/usr/bin/env python3
"""CHG-0868: retire the bot's drafts of a closed request.

CP3.6 retires its own stale drafts only while a request is open
(chain_lots.close_stale_drafts runs inside reconcile_complete_chain and
requires an open request). Once the request closes, the sweep returns early
with inactive_reason, so its CHAIN_COMPLETE, CHAIN_BLOCKED, CHAIN_TERMINAL and
H_REPORT drafts stayed open forever (#1173 for req-1095).

Two callers share the selection here:
- T9 finalize (request_finalize.close_request_bot_drafts) when it closes a
  request, and on every run for a request that was already closed, behind the
  T9 administrative-close guard;
- the CP3.6 sweep (``--sweep``) as a fallback, behind the request lifecycle
  read: only a closed request (finalized, cancelled or failed) qualifies; a
  suspended or open one never does.

Only open drafts authored by the bot, in this repository, on a branch of the
four generated families for a numbered request qualify. Human PRs, PRs from
forks, ready PRs and drafts of any other branch are never touched.
CHG-0877: a plan without an issue that the owner retired
(``retired_non_issue_requests`` in the lifecycle allowlist) is a closed
request too, so its drafts qualify; an enrolled or unknown one never does.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

BRANCH = re.compile(
    r"lf/(?:chain-complete|chain-blocked|chain-terminal|chain-lot|chain-programmer|chain-destination|evidence)/"
    r"(req-[1-9][0-9]*|[a-z][a-z0-9_-]{0,63})-[0-9a-f]{12}")
NUMBERED = re.compile(r"req-[1-9][0-9]*")
BOT_LOGINS = frozenset({route_identity.ACTIONS_BOT, *route_identity.ACTIONS_BOT_ALIASES})
LISTING = "pulls?state=open"
LIST_LIMIT = 200
CHG = "CHG-0868"


def request_of(*, number, ref, login, draft, same_repository) -> str | None:
    """The closed-request candidate's slug, or None when the PR is out of scope."""
    if (type(number) is not int or number < 1 or not isinstance(ref, str)
            or login not in BOT_LOGINS or draft is not True or same_repository is not True):
        return None
    match = BRANCH.fullmatch(ref)
    if not match:
        return None
    slug = match.group(1)
    if NUMBERED.fullmatch(slug):
        return slug
    from pilot.orchestrator import request_lifecycle as rl
    try:
        return slug if rl._synthetic_retired(slug, rl.ALLOWLIST) else None
    except rl.RequestStateError:
        return None


def from_rest(pull, repository: str) -> tuple[str, str] | None:
    """(slug, branch) of a REST pulls item that qualifies; None otherwise."""
    if not isinstance(pull, dict) or pull.get("state") != "open":
        return None
    head = pull.get("head")
    if not isinstance(head, dict):
        return None
    repo = head.get("repo")
    slug = request_of(number=pull.get("number"), ref=head.get("ref"),
                      login=(pull.get("user") or {}).get("login"), draft=pull.get("draft"),
                      same_repository=isinstance(repo, dict) and repo.get("full_name") == repository)
    return (slug, head["ref"]) if slug else None


def from_cli(row) -> tuple[str, str] | None:
    """(slug, branch) of a `gh pr list --json` row that qualifies; None otherwise."""
    if not isinstance(row, dict):
        return None
    slug = request_of(number=row.get("number"), ref=row.get("headRefName"),
                      login=(row.get("author") or {}).get("login"), draft=row.get("isDraft"),
                      same_repository=row.get("isCrossRepository") is False)
    return (slug, row["headRefName"]) if slug else None


def marker(slug: str, number: int) -> str:
    return f"<!-- LF_CLOSED_REQUEST_DRAFT:{slug}:{number} -->"


def comment(slug: str, number: int, outcome: str) -> str:
    return (f"{marker(slug, number)}\nEl pedido `{slug}` está cerrado ({outcome}). "
            f"Este borrador del bot ya no se integrará y se cierra ({CHG}).")


def sweep() -> dict:
    """CP3.6 fallback: close every qualifying draft whose request is closed."""
    from pilot.orchestrator import chain_lots as cl
    from pilot.orchestrator.request_lifecycle import (
        request_state, CLOSED_FINALIZED, CLOSED_CANCELLED, CLOSED_FAILED)
    closed_states = (CLOSED_FINALIZED, CLOSED_CANCELLED, CLOSED_FAILED)
    rows = json.loads(cl.run("gh", "pr", "list", "--repo", cl.REPO, "--state", "open",
                             "--limit", str(LIST_LIMIT), "--json",
                             "number,headRefName,author,isDraft,isCrossRepository"))
    if not isinstance(rows, list) or len(rows) >= LIST_LIMIT:
        raise ValueError("CLOSED_REQUEST_DRAFTS_LIST_INVALID")
    states, closed, kept = {}, [], []
    for row in rows:
        found = from_cli(row)
        if found is None:
            continue
        slug, _branch = found
        if slug not in states:
            states[slug] = request_state(slug, cl.lifecycle_api, root=cl.ROOT)
        if states[slug] not in closed_states:
            kept.append({"pr": row["number"], "request": slug, "state": states[slug]})
            continue
        cl.run("gh", "pr", "close", str(row["number"]), "--repo", cl.REPO, "--delete-branch",
               "--comment", comment(slug, row["number"], states[slug]))
        closed.append({"pr": row["number"], "request": slug})
    return {"status": "CLOSED_REQUEST_DRAFTS_DONE" if closed else "CLOSED_REQUEST_DRAFTS_NONE",
            "closed": closed, "kept": kept}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", action="store_true", required=True)
    parser.parse_args(argv)
    try:
        print(json.dumps(sweep(), sort_keys=True))
        return 0
    except (Exception, SystemExit) as exc:  # the CP3.6 sweep never fails on its fallback
        code = re.sub(r"[^A-Z0-9_:-]", "", str(exc))[:120] or type(exc).__name__
        print(json.dumps({"status": "CLOSED_REQUEST_DRAFTS_BLOCKED", "reason": code}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
