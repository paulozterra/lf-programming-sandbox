"""Central, fail-closed lifecycle decision for request-bound automation.

Synthetic or legacy identifiers must be deliberately enrolled in a versioned
allowlist. Closed GitHub issues are never active, independently of state_reason.
"""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import base64
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import re

from pilot.orchestrator.request_finalize import (
    verified_chain_complete, current_view, read_state, terminal_outcome,
    terminal_intent, legacy_complete, request_path, FinalizationError,
    DECIDED, SUCCESS_STAGES, MainView, decode, validate_shared_registry,
)
from pilot.config.project_config import ProjectConfigError, storage, storage_path, template_path_pattern, repo_storage

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
REQUEST = re.compile(r"req-([1-9][0-9]*)\Z")
ALLOWLIST = ROOT / "pilot/orchestrator/request_lifecycle_allowlist.json"
OPEN = "OPEN"
SUSPENDING = "SUSPENDING"
SUSPENDED = "SUSPENDED"
CONTROL_PATH = "pilot/orchestrator/request_lifecycle_control.json"
CONTROL_SCHEMA = "LF_REQUEST_LIFECYCLE_CONTROL_V1"
CONTROL_STATES = {SUSPENDING, SUSPENDED, "ACTIVE"}
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
CLOSED_FINALIZED = "CLOSED_FINALIZED"
CLOSED_CANCELLED = "CLOSED_CANCELLED"
CLOSED_FAILED = "CLOSED_FAILED"
CODE = "REQUEST_STATE_UNRESOLVED"


# M3.2: closed set of internal causes for REQUEST_STATE_UNRESOLVED. The
# public code (str(exc)) is unchanged; the cause is an attribute that edges
# print as "REQUEST_STATE_UNRESOLVED:<CAUSE>". Never a body, token or issue data.
GITHUB_RATE_LIMIT = "GITHUB_RATE_LIMIT"
GITHUB_SECONDARY_LIMIT = "GITHUB_SECONDARY_LIMIT"
GITHUB_5XX = "GITHUB_5XX"
GITHUB_TIMEOUT = "GITHUB_TIMEOUT"
GITHUB_NOT_FOUND = "GITHUB_NOT_FOUND"
GITHUB_AUTH = "GITHUB_AUTH"
STATE_CHANGED = "STATE_CHANGED"
INVALID_RESPONSE = "INVALID_RESPONSE"
OTHER = "OTHER"
CAUSES = frozenset({GITHUB_RATE_LIMIT, GITHUB_SECONDARY_LIMIT, GITHUB_5XX,
                    GITHUB_TIMEOUT, GITHUB_NOT_FOUND, GITHUB_AUTH, STATE_CHANGED,
                    INVALID_RESPONSE, OTHER})


class RequestStateError(ValueError):
    """Machine-readable state failure; must not authorize side effects."""

    def __init__(self, *args, cause: str | None = None):
        super().__init__(*args)
        self._cause = cause if cause in CAUSES else None

    @property
    def cause(self) -> str:
        """Typed cause, conservatively (M3.2/R1 M3):
        1. its own explicit cause;
        2. else the first typed cause along explicit ``raise ... from`` links
           (``__cause__``), which is how every fail-closed rewrap here chains;
        3. else, only when the context is not suppressed and there is no
           explicit link, the explicit cause of the exception being handled
           at raise time (one level; never a context of a context);
        4. else OTHER."""
        if self._cause:
            return self._cause
        found = _explicit_cause(self.__cause__)
        if found:
            return found
        if self.__cause__ is None and not self.__suppress_context__:
            context = self.__context__
            if isinstance(context, RequestStateError):
                found = context._cause or _explicit_cause(context.__cause__)
                if found:
                    return found
        return OTHER


def _explicit_cause(start) -> str | None:
    seen = set()
    current = start
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, RequestStateError) and current._cause:
            return current._cause
        current = current.__cause__
    return None


def describe(exc: BaseException) -> str:
    """Public, sanitized line for logs: fixed codes only."""
    if isinstance(exc, RequestStateError):
        code = str(exc)
        if code == CODE:
            return f"{CODE}:{exc.cause}"
        if re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", code):
            return code
    return f"{CODE}:{OTHER}"


def unresolved(cause: str | None = None):
    raise RequestStateError(CODE, cause=cause)


def _synthetic_lists(allowlist: Path) -> tuple[list, list]:
    """(enrolled, retired) non-issue requests; both validated, disjoint.

    CHG-0877: a plan without an issue is live only while it is enrolled in
    ``allowed_non_issue_requests``. The owner retires it by moving it, with a
    CHG, to ``retired_non_issue_requests``: from then on it resolves as
    CLOSED_CANCELLED and every stage treats it as a closed request."""
    try:
        if allowlist.is_symlink() or not allowlist.is_file():
            unresolved()
        data = json.loads(allowlist.read_text(encoding="utf-8"))
        lists = (data["allowed_non_issue_requests"],
                 data.get("retired_non_issue_requests", []))
        for values in lists:
            if (not isinstance(values, list) or len(values) != len(set(values))
                    or not all(isinstance(v, str) and re.fullmatch(
                        r"[a-z][a-z0-9_-]{0,63}", v) and not REQUEST.fullmatch(v)
                        for v in values)):
                unresolved()
        if set(lists[0]) & set(lists[1]):
            unresolved()
        return lists
    except (OSError, ValueError, TypeError, KeyError):
        unresolved()


def _synthetic_allowed(request: str, allowlist: Path) -> bool:
    return request in _synthetic_lists(allowlist)[0]


def _synthetic_retired(request: str, allowlist: Path) -> bool:
    return request in _synthetic_lists(allowlist)[1]


def _finalized(request: str, root: Path) -> bool:
    """Use the canonical finalization proof, never a second implementation."""
    folder = storage_path("requests_root", request, root=root)
    return verified_chain_complete(folder, root=root)



def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            unresolved()
        result[key] = value
    return result


