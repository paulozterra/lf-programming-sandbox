"""R1: locate a request whose T7 delivery was cancelled before admission.

Called only by the scheduled, globally serialized T7 workflow. No user prompt,
model invocation or direct merge. Source is trusted main and verified GitHub
request/Train provenance; never inspect proposal code as instructions.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys

from pilot.config.project_config import storage_path
from pilot.orchestrator.request_lifecycle import request_state, OPEN
from pilot.orchestrator import chain_lots
from pilot.auto_integrate import original_request_merge
from pilot.orchestrator import request_destination

ROOT = Path(__file__).resolve().parents[2]
REQUEST = re.compile(r"req-[1-9][0-9]*\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


def _t7_history() -> list[dict]:
    rows = []
    for page in range(1, 11):
        obj = chain_lots.api(f"actions/workflows/t7-request.yml/runs?per_page=100&page={page}")
        chunk, total = obj.get("workflow_runs"), obj.get("total_count")
        if (not isinstance(chunk, list) or type(total) is not int
                or total < 0 or total > 1000
                or len(chunk) != min(100, max(0, total - len(rows)))
                or any(not isinstance(x, dict) for x in chunk)):
            raise ValueError("R1_T7_HISTORY_INCOMPLETE")
        rows.extend(chunk)
        if len(rows) == total:
            break
    else:
        raise ValueError("R1_T7_HISTORY_INCOMPLETE")
    if len({r.get("id") for r in rows}) != len(rows):
        raise ValueError("R1_T7_HISTORY_INCOMPLETE")
    return rows


MAX_T7_FAILURES = 3
ROUTE_PATHS = ("pilot", "analysis")


def latest(rows: list[dict]) -> dict:
    return max(rows, key=lambda r: (str(r.get("created_at") or ""), int(r.get("id") or 0)))


def route_changed_since(root: Path, run: dict) -> bool:
    """True if trusted main changed route code after the commit a run used."""
    import subprocess
    sha = run.get("head_sha")
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        return False
    try:
        ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"],
                                  cwd=root, capture_output=True, timeout=60).returncode == 0
        if not ancestor:
            return False
        changed = subprocess.run(["git", "diff", "--name-only", sha, "HEAD", "--", *ROUTE_PATHS],
                                 cwd=root, capture_output=True, text=True, timeout=60, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    # Request artifacts, exams and native task records are data, not route code.
    data = ("pilot/runs/", "pilot/holdouts/", "pilot/worker_v08/native_tasks/",
            "pilot/native_proposals/")
    return any(line and not line.startswith(data) for line in changed.splitlines())


def generated_pr_touching(prs: list, rel: str) -> int | None:
    """Number of an open generated T7 PR whose files touch the request folder
    `rel` (relative to the repository root), or None."""
    for pr in prs:
        if (not isinstance(pr, dict) or type(pr.get("number")) is not int
                or not str((pr.get("head") or {}).get("ref") or "").startswith(
                    "lf/generated-t7/")):
            continue
        changes = chain_lots.api_list(f"pulls/{pr['number']}/files")
        if any(str(row.get("filename") or "").startswith(f"{rel}/")
               for row in changes if isinstance(row, dict)):
            return pr["number"]
    return None


# CHG-0808 (H3): one "already admitted" check for every T7 entry. A merged
# request starts two T7 runs on purpose (push to main and the Train handoff
# after main CI; both kept, rule 8). They are serialized by the workflow's
# concurrency group, so the second one must find the first one's work and
# stop green instead of regenerating it and failing on the push.
ADMITTED_FILES = ("analysis.json", "state.json")


def _git(root: Path, *args: str, timeout: int = 120):
    import subprocess
    try:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("T7_ADMITTED_GIT_FAILED") from exc


def fetch_main(root: Path) -> None:
    """Refresh origin/main: the other T7 run may have merged meanwhile."""
    if _git(root, "fetch", "--quiet", "--no-tags", "origin", "main").returncode != 0:
        raise ValueError("T7_ADMITTED_FETCH_FAILED")


def on_latest_main(root: Path, rel_file: str) -> bool:
    """True if rel_file exists on origin/main (call fetch_main first)."""
    return _git(root, "cat-file", "-e", f"origin/main:{rel_file}", timeout=60).returncode == 0


def already_admitted(rel: str, *, root: Path = ROOT, local: bool = True,
                     prs: list | None = None) -> str | None:
    """Why the request folder `rel` (e.g. pilot/runs/req-7) is already
    admitted by T7, or None.

    local=True also trusts the checked-out main (the T7 checkout, before any
    file is generated). local=False looks only at the remote: the latest main
    and the open generated PRs (used after this run generated its own files)."""
    if not REQUEST_FOLDER.fullmatch(rel):
        raise ValueError("T7_ADMITTED_REQUEST_INVALID")
    folder = root / rel
    if local and any((folder / name).exists() for name in ADMITTED_FILES):
        return "MAIN_ANALYSIS"
    fetch_main(root)
    if any(on_latest_main(root, f"{rel}/{name}") for name in ADMITTED_FILES):
        return "LATEST_MAIN_ANALYSIS"
    prs = chain_lots.api_list("pulls?state=open") if prs is None else prs
    if not isinstance(prs, list):
        raise ValueError("T7_ADMITTED_PRS_INCOMPLETE")
    number = generated_pr_touching(prs, rel)
    return None if number is None else f"GENERATED_PR_OPEN:{number}"


# The same request paths T7's resolve step accepts (push, dispatch, schedule).
REQUEST_FOLDER = re.compile(r"pilot/runs/[a-z][a-z0-9_-]{0,63}\Z")


def _requests(listing: Path) -> list[tuple[str, str]]:
    found = []
    for row in listing.read_text(encoding="utf-8").splitlines():
        row = row.strip()
        if not row:
            continue
        if not row.endswith("/request.md") or not REQUEST_FOLDER.fullmatch(row[:-len("/request.md")]):
            raise ValueError("T7_ADMITTED_LISTING_INVALID")
        found.append((row, row[:-len("/request.md")]))
    return found


def filter_admitted(listing: Path, *, root: Path = ROOT) -> list[str]:
    """Drop already admitted requests from the T7 listing; return notices."""
    keep, notices = [], []
    for row, rel in _requests(listing):
        reason = already_admitted(rel, root=root)
        if reason is None:
            keep.append(row)
        else:
            notices.append(f"T7_ALREADY_ADMITTED:{rel.rsplit('/', 1)[1]}:{reason}")
    listing.write_text("".join(row + "\n" for row in keep), encoding="utf-8")
    return notices


def duplicate_push(listing: Path, *, root: Path = ROOT) -> list[str] | None:
    """After a rejected push: notices if every request of the run is already
    admitted on the remote (a duplicate run), else None (a real failure)."""
    rows = _requests(listing)
    if not rows:
        return None
    notices = []
    for _, rel in rows:
        reason = already_admitted(rel, root=root, local=False)
        if reason is None:
            return None
        notices.append(f"T7_DUPLICATE_BRANCH:{rel.rsplit('/', 1)[1]}:{reason}")
    return notices


# CHG-0951 (PG-10, owner decision 13/12/2026): a NEW request whose ficha has
# gaps stops in the analysis with a successful T7 run, no analysis on main, the
# label below and a decision packet whose marker carries the ficha pin
# (SOURCE_PIN.json sha256) it was computed with. When a PR that corrects the
# ficha reaches main, the pin changes and this sweep selects the request again
# (only that request: its own ficha changed). Same ficha: it keeps waiting.
DECISION_LABEL = "lf-request-decision"
ACTIVE = ("queued", "in_progress", "waiting", "pending", "requested")


def decision_resume(root: Path, request: str, request_file: Path, runs: list[dict]) -> str | None:
    """RESUME, WAIT or None (no decision packet: the existing R1 logic decides)."""
    from analysis.host.request_catalog import resolve, CatalogueBlocked
    from pilot.orchestrator import decision_packet
    number = int(request[4:])
    issue = chain_lots.api(f"issues/{number}")
    labels = {x.get("name") for x in (issue.get("labels") or []) if isinstance(x, dict)}
    if DECISION_LABEL not in labels:
        return None
    comments = chain_lots.api_list(f"issues/{number}/comments")
    pinned = decision_packet.latest_packet_pin(comments, request)
    if pinned is None:
        return None
    try:
        _, fixture = resolve(root, request_file.read_bytes())
        current = {decision_packet.resume_pin(fixture),
                   # CHG-0967: a write-scope stop pins the ficha, the profile and
                   # the vocabulary; it waits while none of them changed.
                   decision_packet.resume_pin(fixture, scope=True),
                   # CHG-0977: a route stop also pins the FRONTEND lot planner.
                   decision_packet.resume_pin(fixture, route=True),
                   decision_packet.resume_pin(fixture, scope=True, route=True)}
        # CHG-0975: a contract stop also pins the versioned contracts.
        current |= {decision_packet.resume_pin(fixture, scope=s, route=r, contract=True)
                    for s in (False, True) for r in (False, True)}
        # CHG-0944: a rule-ledger stop also pins the planner and the ledger.
        current |= {decision_packet.resume_pin(fixture, scope=s, contract=c, ledger=True)
                    for s in (False, True) for c in (False, True)}
    except (CatalogueBlocked, OSError, ValueError):
        return "WAIT"   # the catalogue no longer resolves: a human looks at it
    if pinned in current:
        return "WAIT"
    # Scheduled runs are titled with main's SHA, not the request: count every
    # T7 run after the latest packet. One active run: wait for it. A resume
    # that keeps failing is bounded (the route watchdog already woke).
    posted = max((str(c.get("created_at") or "") for c in comments
                  if (c.get("user") or {}).get("login") == decision_packet.BOT
                  and decision_packet.marker(request, pinned) in str(c.get("body") or "")),
                 default="")
    later = [r for r in runs if str(r.get("created_at") or "") > posted]
    if any(r.get("status") in ACTIVE for r in later):
        return "WAIT"
    if sum(1 for r in later if r.get("status") == "completed"
           and r.get("conclusion") == "failure") >= MAX_T7_FAILURES:
        return "WAIT"
    return "RESUME"


def released_matches(request: str, issue, matches: list[dict]) -> list[dict]:
    """CHG-1219 (E1-c): runs before the latest destination-block notice do not count.

    Only when the gate passes now (the caller checked), a finished T7 run would
    hold the request and the issue carries the blocked label: then one read of
    the issue's comments. Otherwise no call and the runs are unchanged."""
    labels = {x.get("name") for x in (issue or {}).get("labels") or [] if isinstance(x, dict)}
    if (request_destination.LABEL_BLOCKED not in labels
            or not any(row.get("status") == "completed"
                       and row.get("conclusion") in ("success", "failure") for row in matches)):
        return matches
    comments = chain_lots.api_list(f"issues/{request[4:]}/comments")
    print("API_CALLS:T7_DESTINATION_RELEASE:1", file=sys.stderr)
    released = request_destination.released_after(comments, request)
    if not released:
        return matches
    return [row for row in matches if str(row.get("created_at") or "") > released]


