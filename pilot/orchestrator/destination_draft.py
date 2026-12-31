#!/usr/bin/env python3
"""CHG-1225 (E2-e): the draft that writes a request's destination.

A request whose destination label passed every T7 control (CHG-1224: the
destination is on, it accepts the ficha and an admin put the label) but whose
``pilot/runs/<request>/destination.json`` does not exist yet is not admitted.
T7 writes that file in a draft (branch ``rd.DRAFT_PREFIX`` + ``<request>-<sha12>``), like
``lf/chain-programmer``: the owner labels it to merge and the Train
merges it; Policy C never labels it. The T7 sweep admits the request once the
file is on main, and does not write a second draft while one is open.

Everything is checked again here, right before writing, with fresh reads. With
every remote destination off (``saly``, E2) no request reaches this file.

The product's main is read with the job's own token: enough for a public
repository; a private one needs the route's App (E4).

API budget: 0 calls with an empty list. Per request: issue, events, permission
and product main (4), plus the calls of any CP3.6 draft.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import re
from pathlib import Path

from pilot.orchestrator import request_destination as rd

ROOT = Path(__file__).resolve().parents[2]
SHA = re.compile(r"[0-9a-f]{40}\Z")


class DestinationDraftError(ValueError):
    pass


def value_for(request: str, *, root: Path = ROOT, gh=rd._gh) -> dict:
    """The content of destination.json, from live reads; raises unless the
    request still passes every control and carries no destination yet."""
    repo, number = rd.route_identity.ROUTE_REPO, int(request[4:])
    issue = gh([f"repos/{repo}/issues/{number}"])
    if not isinstance(issue, dict) or issue.get("pull_request") or issue.get("state") != "open":
        raise DestinationDraftError("DESTINATION_DRAFT_ISSUE_NOT_OPEN")
    seen = {}

    def events(_number):
        seen["events"] = rd.issue_events(gh, repo, number)
        return seen["events"]

    code = rd.admission_code(request, issue, root=root, events=events,
                             permission=lambda login: gh([f"repos/{repo}/collaborators/{login}/permission"]))
    if code != rd.PENDING:
        raise DestinationDraftError("DESTINATION_DRAFT_NOT_PENDING:" + str(code))
    label = rd.labels_of(issue)[0]
    name, item = rd._listed(label, root)
    author, at = rd.label_event(label, seen["events"])
    head = gh([f"repos/{item['repo']}/commits/main"])
    sha = head.get("sha") if isinstance(head, dict) else None
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise DestinationDraftError("DESTINATION_DRAFT_PRODUCT_MAIN_INVALID")
    return {"schema_version": rd.destinations.REQUEST_SCHEMA_VERSION, "destination": name,
            "product_repo": item["repo"], "product_base_sha_at_t7": sha,
            "labeled_by": author, "labeled_at": at}


def write_draft(request: str, value: dict) -> dict:
    """One draft PR with destination.json, by CP3.6's own draft primitives."""
    from pilot.config.project_config import storage_path
    from pilot.orchestrator import chain_lots as cl
    head = cl.run("git", "rev-parse", "HEAD")
    prefix = f"{rd.DRAFT_PREFIX}{request}-"
    branch = prefix + head[:12]
    if cl.pending_draft(prefix) or cl.run("git", "ls-remote", "--heads", "origin", branch):
        return {"status": "DESTINATION_DRAFT_PENDING"}

    def prepare(root: Path):
        target = storage_path("requests_root", root=root) / request / rd.destinations.REQUEST_FILE
        if target.exists() or target.is_symlink():
            raise DestinationDraftError("DESTINATION_DRAFT_ALREADY_RECORDED")
        target.write_bytes(cl.canonical(value))
        # This job has no git identity of its own (CP3.6's workflow sets it).
        cl.run("git", "config", "user.name", rd.route_identity.ACTIONS_BOT, cwd=root)
        cl.run("git", "config", "user.email",
               f"41898282+{rd.route_identity.ACTIONS_BOT}@users.noreply.github.com", cwd=root)
        return cl.draft(root, branch, request, [target.relative_to(root).as_posix()],
                        f"Destination label of {request} (admin-verified): {value['destination']} "
                        f"({value['product_repo']}). Owner-reviewed Train merge; Policy C never labels it.",
                        f"DESTINATION {request} ({value['destination']})")
    return {"status": "DESTINATION_DRAFT", **cl.worktree(head, branch, prepare)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pending", type=Path, required=True)
    args = parser.parse_args(argv)
    rd._repository()
    if not args.pending.is_file():
        print("DESTINATION_DRAFT_NONE")
        return 0
    failed = False
    for request in args.pending.read_text("utf-8").split():
        try:
            if not rd.SLUG.fullmatch(request):
                raise DestinationDraftError("DESTINATION_DRAFT_REQUEST_INVALID")
            print(json.dumps({"request": request, **write_draft(request, value_for(request))}))
        except (RuntimeError, ValueError, OSError) as exc:
            print(f"DESTINATION_DRAFT_FAILED:{request}:{str(exc)[:200]}")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