def parse_control(raw: bytes) -> dict:
    """Strict, versioned authorization ledger. No implicit reset by deletion."""
    try:
        if not isinstance(raw, bytes) or not 0 < len(raw) <= 65536:
            unresolved()
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_strict_object)
        if (not isinstance(value, dict) or set(value) != {"schema_version", "requests"}
                or value["schema_version"] != CONTROL_SCHEMA
                or not isinstance(value["requests"], dict)):
            unresolved()
        for slug, entry in value["requests"].items():
            if (not REQUEST.fullmatch(slug) or not isinstance(entry, dict)
                    or set(entry) != {"state", "authorization_pr"}
                    or entry["state"] not in CONTROL_STATES
                    or type(entry["authorization_pr"]) is not int
                    or entry["authorization_pr"] <= 0):
                unresolved()
        return value["requests"]
    except (ValueError, TypeError, KeyError, UnicodeError):
        unresolved()


def read_control(api, revision="main") -> dict:
    """Read current trusted main via GitHub, not a possibly stale job checkout."""
    if revision != "main" and (not isinstance(revision, str) or not SHA40.fullmatch(revision)):
        unresolved()
    try:
        item = api(f"contents/{CONTROL_PATH}?ref={revision}")
        if (not isinstance(item, dict) or item.get("type") != "file"
                or item.get("encoding") != "base64"
                or type(item.get("size")) is not int or not 0 < item["size"] <= 65536
                or not isinstance(item.get("content"), str)):
            unresolved()
        raw = base64.b64decode("".join(item["content"].splitlines()), validate=True)
        if len(raw) != item["size"]:
            unresolved()
        return parse_control(raw)
    except Exception as exc:
        raise RequestStateError(CODE) from exc


def control_state(request: str, api) -> str:
    """An enrolled request needs a real merged PR and an exact historical entry."""
    entries = read_control(api)
    entry = entries.get(request)
    if entry is None:
        return OPEN
    try:
        number = entry["authorization_pr"]
        pr = api(f"pulls/{number}")
        merge = pr.get("merge_commit_sha")
        base, head = pr.get("base", {}), pr.get("head", {})
        repo = base.get("repo", {}).get("full_name")
        if (pr.get("number") != number or pr.get("merged") is not True
                or base.get("ref") != "main" or not repo
                or head.get("repo", {}).get("full_name") != repo
                or not isinstance(merge, str) or not SHA40.fullmatch(merge)):
            unresolved()
        if read_control(api, merge).get(request) != entry:
            unresolved()
        # The merge commit binds the approved head and the exact predecessor.
        commit = api(f"commits/{merge}")
        parents = commit.get("parents", [])
        if (commit.get("sha") != merge or len(parents) != 2
                or any(not SHA40.fullmatch(p.get("sha", "")) for p in parents)
                or head.get("sha") != parents[1]["sha"]):
            unresolved()
        if (commit.get("commit", {}).get("message", "").splitlines()[:1]
                != [route_identity.MERGE_SUBJECT_TEMPLATE.format(number=number)]):
            unresolved()
        previous = read_control(api, parents[0]["sha"])
        historical = read_control(api, merge)
        if validate_control_transition(previous, historical, number) != request:
            unresolved()
        verify_owner_transition(api, pr, request,
                                previous.get(request, {}).get("state", "ACTIVE"),
                                entry["state"])
        if read_control(api).get(request) != entry:
            unresolved()
        return OPEN if entry["state"] == "ACTIVE" else entry["state"]
    except Exception as exc:
        raise RequestStateError(CODE) from exc


def verify_owner_label(api, number: int, owner: str, *, cutoff=None, events=None) -> None:
    """Live label admission or an independently bounded historical observation."""
    latest = None
    try:
        if cutoff is not None:
            rows = events if events is not None else _paged(api, f"issues/{number}/events")
            eligible = []
            for row in rows:
                if (row.get("event") in ("labeled", "unlabeled")
                        and (row.get("label") or {}).get("name") == "ready-to-merge"):
                    stamp = _stamp(row.get("created_at"))
                    if stamp > cutoff:
                        continue
                    # A same-second label is ambiguous without finer ordering.
                    if stamp == cutoff:
                        unresolved()
                    eligible.append((stamp, row["id"], row))
            latest = max(eligible, default=(None, None, None))[-1]
        else:
            for page in range(1, 11):
                rows = api(f"issues/{number}/events?per_page=100&page={page}")
                if not isinstance(rows, list) or len(rows) > 100:
                    unresolved()
                for row in rows:
                    if not isinstance(row, dict):
                        unresolved()
                    if (row.get("event") in ("labeled", "unlabeled")
                            and (row.get("label") or {}).get("name") == "ready-to-merge"):
                        latest = row
                if len(rows) < 100:
                    break
            else:
                unresolved()
        if (latest is None or latest.get("event") != "labeled"
                or (latest.get("actor") or {}).get("login") != owner):
            unresolved()
    except Exception as exc:
        raise RequestStateError(CODE) from exc


def _stamp(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        unresolved()
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        unresolved()


def _paged(api, path, field=None):
    """Bounded complete collection, no authorization on truncation or duplicate IDs."""
    rows, seen = [], set()
    for page in range(1, 11):
        data = api(path + ("&" if "?" in path else "?") + f"per_page=100&page={page}")
        total = data.get("total_count") if field and isinstance(data, dict) else None
        batch = data.get(field) if field and isinstance(data, dict) else data
        if not isinstance(batch, list) or len(batch) > 100:
            unresolved()
        for row in batch:
            if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] in seen:
                unresolved()
            seen.add(row["id"])
            rows.append(row)
        if len(batch) < 100:
            if field and (type(total) is not int or total != len(rows)):
                unresolved()
            return rows
    unresolved()


def transition_marker(request, old, new, head):
    marker = f"LF_LIFECYCLE_AUTHORIZE {request} {old}->{new} {head}"
    if new == SUSPENDED:
        marker += "\nDRAIN_CONFIRMED: external examiner sessions drained; no legacy replays authorized"
    return marker