def recorded_matches(request: str, folder: Path, root: Path, matches: list[dict]) -> list[dict]:
    """CHG-1225 (E2-e): the T7 run that only wrote the destination draft does not
    count once destination.json is on main. No file (every request of the
    sandbox): unchanged, and nothing is read."""
    record = folder / request_destination.destinations.REQUEST_FILE
    if not matches or not record.is_file():
        return matches
    done = subprocess.run(["git", "-C", str(root), "log", "-1", "--first-parent", "--format=%ct", "--",
                           record.relative_to(root).as_posix()], capture_output=True, text=True, timeout=60)
    if done.returncode or not done.stdout.strip().isdigit():
        raise ValueError("R1_T7_DESTINATION_COMMIT_UNKNOWN")
    since = datetime.fromtimestamp(int(done.stdout), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [row for row in matches if str(row.get("created_at") or "") > since]


def select(*, root: Path = ROOT) -> str | None:
    request_root = storage_path("requests_root", root=root)
    if not request_root.is_dir():
        return None
    runs = _t7_history()
    prs = chain_lots.api_list("pulls?state=open")
    if not isinstance(prs, list):
        raise ValueError("R1_T7_PRS_INCOMPLETE")
    unrecorded = None
    for request_file in sorted(request_root.glob("req-*/request.md")):
        folder = request_file.parent
        request = folder.name
        if (not REQUEST.fullmatch(request) or folder.is_symlink()
                or request_file.is_symlink()):
            raise ValueError("R1_T7_REQUEST_PATH_INVALID")
        if (folder / "analysis.json").exists() or (folder / "state.json").exists():
            continue
        # CHG-1219 (E1-c): keep the issue request_state reads anyway, so the
        # destination gate costs no extra call.
        seen = {}
        def recording(path, _number=request[4:]):
            value = chain_lots.api(path)
            if path == "issues/" + _number:
                seen["issue"] = value
            return value
        if request_state(request, recording, root=root) != OPEN:
            continue
        # CHG-1224: the label's author is read only for a destination that is on.
        hold = request_destination.admission_code(
            request, seen.get("issue"), root=root,
            events=lambda number: chain_lots.api_list(f"issues/{number}/events"),
            permission=lambda login: chain_lots.api(f"collaborators/{login}/permission"))
        if hold == request_destination.PENDING:
            # CHG-1225: T7 writes its destination draft, once and only when no
            # other request waits for admission (it never delays one).
            prefix = f"{request_destination.DRAFT_PREFIX}{request}-"
            if not any(str((pr.get("head") or {}).get("ref") or "").startswith(prefix)
                       for pr in prs if isinstance(pr, dict)):
                unrecorded = unrecorded or request_file.relative_to(root).as_posix()
            continue
        if hold is not None:
            # A blocked destination is never dispatched; the owner removes the label.
            print(f"T7_DESTINATION_HOLD:{request}:{hold}", file=sys.stderr)
            continue
        metadata = folder / "request_meta.json"
        if metadata.is_symlink() or not metadata.is_file():
            raise ValueError("R1_T7_REQUEST_META_MISSING")
        info = json.loads(metadata.read_text(encoding="utf-8"))
        if info.get("issue") != int(request[4:]):
            raise ValueError("R1_T7_REQUEST_META_INVALID")
        source = original_request_merge(request, root)
        if not isinstance(source, str) or not SHA.fullmatch(source):
            raise ValueError("R1_T7_SOURCE_UNTRUSTED")
        # A candidate PR is already durable work; do not regenerate it.
        pending = generated_pr_touching(prs, request_file.parent.relative_to(root).as_posix())
        if pending is not None:
            continue
        resume = decision_resume(root, request, request_file, runs)
        if resume == "RESUME":
            return request_file.relative_to(root).as_posix()
        if resume == "WAIT":
            continue
        pending = False
        matches = [row for row in runs if
                   (row.get("display_title") in ("T7 " + request, "T7 " + source)
                    or (row.get("head_sha") == source and
                        row.get("event") == "push"))]
        matches = released_matches(request, seen.get("issue"), matches)
        matches = recorded_matches(request, folder, root, matches)
        failures = [row for row in matches if row.get("status") == "completed"
                    and row.get("conclusion") == "failure"]
        # A failed T7 is retried only when trusted main changed the route's own
        # code after the latest failure (the defect may be fixed), and never
        # more than MAX_T7_FAILURES times. Unchanged route: stays stopped.
        retry = (bool(failures) and len(failures) < MAX_T7_FAILURES
                 and not any(row.get("status") == "completed" and row.get("conclusion") == "success"
                             for row in matches)
                 and route_changed_since(root, latest(failures)))
        for row in matches:
            if retry and row.get("status") == "completed" and row.get("conclusion") == "failure":
                continue
            if row.get("status") in ("queued", "in_progress", "waiting", "pending"):
                pending = True
                break
            if (row.get("status") == "completed"
                    and row.get("conclusion") in ("success", "failure")):
                # A successful T7 with no analysis merged is a governance
                # boundary, not permission to publish another candidate.
                pending = True
                break
            if (row.get("status") != "completed"
                    or row.get("conclusion") not in ("cancelled", "skipped")):
                raise ValueError("R1_T7_HISTORY_STATUS_UNKNOWN")
        if not pending:
            return request_file.relative_to(root).as_posix()
    return unrecorded


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--filter-admitted", type=Path)
    mode.add_argument("--duplicate-push", type=Path)
    args = parser.parse_args()
    if args.filter_admitted is not None or args.duplicate_push is not None:
        try:
            notices = (filter_admitted(args.filter_admitted) if args.filter_admitted is not None
                       else duplicate_push(args.duplicate_push))
        except Exception as exc:  # noqa: BLE001 - see the two outcomes below
            if args.filter_admitted is not None:
                # The check never blocks an admission: on doubt T7 behaves as
                # before this change (the listing is left untouched).
                print("T7_ADMITTED_CHECK_SKIPPED:" + str(exc))
                return
            raise SystemExit("T7_ADMITTED_CHECK_BLOCKED:" + str(exc)) from exc
        if notices is None:
            raise SystemExit("T7_PUSH_REJECTED_NOT_DUPLICATE")
        for line in notices:
            print(line)
        return
    try:
        selected = select()
    except (ValueError, KeyError, OSError, chain_lots.ChainBlocked) as exc:
        raise SystemExit("R1_T7_SWEEP_BLOCKED:" + str(exc)) from exc
    args.out.write_text(selected + "\n" if selected else "", encoding="utf-8")
    print("R1_T7_RESUME_SELECTED" if selected else "R1_T7_NO_UNADMITTED_REQUEST")


if __name__ == "__main__":
    main()
