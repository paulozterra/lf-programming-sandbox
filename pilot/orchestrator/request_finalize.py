#!/usr/bin/env python3
"""T9 final notification. Never close an issue on a candidate-only H_REPORT."""
from __future__ import annotations

# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import base64
import hashlib
import importlib.util
import json
import os
import subprocess
from urllib.error import HTTPError
from pathlib import Path
import re

from pilot.orchestrator.issue_intake import API, Blocked
from pilot.orchestrator.intervention_report import ReportTrace, markdown, report
from pilot.config.project_config import storage_path, storage

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
SUCCESS_STAGES = {"COMPLETED", "COMPLETE", "FINISHED"}
TERMINAL = SUCCESS_STAGES | {"FAILED_FINAL", "BLOCKED_FINAL", "CANCELLED_FINAL"}
DECIDED = {"FAILED_FINAL", "CANCELLED_FINAL"}
SHA = re.compile(r"[0-9a-f]{40}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
TERMINAL_SCHEMA = "LF_REQUEST_TERMINAL_V1"
BOT = route_identity.ACTIONS_BOT


class FinalizationError(ValueError):
    pass


def deny():
    raise FinalizationError("REQUEST_TERMINAL_EVIDENCE_INVALID")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            deny()
        result[key] = value
    return result


def decode(raw):
    try:
        return json.loads(raw, object_pairs_hook=_unique)
    except (TypeError, ValueError, UnicodeError):
        deny()


def request_path(slug):
    if not re.fullmatch(r"req-[1-9][0-9]*", slug):
        deny()
    return storage()["requests_root"] + "/" + slug


def _missing(exc):
    # A missing content path is not a transport failure. The ref itself has
    # already been authenticated. Never infer absence from a generic error.
    while exc is not None:
        if isinstance(exc, HTTPError) and exc.code == 404:
            return True
        if (str(exc) == "GITHUB_HTTP_404:API"
                or re.search(r"^CP35_COMMAND_FAILED:gh:stderr=.*\bHTTP 404\b", str(exc))):
            return True
        if isinstance(exc, subprocess.CalledProcessError):
            err = exc.stderr or ""
            if isinstance(err, bytes):
                err = err.decode("utf-8", "replace")
            if re.search(r"\bHTTP 404\b", err):
                return True
        exc = exc.__cause__
    return False


class MainView:
    """Immutable data snapshot pinned to a live trusted main ref.

    A stale runner may read the exact Git object if available; otherwise fetch
    the same immutable revision via GitHub. Never read mutable worktree bytes.
    """
    def __init__(self, root, api, revision):
        if not isinstance(revision, str) or not SHA.fullmatch(revision):
            deny()
        self.root, self.api, self.revision = root, api, revision
        self.local = subprocess.run(
            ["git", "-C", str(root), "cat-file", "-e", revision + "^{commit}"],
            capture_output=True, timeout=15).returncode == 0

    def at(self, revision):
        return MainView(self.root, self.api, revision)

    def read(self, path):
        if self.local:
            row = subprocess.check_output(
                ["git", "-C", str(self.root), "ls-tree", "-z", self.revision, "--", path],
                timeout=15)
            if not row:
                return None
            match = re.fullmatch(rb"100(?:644|755) blob ([0-9a-f]{40})\t([^\0]+)\0", row)
            if not match or match.group(2).decode() != path:
                deny()
            return subprocess.check_output(
                ["git", "-C", str(self.root), "cat-file", "blob", match.group(1).decode()],
                timeout=15)
        try:
            item = self.api(f"contents/{path}?ref={self.revision}")
        except Exception as exc:
            if _missing(exc):
                return None
            raise FinalizationError("REQUEST_TERMINAL_EVIDENCE_INVALID") from exc
        if (not isinstance(item, dict) or item.get("type") != "file"
                or item.get("encoding") != "base64" or type(item.get("size")) is not int
                or not isinstance(item.get("content"), str)):
            deny()
        raw = base64.b64decode("".join(item["content"].splitlines()), validate=True)
        if len(raw) != item["size"]:
            deny()
        return raw


class LocalView:
    """Read-only preparation from a trusted main checkout; never authorizes close."""
    def __init__(self, root):
        self.root = root

    def read(self, path):
        target = self.root / path
        if any(parent.is_symlink() for parent in (target, *target.parents)
               if parent != self.root.parent):
            deny()
        if not target.exists():
            return None
        if not target.is_file():
            deny()
        return target.read_bytes()


def current_view(api, root=ROOT):
    try:
        ref = api("git/ref/heads/main")
        if (not isinstance(ref, dict) or ref.get("ref") != "refs/heads/main"
                or ref.get("object", {}).get("type") != "commit"):
            deny()
        return MainView(root, api, ref["object"]["sha"])
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise FinalizationError("REQUEST_TERMINAL_EVIDENCE_INVALID") from exc


def read_state(view, slug):
    raw = view.read(request_path(slug) + "/state.json")
    if raw is None:
        return {}
    value = decode(raw)
    if not isinstance(value, dict) or not isinstance(value.get("stage"), str):
        deny()
    return value


def terminal_intent(state):
    return state.get("stage") in TERMINAL or "terminal" in state


def validate_shared_registry(view):
    """A corrupt or unavailable shared ledger is not a local request error."""
    try:
        raw = view.read("pilot/registry/implemented.json")
        ledger = decode(raw)
        if (not isinstance(ledger, dict) or not isinstance(ledger.get("entries"), list)
                or any(not isinstance(row, dict) for row in ledger["entries"])):
            deny()
    except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        raise GlobalCloseError("T9_GLOBAL_REGISTRY_INVALID") from exc


def lot_registry(view, slug):
    """Historical registry remains the authority, not the report text."""
    folder = request_path(slug)
    lots_raw = view.read(folder + "/lots.json")
    if lots_raw is None:
        return None, {}
    lots = decode(lots_raw)
    rows = lots.get("lots") if isinstance(lots, dict) else None
    if not isinstance(rows, list) or not rows:
        deny()
    ids = [row.get("id", row.get("lot_id")) if isinstance(row, dict) else None for row in rows]
    if (not all(isinstance(lot, str) and re.fullmatch(r"[A-Za-z0-9_-]+", lot) for lot in ids)
            or len(set(ids)) != len(ids)):
        deny()
    ledger_raw = view.read("pilot/registry/implemented.json")
    ledger = decode(ledger_raw) if ledger_raw is not None else {"entries": []}
    if not isinstance(ledger, dict) or not isinstance(ledger.get("entries"), list):
        deny()
    merged = {}
    for entry in ledger["entries"]:
        if not isinstance(entry, dict):
            deny()
        if entry.get("request") != slug:
            continue
        lot, sha = entry.get("lot"), entry.get("merge_sha")
        if (lot not in ids or lot in merged or not isinstance(sha, str)
                or not SHA.fullmatch(sha) or entry.get("status") not in ("ATTESTED", "NO_DERIVABLE")):
            deny()
        merged[lot] = sha
    return ids, merged


def legacy_complete(view, slug):
    """Existing D22 historical success proof; do not retroactively strengthen it."""
    try:
        if view.read(request_path(slug) + "/H_REPORT.md") is None:
            return False
        lots = decode(view.read(request_path(slug) + "/lots.json"))["lots"]
        ledger = decode(view.read("pilot/registry/implemented.json"))["entries"]
        if not isinstance(lots, list) or not lots:
            return False
        planned = {x.get("id", x.get("lot_id")) for x in lots if isinstance(x, dict)}
        if len(planned) != len(lots) or not all(isinstance(x, str) and x for x in planned):
            return False
        merged = {x.get("lot") for x in ledger if isinstance(x, dict)
                  and x.get("request") == slug and x.get("merge_sha")
                  and x.get("status") in ("ATTESTED", "NO_DERIVABLE")}
        return planned.issubset(merged)
    except (OSError, ValueError, TypeError, KeyError):
        return False


def verified_chain_complete(folder: Path, *, root: Path = ROOT) -> bool:
    # Compatibility entrypoint used by D22 and existing offline fixtures.
    return legacy_complete(LocalView(root), folder.name)


def evidence_records(view, slug, ids, merged):
    from pilot.orchestrator.pg37_evidence import validate_record
    folder = request_path(slug)
    rows = []
    for lot in ids:
        if lot not in merged:
            continue
        sha = merged[lot]
        raw = view.read(f"{folder}/evidence/{lot}-{sha[:12]}.json")
        if raw is None:
            deny()
        rows.append(validate_record(decode(raw), slug, lot, sha))
    return rows


def closure_ledger(view, slug):
    """CHG-0911: the closure rule ledger CHAIN_COMPLETE stored in state.json
    (new requests only), or None. A malformed one is never rendered."""
    from pilot.orchestrator.pg37_evidence import closure_rule_ledger
    try:
        return closure_rule_ledger(read_state(view, slug))
    except ValueError:
        deny()


def closure_visual(view, slug):
    """CHG-1007: the closure visual ledger CHAIN_COMPLETE stored in state.json,
    or None. A malformed one is never rendered."""
    from pilot.orchestrator.pg37_evidence import closure_visual_ledger
    try:
        return closure_visual_ledger(read_state(view, slug))
    except ValueError:
        deny()


def new_request(view, slug):
    """CHG-0911: planned with content fingerprints (CHG-0978), so the rule
    ledger's cut 3 applies. Requests closed before, and #1390, are not."""
    from pilot.orchestrator.rule_ledger import new_request as fingerprinted
    raw = view.read(request_path(slug) + "/reuse_assessment.json")
    try:
        return raw is not None and fingerprinted(decode(raw))
    except (ValueError, TypeError):
        return False


def verified_report(view, slug, ids, merged):
    """CHG-1043: the H_REPORT on main must be exactly the one shared report
    (pg37_evidence.closure_report) that CP3.7 and CP3.6 write: evidence rows,
    rule and visual ledgers and, when some lot is or was Claude's, the
    programmers ("Programador por lote")."""
    from pilot.orchestrator.pg37_evidence import ASSIGNMENT_FILE, closure_report
    rows = evidence_records(view, slug, ids, merged)
    try:
        expected = closure_report(slug, rows, read_state(view, slug), view.read(
            request_path(slug) + "/" + ASSIGNMENT_FILE)).encode("utf-8")
    except ValueError:
        deny()
    if view.read(request_path(slug) + "/H_REPORT.md") != expected:
        deny()
    return hashlib.sha256(expected).hexdigest()


def validate_exhaustion(rows, remaining):
    """Persist only a verified, effective native budget projection.

    CP3.6 rederives this projection before preparing and admitting a terminal
    PR. This structural check deliberately never reopens an exhausted request
    when old Actions artifacts have expired.
    """
    if not isinstance(rows, dict) or not rows or not set(rows).issubset(remaining):
        deny()
    for lot, row in rows.items():
        if (not isinstance(row, dict)
                or set(row) != {"task", "max_attempts", "run_ids", "original_run_ids"}
                or not isinstance(row["task"], str)
                or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", row["task"])
                or type(row["max_attempts"]) is not int
                or row["max_attempts"] not in (1, 2, 3)):
            deny()
        for key in ("run_ids", "original_run_ids"):
            ids = row[key]
            if (not isinstance(ids, list) or not all(type(n) is int and n > 0 for n in ids)
                    or ids != sorted(set(ids))):
                deny()
        # An ordinary task: 3 attempts, no originals. CHG-1035: a successor
        # carries the 3 original runs and its own budget of 1 to 3.
        successor = len(row["original_run_ids"]) == 3
        if (len(row["run_ids"]) != row["max_attempts"]
                or not (successor or (not row["original_run_ids"] and row["max_attempts"] == 3))
                or set(row["run_ids"]) & set(row["original_run_ids"])):
            deny()


def terminal_outcome(view, slug, state=None):
    """Canonical new terminal proof. No issue state is an implementation receipt."""
    state = read_state(view, slug) if state is None else state
    stage = state.get("stage")
    if not state:
        return None
    # Ordinary requests without a report cannot already be successful.
    explicit = stage in DECIDED or "terminal" in state or stage == "BLOCKED_FINAL"
    if not explicit and view.read(request_path(slug) + "/H_REPORT.md") is None:
        if stage in SUCCESS_STAGES:
            deny()
        return None
    ids, merged = lot_registry(view, slug)
    if ids is None:
        if explicit or stage in SUCCESS_STAGES:
            deny()
        return None
    if explicit:
        proof = state.get("terminal")
        if (stage not in DECIDED or not isinstance(proof, dict)
                or set(proof) != {"schema_version", "base_sha", "authorization_pr",
                                   "completed_merge_shas", "report_sha256", "exhaustion"}
                or proof["schema_version"] != TERMINAL_SCHEMA
                or not isinstance(proof["base_sha"], str) or not SHA.fullmatch(proof["base_sha"])
                or type(proof["authorization_pr"]) is not int or proof["authorization_pr"] <= 0
                or state.get("request_id") != slug
                or state.get("production_authority") is not False
                or state.get("handoff_allowed") is not False
                or state.get("downstream_authorized") is not False
                or proof["completed_merge_shas"] != merged
                or set(merged) == set(ids)
                or proof["report_sha256"] != verified_report(view, slug, ids, merged)):
            deny()
        if stage == "FAILED_FINAL":
            validate_exhaustion(proof["exhaustion"], set(ids) - set(merged))
        elif proof["exhaustion"] != {}:
            deny()
    else:
        if set(ids) != set(merged):
            if stage in SUCCESS_STAGES:
                deny()
            return None
        try:
            verified_report(view, slug, ids, merged)
        except (ValueError, KeyError, TypeError, OSError):
            if stage in SUCCESS_STAGES:
                deny()
            return None
        # CHG-0911 (rule ledger, cut 3): a new request closes only with the
        # closure ledger CHAIN_COMPLETE stored, and no rule pending in it.
        if new_request(view, slug):
            ledger = closure_ledger(view, slug)
            if ledger is None or ledger["closure_pending"]:
                if stage in SUCCESS_STAGES:
                    deny()
                return None
        stage = "CHAIN_COMPLETE_VERIFIED"
    # Bind manifest to exact source bytes and per-request receipts. A stale
    # artifact cannot authorize closure against a later or changed snapshot.
    fingerprint = hashlib.sha256(json.dumps(
        {"slug": slug, "stage": stage, "state": state, "merged": merged,
         "report_sha256": verified_report(view, slug, ids, merged)},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    return {"stage": stage, "fingerprint": fingerprint,
            "planned": ids, "merged": merged}


def terminal_requests():
    view = LocalView(ROOT)
    for folder in sorted(storage_path("requests_root", root=ROOT).glob("req-*")):
        if not re.fullmatch(r"req-[1-9][0-9]*", folder.name):
            continue
        try:
            raw = view.read(request_path(folder.name) + "/request_meta.json")
            if raw is None:
                continue
            meta = decode(raw)
            if not isinstance(meta, dict) or meta.get("issue") != int(folder.name[4:]):
                continue
            outcome = terminal_outcome(view, folder.name)
            if outcome is not None:
                yield folder.name, meta, outcome["stage"]
        except (ValueError, OSError, TypeError, KeyError):
            # One malformed request cannot close or block other requests.
            continue


# --- CHG-1114: T9 preparation within its time -----------------------------
# Before: every run rebuilt the report of EVERY terminal request of the repo
# (9 on 23/12, 8 of them already closed, ~170-200 GitHub reads each), so the
# step grew with each closed request until it passed its 12-minute cap.
# Now: only a request whose issue is still open (the only one this run can
# close) gets its report; a closed one keeps its manifest row (the close step
# still retires its exam requests and bot drafts, CHG-0839/0868) without
# rebuilding a report nobody reads again. The request of the merge that
# triggered the run goes first; after START_BUDGET no new report starts (the
# next run takes it, first); each phase is logged with its reads.
START_BUDGET_SECONDS = 360
REPORT_OMITTED = "OMITTED_ISSUE_CLOSED"
FIRST_ENV = "T9_FIRST"


class RunReader:
    """CHG-1114: one T9 run reads an immutable GitHub object once (a completed
    run attempt, a commit, a merged PR, an artifact archive). Anything else is
    read every time, as before. Returns copies, so a caller cannot change what
    another one reads."""
    IMMUTABLE = re.compile(r"actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*|commits/[0-9a-f]{40}"
                           r"|pulls/[1-9][0-9]*|actions/artifacts/[1-9][0-9]*/zip")

    def __init__(self, reader):
        self.reader, self.cache, self.calls, self.hits = reader, {}, 0, 0

    @staticmethod
    def final(path, value):
        if path.startswith("actions/runs/"):
            return isinstance(value, dict) and value.get("status") == "completed"
        if path.startswith("pulls/"):
            return isinstance(value, dict) and value.get("merged_at") is not None
        return value is not None

    def __call__(self, path):
        import copy
        if path in self.cache:
            self.hits += 1
            return copy.deepcopy(self.cache[path])
        self.calls += 1
        value = self.reader(path)
        if self.IMMUTABLE.fullmatch(path) and self.final(path, value):
            self.cache[path] = copy.deepcopy(value)
        return value


def _readers():
    """The report's own readers (same condition as intervention_report.report),
    behind one RunReader per run; (None, None) offline."""
    if not ((os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
            and os.environ.get("GITHUB_REPOSITORY")):
        return None, None
    from pilot.orchestrator.request_lifecycle import github_issue_api
    from pilot.orchestrator.pg06_baseline import actions_archive
    return RunReader(github_issue_api), RunReader(actions_archive)


def _issue_state(api, issue):
    """open, closed or None (unknown: the report is built, as before)."""
    if api is None:
        return None
    try:
        item = api(f"issues/{issue}")
    except Exception:  # noqa: BLE001 - unknown state never skips a report
        return None
    state = item.get("state") if isinstance(item, dict) and item.get("number") == issue else None
    return state if state in ("open", "closed") else None


def _first_requests():
    """Requests of the merge that triggered the run (paths under pilot/runs/),
    then those named in T9_FIRST (a retry's deferred requests)."""
    first = []
    try:
        changed = subprocess.check_output(
            ["git", "-C", str(ROOT), "diff-tree", "--no-commit-id", "--name-only", "-r",
             "-m", "--first-parent", "HEAD"], text=True, timeout=15)
    except (OSError, subprocess.SubprocessError, ValueError):
        changed = ""
    for slug in re.findall(r"(?m)^pilot/runs/(req-[1-9][0-9]*)/", str(changed)) + re.findall(
            r"req-[1-9][0-9]*", os.environ.get(FIRST_ENV, "")):
        if slug not in first:
            first.append(slug)
    return first


def _ratelimit():
    try:
        from pilot.orchestrator.request_lifecycle import ratelimit_remaining
        return ratelimit_remaining()
    except Exception:  # noqa: BLE001 - observation only
        return None


def _output(name, value):
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def prepare(out: Path, *, revision: str | None = None, budget: float = START_BUDGET_SECONDS):
    import time
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    if revision is None:
        revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                                           text=True, timeout=15).strip()
    validate_shared_registry(LocalView(ROOT))
    api, archive = _readers()
    requests = list(terminal_requests())
    first = _first_requests()
    order = sorted(range(len(requests)), key=lambda i: (
        first.index(requests[i][0]) if requests[i][0] in first else len(first),
        -int(requests[i][0][4:])))
    done, deferred, built, omitted = {}, [], 0, 0
    for i in order:
        slug, meta, stage = requests[i]
        try:
            outcome = terminal_outcome(LocalView(ROOT), slug)
            row = {"slug": slug, "issue": meta["issue"], "stage": stage,
                   "fingerprint": outcome["fingerprint"], "revision": revision}
            before = api.calls if api is not None else 0
            state = _issue_state(api, meta["issue"])
            if state == "closed":
                done[i] = dict(row, report=REPORT_OMITTED)
                omitted += 1
                print(f"T9_REPORT_OMITTED:{slug}:ISSUE_CLOSED:API_CALLS:"
                      f"{(api.calls if api is not None else 0) - before}", flush=True)
                continue
            if built and time.monotonic() - started >= budget:
                deferred.append(slug)
                print(f"T9_REPORT_DEFERRED:{slug}:{time.monotonic() - started:.1f}s", flush=True)
                continue
            report_started = time.monotonic()
            trace = ReportTrace(slug)
            try:
                r = report(slug, rev=revision, with_labels=True, api=api,
                           archive_reader=archive, trace=trace)
            except SystemExit as exc:
                # The producer reports absent intake history with this exact code.
                # Other exits (including successful exit codes) are not local errors.
                if exc.code != "REQUEST_NOT_FOUND":
                    raise
                print(f"T9_LOCAL_REPORT_FAILURE:{slug}:REQUEST_NOT_FOUND")
                continue
            rendered = markdown(r)
            built += 1
            print(f"T9_REPORT:{slug}:{time.monotonic() - report_started:.1f}s:API_CALLS:"
                  f"{(api.calls if api is not None else 0) - before}:CACHE_HITS:"
                  f"{(api.hits + archive.hits) if api is not None else 0}:RATELIMIT_REMAINING:"
                  f"{_ratelimit()}", flush=True)
        except (ValueError, KeyError, TypeError) as exc:
            print(f"T9_LOCAL_REPORT_FAILURE:{slug}:{type(exc).__name__}")
            continue
        # Git subprocess failure or output filesystem failure is global.
        path = out / f"{slug}-INTERVENTION_REPORT.md"
        path.write_text(rendered, encoding="utf-8")
        done[i] = dict(row, intervencion_manual=r["intervencion_manual"])
    rows = [done[i] for i in range(len(requests)) if i in done]
    (out / "manifest.json").write_text(
        json.dumps(rows, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8")
    calls = (api.calls + archive.calls) if api is not None else 0
    print(f"T9_PREPARE:REPORTS:{built}:OMITTED_CLOSED:{omitted}:DEFERRED:{len(deferred)}:"
          f"{time.monotonic() - started:.1f}s:API_CALLS:{calls}", flush=True)
    _output("deferred", ",".join(deferred))
    return rows


class LocalCloseError(ValueError):
    pass


class GlobalCloseError(RuntimeError):
    pass


def _causes(exc):
    while exc is not None:
        yield exc
        exc = exc.__cause__


def _close_call(api, method, path, payload=None):
    try:
        result = api.call(method, path, payload)
        if method == "GET" and path == "/git/ref/heads/main":
            if (not isinstance(result, dict) or result.get("ref") != "refs/heads/main"
                    or not isinstance(result.get("object"), dict)
                    or result["object"].get("type") != "commit"
                    or not isinstance(result["object"].get("sha"), str)
                    or not SHA.fullmatch(result["object"]["sha"])):
                raise GlobalCloseError("T9_GLOBAL_MAIN_INVALID")
        if method == "GET" and path == "/contents/pilot/orchestrator/request_lifecycle_control.json?ref=main":
            from pilot.orchestrator.request_lifecycle import read_control, RequestStateError
            try:
                read_control(lambda _: result)
            except RequestStateError as exc:
                raise GlobalCloseError("T9_GLOBAL_CONTROL_INVALID") from exc
        return result
    except (Blocked, HTTPError, json.JSONDecodeError) as exc:
        status = next((x.code for x in _causes(exc) if isinstance(x, HTTPError)), None)
        # Only request-specific 404/410/422 is local. Auth, throttling,
        # transport, malformed global responses and server errors must surface.
        if method == "GET" and status == 404 and path.startswith("/contents/") and "/req-" in path:
            raise
        if re.fullmatch(r"/issues/[1-9][0-9]*(?:/comments(?:[?].*)?|/labels/lf-request-blocked)?", path) and status in (404, 410, 422):
            raise LocalCloseError("T9_LOCAL_ISSUE_FAILURE") from exc
        raise GlobalCloseError("T9_GLOBAL_API_FAILURE") from exc


EXAM_TITLE = re.compile(r"EXAM_REQUEST: ([a-z][a-z0-9_-]{0,31})\Z")
EXAM_LISTING = "issues?state=open&labels=exam-request"


def close_request_exam_requests(api, row, reader, enabled, listing):
    """CHG-0839: a closed or cancelled request needs no more exams. Close its
    open exam-request issues as not planned, with one comment each.

    Identity is the one CP3.6 writes (title EXAM_REQUEST: <task>, body lines
    "- Task ID: `<task>`" and "- Pedido: `<slug>`"); any other issue is left
    alone. The open list is read once per run (listing caches it). Each
    effect re-checks the administrative close guard with the request issue
    already closed. Returns the closed issue numbers."""
    from pilot.orchestrator.request_lifecycle import _paged
    slug = row["slug"]
    if "rows" not in listing:
        listing["rows"] = _paged(reader, EXAM_LISTING)
    closed = []
    for issue in listing["rows"]:
        match = EXAM_TITLE.fullmatch(str(issue.get("title", "")))
        body = issue.get("body")
        number = issue.get("number")
        if ("pull_request" in issue or match is None or not isinstance(body, str)
                or f"- Pedido: `{slug}`" not in body
                or f"- Task ID: `{match.group(1)}`" not in body
                or issue.get("state") != "open"
                or type(number) is not int or number <= 0 or number == row["issue"]):
            continue
        path = f"/issues/{number}"
        current = reader(path[1:])
        if not isinstance(current, dict) or current.get("state") != "open":
            continue
        if not enabled(closed=True):
            return closed
        marker = f"<!-- LF_EXAM_REQUEST_FINALIZED:{slug}:{number} -->"
        comments = _paged(reader, path[1:] + "/comments")
        if not any((c.get("user") or {}).get("login") == BOT
                   and str(c.get("body", "")).startswith(marker) for c in comments):
            _close_call(api, "POST", path + "/comments", {"body": (
                f"{marker}\nEl pedido `{slug}` terminó ({row['stage']}). Este pedido de "
                f"examen (`{match.group(1)}`) ya no se necesita y se cierra como no "
                "planificado (CHG-0839).")})
        if not enabled(closed=True):
            return closed
        _close_call(api, "PATCH", path, {"state": "closed", "state_reason": "not_planned"})
        closed.append(number)
    return closed


def _close_exam_requests(api, row, reader, enabled, listing):
    """Isolated: a failure is reported and retried on the next run (the close
    is idempotent); it never undoes or blocks the request's own close."""
    from pilot.orchestrator.request_lifecycle import RequestStateError
    try:
        closed = close_request_exam_requests(api, row, reader, enabled, listing)
    except (LocalCloseError, GlobalCloseError, RequestStateError, FinalizationError,
            KeyError, TypeError, ValueError) as exc:
        print(f"T9_EXAM_REQUEST_CLOSE_FAILURE:{row['slug']}:{type(exc).__name__}")
        return
    if closed:
        print(f"T9_EXAM_REQUESTS_CLOSED:{row['slug']}:" + ",".join(map(str, closed)))


def close_request_bot_drafts(api, row, reader, enabled, listing):
    """CHG-0868: a closed request's bot drafts (CHAIN_COMPLETE, CHAIN_BLOCKED,
    CHAIN_TERMINAL, H_REPORT) can never be integrated, and CP3.6 only retires
    them while the request is open. Close each with one comment and delete its
    branch.

    Selection lives in closed_request_drafts (bot author, draft, this
    repository, generated branch of this request); anything else, human PRs
    included, is left alone. The open list is read once per run (listing
    caches it). Each PR is re-read, and each effect re-checks the
    administrative close guard with the request issue already closed.
    Returns the closed PR numbers."""
    from pilot.orchestrator.request_lifecycle import _paged
    from pilot.orchestrator import closed_request_drafts as drafts
    slug = row["slug"]
    repository = os.environ["GITHUB_REPOSITORY"]
    if "pulls" not in listing:
        listing["pulls"] = _paged(reader, drafts.LISTING)
    closed = []
    for pull in listing["pulls"]:
        found = drafts.from_rest(pull, repository)
        if found is None or found[0] != slug:
            continue
        number, branch = pull["number"], found[1]
        if drafts.from_rest(reader(f"pulls/{number}"), repository) != found:
            continue
        if not enabled(closed=True):
            return closed
        marker = drafts.marker(slug, number)
        comments = _paged(reader, f"issues/{number}/comments")
        if not any((c.get("user") or {}).get("login") == BOT
                   and str(c.get("body", "")).startswith(marker) for c in comments):
            _close_call(api, "POST", f"/issues/{number}/comments",
                        {"body": drafts.comment(slug, number, row["stage"])})
        if not enabled(closed=True):
            return closed
        _close_call(api, "PATCH", f"/pulls/{number}", {"state": "closed"})
        closed.append(number)
        try:
            _close_call(api, "DELETE", f"/git/refs/heads/{branch}")
        except (LocalCloseError, GlobalCloseError):
            # The PR is already closed; a leftover branch is harmless.
            print(f"T9_BOT_DRAFT_BRANCH_KEPT:{slug}:{number}")
    return closed


def _close_bot_drafts(api, row, reader, enabled, listing):
    """Isolated like the exam requests: a failure is reported and retried on
    the next run; it never undoes or blocks the request's own close."""
    from pilot.orchestrator.request_lifecycle import RequestStateError
    try:
        closed = close_request_bot_drafts(api, row, reader, enabled, listing)
    except (LocalCloseError, GlobalCloseError, RequestStateError, FinalizationError,
            KeyError, TypeError, ValueError) as exc:
        print(f"T9_BOT_DRAFT_CLOSE_FAILURE:{row['slug']}:{type(exc).__name__}")
        return
    if closed:
        print(f"T9_BOT_DRAFTS_CLOSED:{row['slug']}:" + ",".join(map(str, closed)))


def _close_one(api, row, url, listing=None, closed_now=None):
    from pilot.orchestrator.request_lifecycle import (
        require_administrative_close, RequestStateError, _paged)
    reader = lambda route: _close_call(api, "GET", "/" + route)

    def enabled(*, closed=False):
        try:
            return require_administrative_close(row, reader, root=ROOT, closed=closed)
        except (RequestStateError, FinalizationError) as exc:
            for cause in _causes(exc):
                if isinstance(cause, GlobalCloseError):
                    raise cause
            return False

    path = f"/issues/{row['issue']}"
    issue = reader(path[1:])
    if not isinstance(issue, dict) or issue.get("state") not in ("open", "closed"):
        raise LocalCloseError("T9_LOCAL_ISSUE_INVALID")
    listing = {} if listing is None else listing
    if issue["state"] == "closed":
        if row["stage"] == "CHAIN_COMPLETE_VERIFIED" and "lf-request-blocked" in {x.get("name") for x in issue.get("labels", [])} and enabled(closed=True):
            _close_call(api, "DELETE", path + "/labels/lf-request-blocked")
        _close_exam_requests(api, row, reader, enabled, listing)
        _close_bot_drafts(api, row, reader, enabled, listing)
        return
    if "intervencion_manual" not in row:
        # CHG-1114: prepared while its issue was closed (no report); reopened
        # since. Never closed without its report: the next run builds it.
        print(f"T9_LOCAL_REPORT_OMITTED:{row['slug']}")
        return
    if not enabled():
        return
    marker = f"<!-- LF_TERMINAL_CLOSE:{row['slug']}:{row['fingerprint']} -->"
    comments = _paged(reader, path[1:] + "/comments")
    if not any((c.get("user") or {}).get("login") == BOT
               and c.get("body", "").startswith(marker) for c in comments):
        if not enabled():
            return
        _close_call(api, "POST", path + "/comments", {"body": f"{marker}\nRuta finalizada: {row['stage']}.\n"
                    f"Intervención manual: {row['intervencion_manual']}.\n"
                    f"Informe de intervención: {url} (artefacto t9-intervention-reports, "
                    f"archivo {row['slug']}-INTERVENTION_REPORT.md)."})
    if not enabled():
        return
    reason = "completed" if row["stage"] == "CHAIN_COMPLETE_VERIFIED" else "not_planned"
    _close_call(api, "PATCH", path, {"state": "closed", "state_reason": reason})
    if closed_now is not None:
        closed_now.append(row["slug"])
    if row["stage"] == "CHAIN_COMPLETE_VERIFIED":
        issue = reader(path[1:])
        if "lf-request-blocked" in {x.get("name") for x in issue.get("labels", [])} and enabled(closed=True):
            _close_call(api, "DELETE", path + "/labels/lf-request-blocked")
    _close_exam_requests(api, row, reader, enabled, listing)
    _close_bot_drafts(api, row, reader, enabled, listing)


def close(out: Path):
    api = API(os.environ["GH_TOKEN"])
    run_id = os.environ["GITHUB_RUN_ID"]
    manifest = decode((out / "manifest.json").read_bytes())
    if not isinstance(manifest, list):
        deny()
    url = (f"https://github.com/{os.environ['GITHUB_REPOSITORY']}"
           f"/actions/runs/{run_id}")
    listing = {}  # open exam requests, read once per run (CHG-0839)
    closed_now = []  # requests this run closed (CHG-0860)
    try:
        _close_rows(api, manifest, url, listing, closed_now)
    finally:
        announce_closed(closed_now)
    return closed_now


def announce_closed(slugs):
    """CHG-0860: T48 (audit-request.yml) runs on the push of the H_REPORT,
    before this job closes the request, and a close by the bot triggers no
    workflow. Expose what this run closed so the workflow dispatches T48 right
    after; written even when a later row fails, because those closes happened."""
    if not slugs:
        return
    print("T9_REQUESTS_CLOSED:" + ",".join(slugs))
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write("closed=" + ",".join(slugs) + "\n")


def _close_rows(api, manifest, url, listing, closed_now):
    from pilot.orchestrator.request_lifecycle import RequestStateError
    for row in manifest:
        try:
            if (not isinstance(row, dict) or not isinstance(row.get("slug"), str)
                    or not re.fullmatch(r"req-[1-9][0-9]*", row["slug"])
                    or type(row.get("issue")) is not int or row["issue"] != int(row["slug"][4:])):
                raise LocalCloseError("T9_LOCAL_MANIFEST_ROW_INVALID")
            _close_one(api, row, url, listing, closed_now)
        except (LocalCloseError, RequestStateError, FinalizationError, KeyError, TypeError) as exc:
            print(f"T9_LOCAL_CLOSE_FAILURE:{row.get('slug', 'unknown') if isinstance(row, dict) else 'unknown'}:{type(exc).__name__}")


# --- CHG-1114: an interrupted preparation is said in the request ----------
INTERRUPTED = {"cancelled": "T9_PREPARACION_INTERRUMPIDA", "failure": "T9_PREPARACION_FALLIDA"}


def notify_interrupted(result: str):
    """When T9's preparation did not finish (its job cancelled at its cap, or
    failed), every request it could have closed (terminal on main, issue open,
    not suspended) gets one notice per main revision with a clear code; the
    workflow then runs T9 once more. Comment only: nothing is closed."""
    from pilot.orchestrator.request_lifecycle import OPEN, _paged, control_state
    code = INTERRUPTED.get(result, INTERRUPTED["failure"])
    api = API(os.environ["GH_TOKEN"])
    reader = lambda route: _close_call(api, "GET", "/" + route)
    revision = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                                       text=True, timeout=15).strip()
    url = (f"https://github.com/{os.environ['GITHUB_REPOSITORY']}"
           f"/actions/runs/{os.environ['GITHUB_RUN_ID']}")
    noticed = []
    for slug, meta, stage in terminal_requests():
        try:
            issue = reader(f"issues/{meta['issue']}")
            if not isinstance(issue, dict) or issue.get("state") != "open":
                continue
            if control_state(slug, reader) != OPEN:
                continue
            marker = f"<!-- LF_T9_INTERRUPTED:{slug}:{revision[:12]} -->"
            comments = _paged(reader, f"issues/{meta['issue']}/comments")
            if any((c.get("user") or {}).get("login") == BOT
                   and str(c.get("body", "")).startswith(marker) for c in comments):
                continue
            _close_call(api, "POST", f"/issues/{meta['issue']}/comments", {"body": (
                f"{marker}\nT9 no terminó de preparar el cierre de este pedido (`{code}`, "
                f"corrida {url}). El pedido está completo en main ({stage}); la ruta vuelve "
                "a intentar el cierre sola en una corrida nueva y, si tampoco termina, en la "
                "programada cada 2 horas (CHG-1114). No hace falta cerrarlo a mano.")})
            noticed.append(slug)
        except (LocalCloseError, GlobalCloseError, FinalizationError, KeyError, TypeError,
                ValueError) as exc:
            print(f"T9_INTERRUPTED_NOTICE_FAILURE:{slug}:{type(exc).__name__}")
    print(f"T9_INTERRUPTED:{code}:" + ",".join(noticed))
    return noticed


if __name__ == "__main__":
    # The workflow wrapper uses runpy with run_name="__main__".
    # Execute the canonical package functions so lifecycle and T9 share
    # the same exception classes, including GlobalCloseError.
    from pilot.orchestrator.request_finalize import close as canonical_close, prepare as canonical_prepare
    from pilot.orchestrator.request_finalize import notify_interrupted as canonical_notify

    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--close", action="store_true")
    parser.add_argument("--notify-interrupted", choices=sorted(INTERRUPTED))
    args = parser.parse_args()
    if args.notify_interrupted:
        canonical_notify(args.notify_interrupted)
    elif args.close:
        canonical_close(Path(args.out))
    else:
        canonical_prepare(Path(args.out))