def verify_owner_transition(api, pr, request, old, new, *, historical=False):
    """A ready label alone cannot authorize a different HEAD or transition.
    An owner COMMENT review is permitted even on their own PR; no fake approval.
    """
    try:
        number = pr["number"]
        head = pr["head"]["sha"]
        repo = pr["base"]["repo"]["full_name"]
        if (not SHA40.fullmatch(head) or not isinstance(repo, str)
                or pr["base"]["ref"] != "main" or pr["head"]["repo"]["full_name"] != repo):
            unresolved()
        owner = repo.split("/")[0]
        cutoff = _stamp(pr["merged_at"]) if pr.get("merged") else datetime.now(timezone.utc)
        if historical and pr.get("merged") is not True:
            unresolved()
        events = _paged(api, f"issues/{number}/events") if historical else None
        verify_owner_label(api, number, owner, cutoff=cutoff if historical else None, events=events)
        marker = transition_marker(request, old, new, head)
        reviews = _paged(api, f"pulls/{number}/reviews")
        def authorized_at_cutoff(row):
            if ((row.get("user") or {}).get("login") != owner
                    or row.get("commit_id") != head or row.get("body", "").strip() != marker):
                return False
            stamp = _stamp(row.get("submitted_at"))
            if not historical:
                return row.get("state") in ("COMMENTED", "APPROVED") and stamp <= cutoff
            if stamp >= cutoff:
                return False
            if row.get("state") in ("COMMENTED", "APPROVED"):
                return True
            # A later dismissal of an APPROVED review does not rewrite its
            # prior authorization. Require the exact dismissal event and
            # original state; never infer an approval from DISMISSED alone.
            if row.get("state") == "DISMISSED":
                dismissed = [event for event in events if event.get("event") == "review_dismissed"
                             and (event.get("dismissed_review") or {}).get("review_id") == row["id"]]
                return (len(dismissed) == 1
                        and (dismissed[0]["dismissed_review"].get("state") or "").lower() in ("approved", "commented")
                        and _stamp(dismissed[0].get("created_at")) > cutoff)
            return False
        matches = [row for row in reviews if authorized_at_cutoff(row)]
        if not matches:
            unresolved()
    except Exception as exc:
        raise RequestStateError(CODE) from exc


# Only jobs that can change a request, including upstream dispatchers.
DRAIN_WORKFLOWS = frozenset({
    "worker-native.yml", "worker-native-trigger.yml", "worker-pilot.yml",
    "exam-rehearsal.yml", "native-verified-integration.yml", "chain-lots.yml",
    "pg37-evidence.yml", "auto-integrate.yml", "sandbox-train.yml",
    "train-handoff.yml", "request-intake.yml", "request-finalize.yml",
    "request-failure-watchdog.yml", "t7-request.yml", "r1-reconcile.yml",
})


def verify_drain(api, request, previous, *, current_train_id=None):
    """SUSPENDED is a second transition, never inferred from the first label.
    Conservatively drain ambiguous/old route jobs, plus examiner reservations.
    The owner review separately attests external examiner sessions are drained.
    No cancellation, rerun or other write is performed here.
    """
    try:
        if previous.get("state") != SUSPENDING or control_state(request, api) != SUSPENDING:
            unresolved()
        prior = api(f"pulls/{previous['authorization_pr']}")
        cutoff = _stamp(prior["merged_at"])
        merge = prior.get("merge_commit_sha")
        if not isinstance(merge, str) or not SHA40.fullmatch(merge):
            unresolved()
        for status in ("queued", "in_progress", "waiting", "pending", "requested", "action_required"):
            for run in _paged(api, f"actions/runs?status={status}", "workflow_runs"):
                path = run.get("path", "")
                if not isinstance(path, str) or not path:
                    unresolved()
                workflow = path.split("@", 1)[0].rsplit("/", 1)[-1]
                if workflow not in DRAIN_WORKFLOWS:
                    continue
                # The serial Train performing this exact transition is not a
                # competing request executor. Never exempt another run.
                if (workflow == "sandbox-train.yml" and run["id"] == current_train_id
                        and run.get("status") == "in_progress" and run.get("run_attempt") == 1):
                    continue
                # New trusted-main first attempts see SUSPENDING. Older runs,
                # replays and ambiguous branch snapshots must drain first.
                if (_stamp(run.get("created_at")) <= cutoff
                        or run.get("run_attempt") != 1 or run.get("head_branch") != "main"):
                    raise RequestStateError("REQUEST_DRAIN_PENDING")
                sha = run.get("head_sha")
                if not isinstance(sha, str) or not SHA40.fullmatch(sha):
                    unresolved()
                relation = api(f"compare/{merge}...{sha}")
                if (relation.get("status") not in ("ahead", "identical")
                        or (relation.get("base_commit") or {}).get("sha") != merge
                        or (relation.get("merge_base_commit") or {}).get("sha") != merge):
                    raise RequestStateError("REQUEST_DRAIN_PENDING")
        for issue in _paged(api, "issues?state=open&labels=examiner-working"):
            body = issue.get("body")
            if not isinstance(body, str):
                unresolved()
            slugs = set(re.findall(r"(?m)^- Pedido: `(req-[1-9][0-9]*)`\s*$", body))
            if len(slugs) != 1:
                unresolved()
            if request in slugs:
                raise RequestStateError("REQUEST_DRAIN_PENDING")
        if read_control(api).get(request) != previous:
            unresolved()
    except RequestStateError:
        raise
    except Exception as exc:
        raise RequestStateError(CODE) from exc


def validate_control_transition(previous: dict, current: dict, number: int) -> str:
    """The Train must use this before integrating any subsequent policy PR.
    SUSPENDING denies admission while old jobs drain; only then may the owner
    authorize SUSPENDED. ACTIVE is explicit and never implied by deletion.
    """
    if (type(number) is not int or number <= 0
            or any(slug not in current for slug in previous)):
        unresolved()
    changed = [slug for slug, entry in current.items() if previous.get(slug) != entry]
    if len(changed) != 1:
        unresolved()
    slug = changed[0]
    old = previous.get(slug, {}).get("state", "ACTIVE")
    new = current[slug]
    permitted = {"ACTIVE": SUSPENDING, SUSPENDING: SUSPENDED, SUSPENDED: "ACTIVE"}
    if new["state"] != permitted.get(old) or new["authorization_pr"] != number:
        unresolved()
    return slug


def inactive_reason(state: str) -> str:
    if state in (SUSPENDING, SUSPENDED):
        return "REQUEST_SUSPENDED"
    if state in (CLOSED_FINALIZED, CLOSED_CANCELLED, CLOSED_FAILED):
        return "REQUEST_CLOSED"
    unresolved()


def _issue(request, api):
    number = int(REQUEST.fullmatch(request).group(1))
    try:
        item = api("issues/" + str(number))
    except Exception as exc:
        raise RequestStateError(CODE) from exc
    if (not isinstance(item, dict) or type(item.get("number")) is not int
            or item["number"] != number or item.get("pull_request")
            or item.get("state") not in ("open", "closed")):
        unresolved()
    return item


def _terminal_provenance(request, state, view, api):
    """A failure/cancellation record must be the exact owner-reviewed Train merge."""
    proof = state["terminal"]
    number = proof["authorization_pr"]
    pr = api(f"pulls/{number}")
    merge = pr.get("merge_commit_sha")
    if (pr.get("number") != number or pr.get("merged") is not True
            or not isinstance(merge, str) or not SHA40.fullmatch(merge)
            or pr.get("base", {}).get("ref") != "main"
            or pr.get("head", {}).get("ref") !=
                f"lf/chain-terminal/{request}-{proof['base_sha'][:12]}"):
        unresolved()
    commit = api(f"commits/{merge}")
    parents = commit.get("parents", [])
    if (commit.get("sha") != merge or len(parents) != 2
            or parents[0].get("sha") != proof["base_sha"]
            or parents[1].get("sha") != pr.get("head", {}).get("sha")
            or commit.get("commit", {}).get("message", "").splitlines()[:1]
                != [route_identity.MERGE_SUBJECT_TEMPLATE.format(number=number)]):
        unresolved()
    if merge != view.revision:
        comparison = api(f"compare/{merge}...{view.revision}")
        if (comparison.get("behind_by") != 0
                or comparison.get("merge_base_commit", {}).get("sha") != merge):
            unresolved()
    path = request_path(request) + "/state.json"
    if (view.at(merge).read(path) != view.read(path)
            or view.at(parents[1]["sha"]).read(path) != view.read(path)):
        unresolved()
    old = read_state(view.at(proof["base_sha"]), request)
    verify_owner_transition(api, pr, request, old["stage"], state["stage"], historical=True)


def _terminal_classification(request, issue, api, root, *, view=None):
    view = view if view is not None else current_view(api, root)
    state = read_state(view, request)
    if issue["state"] == "closed" and "terminal" not in state and state.get("stage") not in DECIDED:
        return CLOSED_FINALIZED if legacy_complete(view, request) else CLOSED_CANCELLED
    try:
        outcome = terminal_outcome(view, request, state)
    except FinalizationError:
        # Historical success declarations without a proof never authorized
        # work, and D22 classified already-closed unproven issues as cancelled.
        if (issue["state"] == "closed" and state.get("stage") in SUCCESS_STAGES
                and "terminal" not in state):
            outcome = None
        else:
            raise
    if outcome is not None:
        if outcome["stage"] in DECIDED:
            _terminal_provenance(request, state, view, api)
        return {"FAILED_FINAL": CLOSED_FAILED,
                "CANCELLED_FINAL": CLOSED_CANCELLED,
                "CHAIN_COMPLETE_VERIFIED": CLOSED_FINALIZED}[outcome["stage"]]
    if terminal_intent(state) and issue["state"] == "open":
        unresolved()
    if issue["state"] == "open" and (state or legacy_complete(view, request)):
        # Legacy reports may be incomplete. Preserve historical closures,
        # but an actually open, never-closed request must be able to finish
        # its report before new T9 completion. No retroactive rewrite.
        events = _paged(api, f"issues/{issue['number']}/events")
        if any(row.get("event") == "closed" for row in events):
            return CLOSED_FINALIZED if legacy_complete(view, request) else CLOSED_CANCELLED
    return CLOSED_CANCELLED if issue["state"] == "closed" else OPEN


def request_state(request: str, api, *, root: Path = ROOT,
                  allowlist: Path | None = None) -> str:
    """Resolve issue, D22 control, and terminal authority from trusted main."""
    if not isinstance(request, str):
        unresolved()
    match = REQUEST.fullmatch(request)
    if match is None:
        if _synthetic_allowed(request, allowlist or ALLOWLIST):
            return OPEN
        if _synthetic_retired(request, allowlist or ALLOWLIST):
            return CLOSED_CANCELLED
        unresolved()
    try:
        view = current_view(api, root)
        issue = _issue(request, api)
        control = control_state(request, api) if issue["state"] == "open" else None
        result = (control if control not in (None, OPEN)
                  else _terminal_classification(request, issue, api, root, view=view))
        _revalidate_observations(request, api, root, view, issue, control)
        return result
    except Exception as exc:
        raise RequestStateError(CODE) from exc


def _revalidate_observations(request, api, root, view, issue, control):
    """Bracket the live D22 and issue reads with the same immutable main SHA.

    Reject observable changes within a decision. GitHub has no atomic
    read/modify transaction across refs, issues and labels: a change after
    the final observation and before the caller's effect remains possible.
    """
    if current_view(api, root).revision != view.revision:
        unresolved(STATE_CHANGED)
    if control is not None:
        latest = control_state(request, api)
        if latest != control:
            unresolved(STATE_CHANGED)
    if issue_observation(_issue(request, api)) != issue_observation(issue):
        unresolved(STATE_CHANGED)
    if current_view(api, root).revision != view.revision:
        unresolved(STATE_CHANGED)


def issue_observation(item: dict) -> tuple:
    """CHG-0809: the issue fields a lifecycle decision reads or that change
    with a real state change (state, closure, labels, lock, text, author).

    The comment counter, updated_at and reactions change with any harmless
    comment, for example a route notice posted on the request while the Train
    was deciding (#1105, Train run 47457418038, 00:54:03Z). Comparing the
    whole object made such a comment a false REQUEST_STATE_UNRESOLVED.
    """
    labels = sorted(str((label or {}).get("name")) for label in item.get("labels") or []
                    if isinstance(label, dict))
    return (item.get("number"), item.get("state"), item.get("state_reason"),
            item.get("closed_at"), item.get("locked"), item.get("title"),
            item.get("body"), (item.get("user") or {}).get("login"),
            bool(item.get("pull_request")), tuple(labels))


def require_open(request: str, api, *, root: Path = ROOT) -> None:
    state = request_state(request, api, root=root)
    if state != OPEN:
        raise RequestStateError(inactive_reason(state))


def require_administrative_close(row, api, *, root: Path = ROOT, closed=False):
    """T9-only permission; never grants functional admission."""
    try:
        request = row["slug"]
        if (not isinstance(request, str) or not REQUEST.fullmatch(request)
                or type(row["issue"]) is not int or row["issue"] != int(request[4:])):
            unresolved()
        view = current_view(api, root)
        issue = _issue(request, api)
        if issue["state"] != ("closed" if closed else "open"):
            unresolved()
        control = control_state(request, api)
        if control != OPEN:
            raise RequestStateError("REQUEST_SUSPENDED")
        if view.revision != row["revision"]:
            unresolved()
        validate_shared_registry(view)
        state = read_state(view, request)
        outcome = terminal_outcome(view, request, state)
        meta = decode(view.read(request_path(request) + "/request_meta.json"))
        if (not isinstance(meta, dict) or meta.get("issue") != row["issue"]
                or outcome is None or outcome["stage"] != row["stage"]
                or outcome["fingerprint"] != row["fingerprint"]):
            unresolved()
        if outcome["stage"] in DECIDED:
            _terminal_provenance(request, state, view, api)
        _revalidate_observations(request, api, root, view, issue, control)
        return True
    except RequestStateError:
        raise
    except Exception as exc:
        raise RequestStateError(CODE) from exc


def require_finalized_audit(request: str, api, *, root: Path = ROOT) -> None:
    """Historical audit only: a closed proof never overrides suspension."""
    if not isinstance(request, str) or not REQUEST.fullmatch(request):
        unresolved()
    issue = _issue(request, api)
    if issue["state"] != "closed":
        if control_state(request, api) != OPEN:
            raise RequestStateError("REQUEST_SUSPENDED")
        raise RequestStateError("AUDIT_REQUEST_NOT_FINALIZED")
    try:
        state = _terminal_classification(request, issue, api, root)
    except Exception as exc:
        raise RequestStateError(CODE) from exc
    if state != CLOSED_FINALIZED:
        raise RequestStateError("AUDIT_REQUEST_NOT_FINALIZED")
    if control_state(request, api) != OPEN:
        raise RequestStateError("REQUEST_SUSPENDED")


def request_for_task(task: str, *, root: Path = ROOT, registered: bool = True) -> str:
    """Resolve a task against unique, trusted main chain plans; never proposal data.

    Both historical and per-request plans are supported. Duplicate copies for
    the same request must match byte-for-byte. Zero or multiple owners deny.
    An owner successor (lot_recovery.json) and, CHG-0984, a registration
    variant (lot_recovery.variant_original) resolve to their lot's request.
    """
    if not isinstance(task, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", task):
        unresolved()
    registration = storage_path("registrations_root", task + ".json", root=root)
    if registration.is_symlink() or (registered and not registration.is_file()):
        unresolved()
    from pilot.orchestrator.lot_recovery import for_successor, variant_original
    sources: dict[str, Path] = {}
    try:
        folders = [
            (p.stem, p) for p in sorted((storage_path("chain_plans_root", root=root)).glob("*.json"))
        ] + [
            (p.parent.name, p) for p in sorted((storage_path("requests_root", root=root)).glob("*/chain_plan.json"))
        ]
        for request, path in folders:
            if (path.is_symlink() or path.parent.is_symlink()
                    or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", request)):
                unresolved()
            if request in sources:
                if sources[request].read_bytes() != path.read_bytes():
                    unresolved()
                continue
            sources[request] = path
        continuation = for_successor(root, task)
        owners = []
        for request, path in sources.items():
            obj = json.loads(path.read_text(encoding="utf-8"))
            bindings = obj["bindings"]
            if (not isinstance(obj, dict) or obj.get("request_id") != request
                    or not isinstance(bindings, list)):
                unresolved()
            # CHG-0984: a registration variant is bound by its lot's task, with
            # the guarantee of lot_recovery.variant_original (CHG-0982).
            bound_task = (continuation["original_task"] if continuation and
                          continuation["request_id"] == request else
                          task if continuation else variant_original(root, request, task) or task)
            hits = [entry for entry in bindings if isinstance(entry, dict)
                    and entry.get("task_name") == bound_task]
            if continuation and hits:
                if (request != continuation["request_id"] or
                        hits[0].get("lot_id") != continuation["lot_id"]):
                    unresolved()
            if len(hits) > 1:
                unresolved()
            if hits:
                entry = hits[0]
                if (not isinstance(entry.get("lot_id"), str)
                        or not isinstance(entry.get("template_path"), str)
                        or not entry["template_path"].startswith(repo_storage()["requests_root"] + "/" + request + "/")):
                    unresolved()
                owners.append(request)
        if len(owners) != 1:
            unresolved()
        return owners[0]
    except ProjectConfigError:
        raise
    except (OSError, ValueError, TypeError, KeyError, UnicodeError) as exc:
        raise RequestStateError(CODE) from exc


# M3.1 (R1): bounded retry for GitHub READS only.
# - GITHUB_READ_MAX_RETRIES retries per read; each gh call gets at most
#   GITHUB_READ_TIMEOUT_SECONDS, reduced to what is left of the check deadline.
# - At most GITHUB_READ_CALL_WAIT_SECONDS of sleep per read.
# - Every D22 check (request_state and the other check entry points) has a
#   monotonic deadline of GITHUB_READ_CHECK_DEADLINE_SECONDS covering ALL its
#   reads, successful or not, so it fits the 5-minute trigger job.
# - GITHUB_READ_PROCESS_BUDGET_SECONDS of retry time (sleeps + failed attempts)
#   per process: extra protection for long sweeps only. It is supplementary:
#   it caps the accumulated recovery (waits plus failed attempts), not the
#   whole duration of the process, which may still run up to one call timeout
#   past it; the per-check deadline is the primary bound.
# A mandatory wait (Retry-After, rate-limit reset, secondary minimum) that does
# not fit is never truncated: the read fails closed with its typed cause.
GITHUB_READ_MAX_RETRIES = 4
GITHUB_READ_TIMEOUT_SECONDS = 30
GITHUB_READ_CALL_WAIT_SECONDS = 75.0
GITHUB_READ_CHECK_DEADLINE_SECONDS = 150.0
GITHUB_READ_PROCESS_BUDGET_SECONDS = 300.0
GITHUB_SECONDARY_MIN_WAIT_SECONDS = 60.0
GITHUB_READ_MIN_CALL_SECONDS = 1.0
_NETWORK_ERRORS = re.compile(
    r"(?i)(timeout|timed out|connection reset|connection refused|broken pipe|"
    r"unexpected eof|\bEOF\b|no such host|could not resolve|temporary failure|"
    r"dial tcp|tls handshake|network is unreachable)")


class _GitHubIO:
    """Injectable process, sleep, clocks and jitter (tests never wait), plus
    process state: retry budget, active rate-limit block and the deadline of
    the D22 check in progress."""
    run = None
    sleep = None
    clock = None          # wall clock, only to read X-RateLimit-Reset (epoch)
    monotonic = None      # deadlines and blocks
    random = None
    budget_used = 0.0
    ratelimit_remaining = None
    blocked_until = None  # monotonic instant before which no request is sent
    blocked_cause = None
    deadline = None       # monotonic deadline of the current D22 check


def _io_defaults():
    import random
    import subprocess
    import time
    return (_GitHubIO.run or subprocess.run, _GitHubIO.sleep or time.sleep,
            _GitHubIO.clock or time.time, _GitHubIO.monotonic or time.monotonic,
            _GitHubIO.random or random.random)


def bounded_check(function):
    """Give a D22 check one monotonic deadline for all its GitHub reads.
    Nested checks share the outermost deadline."""
    import functools

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        if _GitHubIO.deadline is not None:
            return function(*args, **kwargs)
        monotonic = _io_defaults()[3]
        _GitHubIO.deadline = deadline = monotonic() + GITHUB_READ_CHECK_DEADLINE_SECONDS
        try:
            result = function(*args, **kwargs)
            # Local work after the last read (e.g. git in current_view) may run
            # past the deadline: never return a decision taken out of time.
            if monotonic() >= deadline:
                unresolved(GITHUB_TIMEOUT)
            return result
        finally:
            _GitHubIO.deadline = None
    return wrapper


def ratelimit_remaining():
    """M3.3: last X-RateLimit-Remaining seen by github_issue_api (no extra call)."""
    return _GitHubIO.ratelimit_remaining


def ratelimit_line() -> str:
    value = ratelimit_remaining()
    return "GITHUB_RATELIMIT_REMAINING=" + (str(value) if value is not None else "UNKNOWN")


def _parse_included(stdout: str):
    """(status, headers, body) from `gh api --include` output, or None."""
    match = re.match(r"HTTP/[0-9.]+ ([0-9]{3})[^\n]*\r?\n", stdout or "")
    if match is None:
        return None
    rest = stdout[match.end():]
    empty = re.match(r"\r?\n", rest)          # status line directly followed by the body
    split = None if empty else re.search(r"\r?\n\r?\n", rest)
    if empty:
        head, body = "", rest[empty.end():]
    else:
        head, body = (rest[:split.start()], rest[split.end():]) if split else (rest, "")
    headers = {}
    for line in head.splitlines():
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    return int(match.group(1)), headers, body


def _int_header(headers, name):
    value = headers.get(name)
    return int(value) if isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}", value) else None


def _classify(status, headers, body):
    """(cause, retryable) for a non-2xx response. Only fixed codes leave here."""
    if 500 <= status <= 599:
        return GITHUB_5XX, True
    message = ""
    try:
        decoded = json.loads(body)
        if isinstance(decoded, dict) and isinstance(decoded.get("message"), str):
            message = decoded["message"].lower()
    except ValueError:
        pass
    if status in (403, 429):
        if _int_header(headers, "x-ratelimit-remaining") == 0:
            return GITHUB_RATE_LIMIT, True
        if "secondary rate limit" in message or "retry-after" in headers or status == 429:
            return GITHUB_SECONDARY_LIMIT, True
        if "rate limit" in message:
            return GITHUB_RATE_LIMIT, True
        return GITHUB_AUTH, False          # 403 of permissions: never retried
    if status == 401:
        return GITHUB_AUTH, False
    if status == 404:
        return GITHUB_NOT_FOUND, False
    return OTHER, False


def _retry_after(headers, wall_now):
    """Seconds from a valid Retry-After (delta-seconds or HTTP-date, RFC 9110),
    else None. An HTTP-date in the past is 0; an invalid value is ignored."""
    value = headers.get("retry-after")
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]{1,12}", value):
        return float(int(value))
    from email.utils import parsedate_to_datetime
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when is None or when.tzinfo is None:
        return None
    return max(0.0, when.timestamp() - wall_now)


def _required_wait(cause, headers, retry, wall_now, rand):
    """(seconds, mandatory) to wait before the next attempt, by cause.

    A valid Retry-After on any retryable response (5xx, 429, 403 rate limit)
    is mandatory; with a primary reset too, the larger of both. Otherwise:
    5xx 2/4/8/16 s with up to 25 % jitter; timeout/network the same backoff
    capped at 8 s; primary rate limit until X-RateLimit-Reset (+1 s);
    secondary limit at least 60 s then exponential. Mandatory waits are never
    shortened: if one does not fit, the read fails closed."""
    after = _retry_after(headers, wall_now)
    reset = _int_header(headers, "x-ratelimit-reset")
    primary = (max(0.0, reset - wall_now) + 1.0
               if cause == GITHUB_RATE_LIMIT and reset is not None else None)
    candidates = [v for v in (after, primary) if v is not None]
    if candidates:
        return max(candidates), True
    if cause in (GITHUB_RATE_LIMIT, GITHUB_SECONDARY_LIMIT):
        if cause == GITHUB_SECONDARY_LIMIT:
            return GITHUB_SECONDARY_MIN_WAIT_SECONDS * (2 ** retry), True
    base = float(2 ** (retry + 1))                 # 2, 4, 8, 16 s
    if cause != GITHUB_5XX:
        base = min(base, 8.0)                      # timeout / network / unknown limit
    return base + base * 0.25 * rand(), False


def _fail_read(cause, status):
    """Typed fail-closed exit of a read. An HTTP failure keeps the exception
    shape the previous reader produced (CalledProcessError whose stderr says
    `HTTP <status>`, no body, no token, no path) so existing absence checks
    such as request_finalize._missing (404 -> file absent) are unchanged."""
    if status is None:
        unresolved(cause)
    import subprocess
    raise RequestStateError(CODE, cause=cause) from subprocess.CalledProcessError(
        1, ["gh", "api"], stderr=f"gh: HTTP {status} (HTTP {status})")


def github_issue_api(path: str):
    """Read GitHub state with the trusted job token, never an input-provided token.

    GET only. Retries 5xx, 429, rate-limit 403, subprocess timeouts and gh
    network errors within fixed bounds; never 404, 401, permission 403 or an
    invalid body. Every failure is a typed RequestStateError (fail-closed).
    """
    import os
    import subprocess
    from pilot.github_tokens import read_token
    token = read_token()   # CHG-0739: the route's read-only App token when exposed
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo or not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repo):
        unresolved(GITHUB_AUTH)
    run, sleep, clock, monotonic, rand = _io_defaults()
    waited = 0.0
    retry = 0
    last_cause = last_status = None

    def fits(delay: float) -> bool:
        now = monotonic()
        return (waited + delay <= GITHUB_READ_CALL_WAIT_SECONDS
                and _GitHubIO.budget_used + delay <= GITHUB_READ_PROCESS_BUDGET_SECONDS
                and (_GitHubIO.deadline is None
                     or now + delay + GITHUB_READ_MIN_CALL_SECONDS <= _GitHubIO.deadline))

    while True:
        # A known active rate limit: no request before it lifts (any check).
        if _GitHubIO.blocked_until is not None:
            pending = _GitHubIO.blocked_until - monotonic()
            if pending > 0:
                if not fits(pending):
                    unresolved(_GitHubIO.blocked_cause or GITHUB_RATE_LIMIT)
                sleep(pending)
                waited += pending
                _GitHubIO.budget_used += pending
            _GitHubIO.blocked_until = _GitHubIO.blocked_cause = None
        timeout = float(GITHUB_READ_TIMEOUT_SECONDS)
        if _GitHubIO.deadline is not None:
            remaining = _GitHubIO.deadline - monotonic()
            if remaining < GITHUB_READ_MIN_CALL_SECONDS:
                _fail_read(last_cause or GITHUB_TIMEOUT, last_status)  # no further call
            timeout = min(timeout, remaining)
        started = monotonic()
        headers = {}
        status = None
        try:
            result = run(
                ["gh", "api", "--include", "repos/" + repo + "/" + path],
                env={**os.environ, "GH_TOKEN": token},
                capture_output=True, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            cause, retryable = GITHUB_TIMEOUT, True
        except OSError:
            cause, retryable = OTHER, False
        else:
            parsed = _parse_included(result.stdout)
            if parsed is None:
                stderr = result.stderr or ""
                if result.returncode and _NETWORK_ERRORS.search(stderr):
                    cause = GITHUB_TIMEOUT if re.search(r"(?i)time(d)? ?out", stderr) else OTHER
                    retryable = True
                else:
                    cause, retryable = (INVALID_RESPONSE if not result.returncode else OTHER), False
            else:
                status, headers, body = parsed
                remaining_quota = _int_header(headers, "x-ratelimit-remaining")
                if remaining_quota is not None:
                    _GitHubIO.ratelimit_remaining = remaining_quota
                if 200 <= status <= 299 and result.returncode == 0:
                    try:
                        response = json.loads(body)
                    except ValueError:
                        unresolved(INVALID_RESPONSE)
                    if not isinstance(response, (dict, list)):
                        unresolved(INVALID_RESPONSE)
                    return response
                cause, retryable = _classify(status, headers, body)
        last_cause, last_status = cause, status
        _GitHubIO.budget_used += max(0.0, monotonic() - started)
        if not retryable:
            _fail_read(cause, status)
        delay, mandatory = _required_wait(cause, headers, retry, clock(), rand)
        if mandatory:
            # Other checks in this process must not call before the limit lifts.
            _GitHubIO.blocked_until = monotonic() + delay
            _GitHubIO.blocked_cause = cause
        if retry >= GITHUB_READ_MAX_RETRIES or not fits(delay):
            _fail_read(cause, status)       # never truncate a mandatory wait
        sleep(delay)
        waited += delay
        _GitHubIO.budget_used += delay
        _GitHubIO.blocked_until = _GitHubIO.blocked_cause = None
        retry += 1


# M3 (R1): one monotonic deadline per D22 check covers all its reads.
request_state = bounded_check(request_state)
require_administrative_close = bounded_check(require_administrative_close)
require_finalized_audit = bounded_check(require_finalized_audit)


def require_task_open(task: str, *, root: Path = ROOT, api=None) -> str:
    """Typed fail-closed gate shared by Worker and CP3.5."""
    request = request_for_task(task, root=root)
    require_open(request, api or github_issue_api, root=root)
    return request


def request_ids_for_pr(branch: str, paths: list[str], *, root: Path = ROOT) -> set[str]:
    """Resolve affected requests from trusted plan bindings and exact route paths.
    General infrastructure PRs and the historical global registry are not a
    request continuation. The caller must supply the complete file list.
    """
    from pilot.native_registration_family import registration_family

    if not isinstance(branch, str) or not isinstance(paths, list) or not all(
            isinstance(p, str) for p in paths):
        unresolved()
    requests = {m.group(1) for path in paths if
                (m := re.match(r"pilot/runs/(req-[1-9][0-9]*)/", path))}
    requests.update(m.group(1) for path in paths if
                    (m := re.fullmatch(r"pilot/orchestrator/chain_plans/(req-[1-9][0-9]*)[.]json", path)))
    requests.update(m.group(1) for path in paths if
                    (m := re.match(r"pilot/orchestrator/evidence_inputs/(req-[1-9][0-9]*)/", path)))
    for path in paths:
        m = re.fullmatch(r"pilot/(?:worker_v08/(?:native_tasks|route_migrations)|native_proposals)/([a-z][a-z0-9_-]{0,31})[.]json", path)
        if m is None:
            m = re.fullmatch(r"pilot/holdouts/([a-z][a-z0-9_-]{0,31})[.](?:oracle|reference)[.]json[.]age", path)
        if m is None:
            m = re.fullmatch(r"pilot/worker_v08/(?:examiner_defects|intake_defects|route_tool_defects)/([a-z][a-z0-9_-]{0,31})(?:/[1-9][0-9]*)?[.]json", path)
        if m is None:
            m = re.match(r"[.]lf/worker-context/([a-z][a-z0-9_-]{0,31})/", path)
        if m:
            requests.add(request_for_task(m.group(1), root=root, registered=False))
    task = None
    if branch.startswith("lf/native-registration/"):
        family, task = registration_family(branch)
        if family not in ("registration", "auxiliary") or task is None:
            unresolved()
    else:
        for pattern in (
                r"lf/native-integration/([a-z][a-z0-9_-]{0,31})-run-[1-9][0-9]*",
                r"lf/exam-retire/([a-z][a-z0-9_-]{0,31})-[0-9a-f]{12}",
                r"(?:lf/)?exam/([a-z][a-z0-9_-]{0,31})"):
            match = re.fullmatch(pattern, branch)
            if match:
                task = match.group(1)
                break
    if task:
        owner = request_for_task(task, root=root, registered=False)
        if requests and requests != {owner}:
            unresolved()
        requests.add(owner)
    elif branch.startswith(("lf/native-integration/", "lf/exam-retire/", "exam/", "lf/exam/")):
        unresolved()
    direct = re.fullmatch(r"lf/request/(req-[1-9][0-9]*)", branch)
    # CHG-1029: chain-programmer is the owner-merged programmer assignment draft.
    generated = re.fullmatch(r"lf/(?:chain-complete|chain-blocked|chain-terminal|chain-lot|chain-programmer|chain-destination|evidence)/(req-[1-9][0-9]*)-[0-9a-f]{12}", branch)
    if direct or generated:
        owner = (direct or generated).group(1)
        if requests and requests != {owner}:
            unresolved()
        requests.add(owner)
    if branch.startswith("lf/generated-t7/"):
        # The one explicitly enrolled historic non-issue route is still
        # permitted; arbitrary synthetic names must not acquire admission.
        for path in paths:
            match = re.match(r"pilot/runs/([a-z][a-z0-9_-]{0,63})/", path)
            if match and not REQUEST.fullmatch(match[1]):
                if not _synthetic_allowed(match[1], ALLOWLIST):
                    unresolved()
                requests.add(match[1])
        if not requests:
            unresolved()
    return requests


def require_pr_open(branch: str, paths: list[str], api, *, root: Path = ROOT, pr=None):
    # Historical audit is a separate, tightly scoped circuit. Check even when
    # the suspension ledger is empty; a mixed PR cannot acquire this exception.
    from pilot.audit.audit_lifecycle import is_audit_scope, require_audit_pr
    if is_audit_scope(branch, paths):
        if not isinstance(pr, dict) or pr.get("head", {}).get("ref") != branch:
            unresolved()
        require_audit_pr(pr, api, root=root, expected_paths=paths)
        return
    control = read_control(api)
    # Global historical registry is not a new implementation or admission.
    # It may record merges that occurred before suspension; no other paths
    # may travel under this branch family.
    if branch.startswith("lf/implemented-registry/"):
        if (not re.fullmatch(r"lf/implemented-registry/[0-9a-f]{12}", branch)
                or paths != ["pilot/registry/implemented.json"]):
            unresolved()
        return
    if "pilot/registry/implemented.json" in paths:
        unresolved()
    requests = request_ids_for_pr(branch, paths, root=root)
    if branch.startswith("lf/chain-terminal/") and (len(requests) != 1
            or request_path(next(iter(requests))) + "/state.json" not in paths):
        unresolved()
    for slug in sorted(requests):
        require_open(slug, api, root=root)
    # A terminal transition is an ordinary governed state PR, not a bypass
    # for an already terminal request. Check the exact head using trusted
    # code, and reject terminal declarations from any other PR family.
    for slug in sorted(requests):
        if not REQUEST.fullmatch(slug):
            continue  # explicitly allowlisted historical non-issue route
        state_path = request_path(slug) + "/state.json"
        if state_path not in paths:
            continue
        if pr is None:
            # Existing non-PR unit callers exercise only the admission gate.
            # The production Train always supplies the actual PR.
            continue
        view = current_view(api, root)
        try:
            proposed = read_state(view.at(pr["head"]["sha"]), slug)
            if not terminal_intent(proposed):
                if branch.startswith("lf/chain-terminal/"):
                    unresolved()
                continue
            proof = proposed.get("terminal")
            if (proposed.get("stage") not in DECIDED or not isinstance(proof, dict)
                    or requests != {slug} or proof.get("authorization_pr") != pr["number"]
                    or proof.get("base_sha") != view.revision
                    or branch != f"lf/chain-terminal/{slug}-{view.revision[:12]}"
                    or any(path not in (state_path, request_path(slug) + "/H_REPORT.md",
                                        "standards/CAMBIOS.md")
                           and not re.fullmatch(r"standards/changes/CHG-[0-9]{4}\.json", path)
                           for path in paths)):
                unresolved()
            old = read_state(view, slug)
            verify_owner_transition(api, pr, slug, old["stage"], proposed["stage"])
            # Import only trusted control code; never execute a PR checkout.
            import sys
            module_dir = str(Path(__file__).resolve().parent)
            if module_dir not in sys.path:
                sys.path.insert(0, module_dir)
            import chain_lots
            chain_lots.verify_terminal_draft(slug, proposed, view.revision,
                                             view.at(pr["head"]["sha"]), paths)
            if current_view(api, root).revision != view.revision:
                unresolved()
            require_open(slug, api, root=root)
        except Exception as exc:
            raise RequestStateError(CODE) from exc


def main():
    """Live admission check for request-bound workflow steps."""
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    args = parser.parse_args()
    try:
        require_open(args.request, github_issue_api)
    except RequestStateError as exc:
        print(describe(exc))
        print(ratelimit_line(), file=_project_sys.stderr)
        raise SystemExit(1) from exc
    print("REQUEST_OPEN")
    print(ratelimit_line(), file=_project_sys.stderr)


if __name__ == "__main__":
    main()
