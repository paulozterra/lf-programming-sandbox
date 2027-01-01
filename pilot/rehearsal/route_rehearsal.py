#!/usr/bin/env python3
"""CHG-0881: route rehearsals on GitHub's runners (route-rehearsal.yml).

The rule 8 rehearsals (T7 dry runs, DATA with real Flyway restarts, suite
comparisons, registry rebuilds, dry CP3.6 sweeps, and since CHG-0893 the
Worker context budget of each lot) ran on the owner's laptop
and were cut there by low memory. This tool runs them in GitHub Actions, one
case at a time, and leaves a structured artifact plus a readable job summary.
The local rehearsal stays available as a fallback (nothing is replaced).

Subcommands (all inputs come from the environment, never from the shell):

  plan     validate the dispatch inputs (or load the self-test cases on a PR
           that changes this tool) and print the case matrices;
  prepare  add the case's worktree for one side (base or ref);
  side     run one side of one case and write its JSON result;
  compare  join both sides, diff them, check expectations, write the
           artifact rehearsal-<kind>-<ref>-<run>.json and the job summary.

Security: the ref side runs without secrets; reads use the job's read-only
GITHUB_TOKEN. Only the base side of sweep-dry, dispatched from main, may use
the read-only App token, and the base commit must be on main (trusted code).
Nothing here writes to the repository, issues or pull requests, and nothing
reads exams (pilot/holdouts) or oracles.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "LF_ROUTE_REHEARSAL_V1"
KINDS = ("t7-dry", "data-flyway", "suites-diff", "registry-diff", "sweep-dry", "context-budget",
         "exam-parity", "backend-demo-login", "chromium-pin", "reuse-attested",
         "ficha-readiness", "exam-derivation", "t7-remark",
         "audit-ficha-brecha", "exam-withdrawal", "exam-contract", "std-baseline",
         "ficha-decision", "technical-profile", "ficha-deferred", "reference-gate",
         "native-precheck", "retire-trigger", "blocked-lot", "write-scope", "variant-path",
         "rule-coverage", "early-t40", "shadow-proposal", "context-split", "clean-label",
         "reference-lot", "wake-ready", "t9-report", "destination-gate", "verified-delivery")
# CHG-0897: kinds that need the examiner's environment (examiner_env.sh:
# disposable PostgreSQL, lf-python, java and mvn on the vendor PATH), both sides.
EXAMINER_KINDS = ("exam-parity", "backend-demo-login")
# CHG-0963: the uncharged precheck on a real envelope runs the lot's visible
# commands (Maven, Spring, PostgreSQL): same examiner job, facts compared.
PRECHECK_KINDS = ("native-precheck", "shadow-proposal", "reference-lot")
# CHG-1032: shadow-proposal takes "<task> <commit>": the commit whose envelope
# (pilot/native_proposals/<task>.json, read as data) is the shadow's.
SHADOW_REQUEST = re.compile(r"([a-z][a-z0-9_-]{0,31}) ([0-9a-f]{40})")
# CHG-0984: the whole path of a registration variant (req1364frontend22) on
# the real request: queue, brief, publish_exam with a synthetic exam (needs the
# examiner's environment), registration, its T40, the Worker's gates. Same
# examiner job, with only the job's read-only token; facts compared.
# CHG-0937 (rule ledger, cut 2): the per-rule coverage of a new exam on the
# real request req-1364, publish_exam with a synthetic exam (examiner's
# environment) and the exam branch's T40. Same examiner job and read token.
VARIANT_PATH_KINDS = ("variant-path", "rule-coverage")
VARIANT_PATH_TIMEOUT = 22 * 60
# CHG-0912: the examiner's Chromium with Playwright's hosts blocked (own job:
# the side's examiner_env.sh, the Worker's install as control, the FRONTEND
# canary). What the workflow's steps leave in the out folder is read here.
CHROMIUM_KINDS = ("chromium-pin",)
EXAMINER_BROWSERS = "/tmp/lf-playwright-browsers"
EXAMINER_PYTHON = "/tmp/lf-python-runtime/bin/python"
WORKER_BROWSERS = "/tmp/lf-worker-browsers"
WORKER_PYTHON = "/tmp/lf-worker-control/bin/python"
LF_PYTHON = "/usr/local/bin/lf-python"
CANARY_TIMEOUT = 16 * 60
API_KINDS = ("registry-diff", "sweep-dry")
# CHG-1114: T9 read-only (t9_report_rehearsal.py): the intervention reports of
# the given terminal requests with each side's code and no cap, the CHG-1114
# preparation from scratch and its close step with every write intercepted.
# Only the job's read-only token; the side needs its quota.
T9_KINDS = ("t9-report",)
T9_REQUEST = re.compile(r"req-[1-9][0-9]{0,6}")
T9_TIMEOUT = 25 * 60
T9_MIN_QUOTA = 700
SELECTOR_KINDS = ("t7-dry", "suites-diff", "t7-remark", "ficha-deferred", "write-scope",
                  "context-split")
# CHG-0922: t7-dry after re-marking the side's registry with its own code.
T7_KINDS = ("t7-dry", "t7-remark")
# CHG-0953: T7 reads refs/remotes/origin/main live (A4's dependency
# attestation compares the declared files with main's blobs; the reuse
# assessment uses it for ancestry and merge-base). A case may pin the main its
# T7 sees ("main": a commit on main); the side points origin/main there only
# while T7 runs and puts it back. Without "main" the side sees live main.
MAIN_REF = "refs/remotes/origin/main"
# CHG-1200 (owner decision 21/12/2026): the date of the rehearsed request
# ("request_date") and a synthetic visual specification for its ficha
# ("visual_spec"), so a rehearsal exercises the paths a request created after
# a cut takes (UX stage, context split). Without them a T7 kind is exactly as
# before: its request dated 2026-12-07 (rule 8: every rehearsal already run,
# and the self-test, reproduce the same facts), no visual file is written and
# its facts carry nothing new. "now" is the run's UTC time.
DATE_KINDS = T7_KINDS + ("context-split",)
T7_DATE = "2026-12-07T00:00:00Z"
REQUEST_DATE = re.compile(r"20[2-9][0-9]-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z")
VISUAL_SPEC = re.compile(r"synthetic(:(?:[1-9]|1[0-2]))?")
# context-split (CHG-1200): the side's context measure and split in T7, CP3.6
# and the CP3.4 net (context_split_rehearsal.py), two T7 runs in disposable
# clones plus the measures; T7 needs the disposable selector.
CONTEXT_SPLIT_TIMEOUT = 25 * 60
T7_ROUTE_LINE = re.compile(r"(T7_CONTEXT_[A-Z_]+|T7_UX|T7_BLOCKED|T7_DECISION_STOP):")
REMARK_TIMEOUT = 10 * 60
SHA_INPUT = re.compile(r"[0-9a-f]{7,40}")
SHA40 = re.compile(r"[0-9a-f]{40}")
BRANCH = re.compile(r"(?!.*\.\.)(?!.*//)(?!.*@\{)(?!.*\.lock(?:/|$))[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")
REQUEST = re.compile(r"[A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ][A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ ._,:()/-]{0,199}")
TEST = re.compile(r"(?:pilot|analysis|standards)/(?:[A-Za-z0-9_-]+/)*test_[A-Za-z0-9_]+\.py")
UNDO = re.compile(r"apps/[a-z0-9-]+/src/main/resources/db/rollback/U([1-9][0-9]*)__[a-z][a-z0-9_]*\.sql")
# context-budget (CHG-0893): request folders and/or "registered".
CONTEXT_TOKEN = re.compile(r"registered|req-[1-9][0-9]{0,8}|[a-z][a-z0-9]{0,15}-[a-z0-9-]{1,40}")
MAX_CONTEXT_TOKENS = 10
CONTEXT_TIMEOUT = 25 * 60
# exam-parity (CHG-0897): the DATA canary exam as main has it (an exam that
# assumes an empty database) and as the ref has it.
CANARY_EXAM = "pilot/orchestrator/fixtures/exam_canary/data"
PARITY_TIMEOUT = 24 * 60
# backend-demo-login (CHG-0908): one synthetic BACKEND exam (the BACKEND
# canary plus a demo login), the same on both sides, read from this checkout;
# surefire's run order pinned so the class that seeds first is the same.
DEMO_LOGIN_EXAM = Path(__file__).with_name("fixtures") / "backend_demo_login"
DEMO_LOGIN_ORDER = "reversealphabetical"
# reuse-attested (CHG-0913): a later lot reusing a file an earlier lot of the
# same request changed (synthetic two-lot request in a disposable clone) and
# the real req1226frontend5 registration, read-only.
REUSE_TIMEOUT = 15 * 60
# ficha-readiness (CHG-0915): a synthetic login ficha with one button without
# behavior and a synthetic request through the side's T7 (warning, never a
# block), in a disposable clone.
FICHA_TIMEOUT = 15 * 60
# exam-derivation (CHG-0916): synthetic cases on req1226frontend5's lot
# through publish_exam's derivation check and the T40 one (read-only).
DERIVATION_TIMEOUT = 10 * 60
# exam-contract (CHG-0931): synthetic exams against a real sandbox contract
# through publish_exam's and T40's exam-vs-contract control (read-only).
CONTRACT_TIMEOUT = 10 * 60
# reference-gate (CHG-0961): publish_exam's reference gates (T7/T8 with the
# registration the route will write) and the T40's, on req-1338's real lots
# with a synthetic failing reference and a verified public proposal, plus the
# T40 selection on historical ranges, in a disposable clone, offline.
REFERENCE_GATE_TIMEOUT = 15 * 60
# native-precheck (CHG-0963): the side's native_precheck.py with the public
# envelope of req1338backend2's attempt 2 against its registered base, in a
# disposable clone, with the examiner's environment; no exam is ever loaded.
PRECHECK_TIMEOUT = 22 * 60
# shadow-proposal (CHG-1032): the same precheck on a shadow envelope (Claude,
# for a lot GPT programs), assigned to Claude only inside the process, plus the
# real lane's refusal; closed facts, no exam (that leg is the owner's call).
SHADOW_TIMEOUT = 23 * 60
# retire-trigger (CHG-0965): the side's E2 retire trigger and stage watchdog
# replayed on req-1338's real events (GitHub read with the job's read-only
# token as of a past moment; every write recorded, none sent).
RETIRE_TRIGGER_TIMEOUT = 10 * 60
# early-t40 (CHG-1018): the side's early T40 of a registration draft (CHG-1017)
# on req-1364's real draft #1375, the Train's approval and fallback, the E2
# retire trigger and the H_REPORT attribution (read-only token, GitHub as of
# 15/12, every write recorded, none sent).
EARLY_T40_TIMEOUT = 10 * 60
# clean-label (CHG-1201): the side's Policy C (evaluate_human_labeled) on an
# owner's ready-to-merge label of a PR that is clean but started no Train,
# replayed on #1567 (21/12/2026) and two controls (read-only token, GitHub as
# of each real moment, every write recorded, none sent).
CLEAN_LABEL_TIMEOUT = 5 * 60
# destination-gate (CHG-1219): the side's destination gate on real request
# issues, labels added in memory only; GET with the job's read-only token.
DESTINATION_GATE_TIMEOUT = 5 * 60
# wake-ready (CHG-1154): the side's programmer wake step (lf-lot-ready) on the
# real req1571frontend4 at its CP3.6 runs of 22/12/2026 (read-only token,
# GitHub as of each moment, main at the registration's merge, every label
# write recorded, none sent).
WAKE_READY_TIMEOUT = 5 * 60
# verified-delivery (CHG-1326): the side's Worker step replayed on the files of
# real runs that passed (read-only token), and two cases that must stop. A ref
# without the delivery control, a case with another result or, in a dispatch, a
# run whose artifacts expired fails the rehearsal.
VERIFIED_DELIVERY_TIMEOUT = 15 * 60
# reference-lot (CHG-1202): the side's registration of req-1571's Home lot by
# exact reference (CHG-1049) on main, through the original Worker up to and
# including its visible commands, with a synthetic proposal (no exam).
# CHG-1203: every visible command to the last one (two Worker runs when the
# visual suite stops the first), each within its own timeout.
REFERENCE_LOT_TIMEOUT = 35 * 60
# blocked-lot (CHG-0966): the side's Worker gates and sweep R1 recovery for
# the real lots of BLOCKED requests (req-1323, req-1306) and an open one
# (req-1338), with the job's read-only token; notice and dispatch recorded.
BLOCKED_LOT_TIMEOUT = 10 * 60
# write-scope (CHG-0967): the side's T7 on real requests (req-1338's text as a
# new request, req-1201's, a reserved key misused in the clone only), the
# PG-10 packet and R1's resume probe. Lot planning needs the disposable
# selector (SELECTOR_KINDS).
WRITE_SCOPE_TIMEOUT = 20 * 60
# std-baseline (CHG-0936): the C9 baseline step on a given commit (the
# "request" field: a commit of this repository) with the side's standards
# tools; its pinned JSX parser is installed by the side job (jsx output).
STD_BASELINE_TIMEOUT = 15 * 60
JSX_KINDS = ("std-baseline",)
# ficha-decision (CHG-0952): the brake with real cases through the side's T7
# (req-1323's ficha stops with the PG-10 packet, req-1201's does not) and R1's
# resume after a synthetic ficha PR, in a disposable clone, offline.
FICHA_DECISION_TIMEOUT = 15 * 60
# technical-profile (CHG-0954): D15 with real cases through the side's code
# (req-1201 regenerated at its admission commit, its text as a new request
# with and without the profile, R1's resume), in a disposable clone, offline.
TECHNICAL_PROFILE_TIMEOUT = 15 * 60
# ficha-deferred (owner decision 14/12/2026): deferred ficha items with real
# cases through the side's T7 (req-1323's ficha deferring MFA in a disposable
# clone: incoherent, still stopped by the lockout, resolved with lots; req-1201
# unchanged and regenerated at its admission commit). Lot planning needs the
# disposable selector (SELECTOR_KINDS).
FICHA_DEFERRED_TIMEOUT = 20 * 60
# audit-ficha-brecha (CHG-0917): synthetic audit findings and owner closures
# through the side's T7 finding policy and report validator (throwaway repo).
AUDIT_FICHA_TIMEOUT = 10 * 60
# exam-withdrawal (CHG-0919): owner withdrawal of an exam not derivable from
# the ficha through E2 and T32 (throwaway repo, synthetic task and hashes).
WITHDRAWAL_TIMEOUT = 10 * 60
CASE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
NOTES = re.compile(r"[^\x00-\x1f\x7f`<>|]{0,300}")
# CHG-1216: the stops a case may declare as its expected result. Only the
# rehearsed code's own outcomes: a T7 block with its code, a rehearsal that
# stopped at a named step, a canary's verdict. An error, a missing report or a
# missing quota is never declarable.
EXPECTED_STOP = re.compile(r"T7_BLOCKED:[A-Z0-9_]{1,80}|STOPPED_AT:[A-Za-z0-9_]{1,80}"
                           r"|CHROMIUM_CANARY:[A-Za-z0-9_.:/-]{1,160}")
EXPECT_STOP_TOKEN = re.compile(r"(base|ref|both)=(" + EXPECTED_STOP.pattern + r")")
MAX_EXPECT_STOP = 4
MAX_TESTS = 60
MAX_CALLS = 3000
DEFAULT_MAX_CALLS = 1300
QUOTA_MARGIN = 200
REGISTRY_MIN_QUOTA = 100
TIMEOUT = 600
FLYWAY_TIMEOUT = 900
SLUG = "req-990001"
SELF_TEST = Path(__file__).with_name("self_test_cases.json")
# Same guard as generate_chain.DATA_VISIBLE_GUARD and data_flyway_restart.GUARD
# (test_route_rehearsal pins all three as identical).
GUARD = (
    "DO $lf_guard$ BEGIN "
    "IF current_database() NOT IN ('pilot','lf_ci') OR current_user <> 'pilot' "
    "OR inet_server_addr() IS NULL THEN "
    "RAISE EXCEPTION 'LF_DATA_VISIBLE_DATABASE_UNTRUSTED'; "
    "END IF; END $lf_guard$")
TOKEN_ENV = ("GH_TOKEN", "GITHUB_TOKEN", "LF_GH_READ_TOKEN",
             "ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN")


class Rejected(Exception):
    """A typed refusal, raised before anything runs."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --------------------------------------------------------------------- plan

def git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL)
    if check and done.returncode != 0:
        raise Rejected("REHEARSAL_GIT_FAILED")
    return done.stdout.strip() if done.returncode == 0 else ""


def resolve_ref(repo: Path, value: str, field: str) -> str:
    """A branch of this repository or a commit on one of its branches; never a fork."""
    value = (value or "").strip()
    if not value:
        raise Rejected(f"REHEARSAL_{field}_MISSING")
    if ":" in value or value.startswith(("refs/pull/", "pull/")) or "/pull/" in value:
        raise Rejected(f"REHEARSAL_{field}_FORK")
    if SHA_INPUT.fullmatch(value):
        commit = git(repo, "rev-parse", "--verify", "--quiet", f"{value}^{{commit}}", check=False)
        if not SHA40.fullmatch(commit):
            raise Rejected(f"REHEARSAL_{field}_NOT_IN_REPO")
        if not git(repo, "branch", "-r", "--contains", commit, check=False):
            raise Rejected(f"REHEARSAL_{field}_NOT_IN_REPO")
        return commit
    if value.startswith("refs/heads/"):
        value = value[len("refs/heads/"):]
    if value.startswith("-") or not BRANCH.fullmatch(value) or value.endswith((".", "/")):
        raise Rejected(f"REHEARSAL_{field}_INVALID")
    commit = git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{value}^{{commit}}",
                 check=False)
    if not SHA40.fullmatch(commit):
        raise Rejected(f"REHEARSAL_{field}_NOT_IN_REPO")
    return commit


def resolve_base(repo: Path, value: str) -> str:
    """The base is a main commit (trusted code): empty means main now."""
    value = (value or "").strip()
    main = git(repo, "rev-parse", "--verify", "refs/remotes/origin/main^{commit}")
    if not value:
        return main
    if not SHA_INPUT.fullmatch(value):
        raise Rejected("REHEARSAL_BASE_INVALID")
    commit = git(repo, "rev-parse", "--verify", "--quiet", f"{value}^{{commit}}", check=False)
    if not SHA40.fullmatch(commit):
        raise Rejected("REHEARSAL_BASE_INVALID")
    done = subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", commit, main],
                          capture_output=True, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise Rejected("REHEARSAL_BASE_NOT_ON_MAIN")
    return commit


def parse_expect_stop(raw) -> list[dict]:
    """CHG-1216: the stops declared as the case's expected result, per side.
    A self-test case lists {"side", "stop"}; a dispatch gives "side=STOP"
    tokens (side base, ref or both)."""
    if raw in (None, "", []):
        return []
    if isinstance(raw, str):
        tokens = raw.split()
        if len(tokens) > MAX_EXPECT_STOP:
            raise Rejected("REHEARSAL_EXPECT_STOP_INVALID")
        rows = []
        for token in tokens:
            match = EXPECT_STOP_TOKEN.fullmatch(token)
            if not match:
                raise Rejected("REHEARSAL_EXPECT_STOP_INVALID")
            sides = ("base", "ref") if match.group(1) == "both" else (match.group(1),)
            rows += [{"side": side, "stop": match.group(2)} for side in sides]
    elif isinstance(raw, list):
        rows = raw
    else:
        raise Rejected("REHEARSAL_EXPECT_STOP_INVALID")
    if len(rows) > 2 * MAX_EXPECT_STOP or any(
            not isinstance(r, dict) or set(r) != {"side", "stop"} or r["side"] not in ("base", "ref")
            or not isinstance(r["stop"], str) or not EXPECTED_STOP.fullmatch(r["stop"]) for r in rows):
        raise Rejected("REHEARSAL_EXPECT_STOP_INVALID")
    if len({r["side"] for r in rows}) != len(rows):
        raise Rejected("REHEARSAL_EXPECT_STOP_INVALID")     # one expected stop per side
    return [{"side": r["side"], "stop": r["stop"]} for r in rows]


def build_case(repo: Path, raw: dict, case_id: str = "dispatch") -> dict:
    """Validate one case; every field has a strict pattern, checked before anything runs."""
    if not CASE_ID.fullmatch(case_id):
        raise Rejected("REHEARSAL_CASE_ID_INVALID")
    kind = (raw.get("kind") or "").strip()
    if kind not in KINDS:
        raise Rejected("REHEARSAL_KIND_UNKNOWN")
    notes = raw.get("notes") or ""
    if not NOTES.fullmatch(notes):
        raise Rejected("REHEARSAL_NOTES_INVALID")
    try:
        max_calls = int(str(raw.get("max_calls") or DEFAULT_MAX_CALLS).strip())
    except ValueError:
        raise Rejected("REHEARSAL_MAX_CALLS_INVALID") from None
    if not 1 <= max_calls <= MAX_CALLS:
        raise Rejected("REHEARSAL_MAX_CALLS_INVALID")
    case = {"id": case_id, "kind": kind, "ref_input": (raw.get("ref") or "").strip(),
            "ref_sha": resolve_ref(repo, raw.get("ref") or "", "REF"),
            "base_sha": resolve_base(repo, raw.get("base") or ""), "notes": notes,
            "max_calls": max_calls, "request": "", "tests": [], "undo": "", "undo_from_sha": "",
            "main_sha": "", "expect": raw.get("expect") or [],
            "expect_stop": parse_expect_stop(raw.get("expect_stop"))}
    if (raw.get("main") or "").strip():
        if kind not in T7_KINDS:
            raise Rejected("REHEARSAL_MAIN_NOT_APPLICABLE")
        case["main_sha"] = resolve_base(repo, raw["main"])
    if kind in T7_KINDS + ("context-split",):
        request = (raw.get("request") or "").strip()
        if not request:
            raise Rejected("REHEARSAL_REQUEST_MISSING")
        if not REQUEST.fullmatch(request):
            raise Rejected("REHEARSAL_REQUEST_INVALID")
        case["request"] = request
    date = (raw.get("request_date") or "").strip()
    if date:
        if kind not in DATE_KINDS:
            raise Rejected("REHEARSAL_DATE_NOT_APPLICABLE")
        if date == "now":
            date = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if not REQUEST_DATE.fullmatch(date):
            raise Rejected("REHEARSAL_DATE_INVALID")
        case["request_date"] = date
    visual = (raw.get("visual_spec") or "").strip()
    if visual:
        if kind not in DATE_KINDS:
            raise Rejected("REHEARSAL_VISUAL_NOT_APPLICABLE")
        if not VISUAL_SPEC.fullmatch(visual):
            raise Rejected("REHEARSAL_VISUAL_INVALID")
        case["visual_spec"] = visual
    if kind == "context-budget":
        tokens = (raw.get("request") or "").split()
        if not tokens:
            raise Rejected("REHEARSAL_REQUEST_MISSING")
        if len(tokens) > MAX_CONTEXT_TOKENS or any(not CONTEXT_TOKEN.fullmatch(t) for t in tokens):
            raise Rejected("REHEARSAL_REQUEST_INVALID")
        case["request"] = " ".join(dict.fromkeys(tokens))
    if kind in T9_KINDS:
        tokens = (raw.get("request") or "").split()
        if not tokens:
            raise Rejected("REHEARSAL_REQUEST_MISSING")
        if len(tokens) > 4 or not all(T9_REQUEST.fullmatch(t) for t in tokens):
            raise Rejected("REHEARSAL_REQUEST_INVALID")
        case["request"] = " ".join(dict.fromkeys(tokens))
    if kind == "suites-diff":
        tests = (raw.get("tests") or "").split()
        if not tests:
            raise Rejected("REHEARSAL_TESTS_MISSING")
        if len(tests) > MAX_TESTS or any(not TEST.fullmatch(t) for t in tests):
            raise Rejected("REHEARSAL_TESTS_INVALID")
        case["tests"] = sorted(set(tests))
    if kind == "data-flyway":
        undo = (raw.get("undo") or "").strip()
        if not undo:
            raise Rejected("REHEARSAL_UNDO_MISSING")
        if not UNDO.fullmatch(undo):
            raise Rejected("REHEARSAL_UNDO_INVALID")
        case["undo"] = undo
        if (raw.get("undo_ref") or "").strip():
            case["undo_from_sha"] = resolve_ref(repo, raw["undo_ref"], "UNDO_REF")
    if kind == "std-baseline":
        case["request"] = resolve_ref(repo, raw.get("request") or "", "TARGET")
    if kind == "shadow-proposal":
        request = " ".join((raw.get("request") or "").split())
        if not request:
            raise Rejected("REHEARSAL_REQUEST_MISSING")
        if not SHADOW_REQUEST.fullmatch(request):
            raise Rejected("REHEARSAL_REQUEST_INVALID")
        case["request"] = request
    if not isinstance(case["expect"], list) or any(
            isinstance(e, dict) and "note" in e and (e["note"] is not True or "fact" not in e or "side" not in e)
            for e in case["expect"]):
        raise Rejected("REHEARSAL_EXPECT_INVALID")
    return case


def plan(repo: Path, environ: dict) -> list[dict]:
    event = environ.get("GITHUB_EVENT_NAME", "")
    if event == "pull_request":
        rows = json.loads(SELF_TEST.read_text("utf-8"))
        if rows.get("schema_version") != "LF_ROUTE_REHEARSAL_SELF_TEST_V1":
            raise Rejected("REHEARSAL_SELF_TEST_INVALID")
        return [build_case(repo, row, row.get("id", "")) for row in rows["cases"]]
    if event != "workflow_dispatch":
        raise Rejected("REHEARSAL_EVENT_INVALID")
    # The workflow definition and this tool must be main's, not a branch's.
    if environ.get("GITHUB_REF") != "refs/heads/main":
        raise Rejected("REHEARSAL_WORKFLOW_NOT_FROM_MAIN")
    raw = {k: environ.get("INPUT_" + k.upper(), "") for k in
           ("ref", "base", "kind", "request", "tests", "undo", "undo_ref", "max_calls", "notes",
            "request_date", "visual_spec", "expect_stop")}
    return [build_case(repo, raw)]


def write_outputs(values: dict) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    lines = "".join(f"{k}={v}\n" for k, v in values.items())
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(lines)
    else:
        sys.stdout.write(lines)


def cmd_plan(_args) -> int:
    try:
        cases = plan(ROOT, dict(os.environ))
    except Rejected as exc:
        print(f"::error title=Ensayo rechazado::{exc.code}")
        print(json.dumps({"status": "REHEARSAL_REJECTED", "code": exc.code}))
        return 2
    sides = [c for c in cases if c["kind"] != "data-flyway" and c["kind"] not in EXAMINER_KINDS
             and c["kind"] not in CHROMIUM_KINDS and c["kind"] not in PRECHECK_KINDS
             and c["kind"] not in VARIANT_PATH_KINDS]
    flyway = [c for c in cases if c["kind"] == "data-flyway"]
    examiner = [c for c in cases if c["kind"] in EXAMINER_KINDS + PRECHECK_KINDS + VARIANT_PATH_KINDS]
    chromium = [c for c in cases if c["kind"] in CHROMIUM_KINDS]
    write_outputs({"side_cases": json.dumps(sides, separators=(",", ":")),
                   "flyway_cases": json.dumps(flyway, separators=(",", ":")),
                   "examiner_cases": json.dumps(examiner, separators=(",", ":")),
                   "chromium_cases": json.dumps(chromium, separators=(",", ":")),
                   "all_cases": json.dumps(cases, separators=(",", ":"))})
    for case in cases:
        print(json.dumps({"status": "REHEARSAL_PLANNED", "id": case["id"], "kind": case["kind"],
                          "base": case["base_sha"], "ref": case["ref_sha"]}))
    return 0


# ------------------------------------------------------------------ prepare

def side_sha(case: dict, label: str) -> str:
    return case["base_sha"] if label == "base" else case["ref_sha"]


def runs_side(case: dict, label: str) -> bool:
    return not (case["kind"] == "data-flyway" and label == "base")


def cmd_prepare(args) -> int:
    case = json.loads(os.environ["REHEARSAL_CASE"])
    tree = Path(args.tree)
    if not runs_side(case, args.label):
        write_outputs({"run": "false", "selector": "false", "jsx": "false"})
        return 0
    if tree.exists():
        raise SystemExit("REHEARSAL_TREE_EXISTS")
    git(ROOT, "worktree", "add", "--detach", str(tree), side_sha(case, args.label))
    if case["kind"] == "data-flyway" and case["undo_from_sha"]:
        body = subprocess.run(["git", "-C", str(ROOT), "show", f"{case['undo_from_sha']}:{case['undo']}"],
                              capture_output=True, stdin=subprocess.DEVNULL)
        if body.returncode != 0:
            raise SystemExit("REHEARSAL_UNDO_NOT_IN_UNDO_REF")
        (tree / case["undo"]).write_bytes(body.stdout)
    jsx = case["kind"] in JSX_KINDS and (tree / "standards/tools/jsx/package-lock.json").is_file()
    write_outputs({"run": "true", "selector": str(case["kind"] in SELECTOR_KINDS).lower(),
                   "jsx": str(jsx).lower()})
    return 0


# --------------------------------------------------------------------- side

def clean_env(token: str = "") -> dict:
    env = {k: v for k, v in os.environ.items() if k not in TOKEN_ENV}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    if token:
        env["GH_TOKEN"] = token
        env["LF_GH_READ_TOKEN"] = token
    return env


def execute(argv: list[str], cwd: Path, env: dict, timeout: int = TIMEOUT,
            keep: re.Pattern | None = None) -> dict:
    """``keep`` (CHG-1200): also the whole lines of stderr it matches, not only its tail."""
    started = time.monotonic()
    try:
        done = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True,
                              timeout=timeout, stdin=subprocess.DEVNULL)
        rc, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired as exc:
        rc, out, err = "TIMEOUT", (exc.stdout or b"").decode("utf-8", "replace") if isinstance(
            exc.stdout, bytes) else (exc.stdout or ""), "REHEARSAL_TIMEOUT"
    result = {"rc": rc, "stdout_tail": out[-4000:], "stderr_tail": (err or "")[-4000:],
              "seconds": round(time.monotonic() - started, 1)}
    if keep is not None:
        result["kept_lines"] = [x for x in (err or "").splitlines() if keep.match(x)][:200]
    return result


def last_json(text: str):
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def quota(token: str) -> int | None:
    """Remaining core calls of the token (GET /rate_limit does not count)."""
    if not token:
        return None
    done = subprocess.run(["gh", "api", "rate_limit"], capture_output=True, text=True,
                          env=clean_env(token), stdin=subprocess.DEVNULL, timeout=60)
    try:
        return int(json.loads(done.stdout)["resources"]["core"]["remaining"])
    except (ValueError, KeyError, TypeError):
        return None


def t7_side(tree: Path, case: dict, sha: str) -> dict:
    sys.path.insert(0, str(ROOT))
    from pilot.config.project_config import storage_path   # the tree's own storage layout
    folder = storage_path("requests_root", root=tree) / SLUG
    if folder.exists():
        return {"status": "REHEARSAL_SLUG_TAKEN"}
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(case["request"] + "\n", "utf-8")
    (folder / "request_meta.json").write_text(json.dumps(
        {"author": "rehearsal", "date": case.get("request_date") or T7_DATE, "issue": 1},
        indent=2) + "\n", "utf-8")
    # CHG-1200: only a case with a date or a synthetic visual spec says more.
    extended = bool(case.get("request_date") or case.get("visual_spec"))
    visual = visual_side(tree, case) if case.get("visual_spec") else None
    run = execute([sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/t7_entry.py",
                   "--root", ".", "--request-id", SLUG, "--base-head-sha", sha], tree, clean_env(),
                  keep=T7_ROUTE_LINE if extended else None)
    result = {"command": run, "status": "T7_BLOCKED" if run["rc"] != 0 else "T7_DONE"}
    blocked = re.findall(r"T7_BLOCKED:([A-Z0-9_]+)", run["stderr_tail"])
    if blocked:
        result["blocked"] = blocked[-1]
    value = last_json(run["stdout_tail"]) if run["rc"] == 0 else None
    if isinstance(value, dict):
        result["status"] = value.get("status", result["status"])
    lots_path, reuse_path = folder / "lots.json", folder / "reuse_assessment.json"
    lots = json.loads(lots_path.read_text("utf-8")).get("lots", []) if lots_path.is_file() else []
    result["lots"] = sorted(({"area": lot.get("area"), "write_paths": sorted(lot.get("write_paths") or []),
                              "requirement_ids": sorted(lot.get("requirement_ids") or []),
                              "data_lot_migration": lot.get("data_lot_migration"),
                              "data_visible": lot.get("data_visible")} for lot in lots),
                            key=lambda x: (str(x["area"]), x["write_paths"]))
    reuse = json.loads(reuse_path.read_text("utf-8")) if reuse_path.is_file() else {}
    result["reuse"] = {row.get("requirement_id"): row.get("decision")
                       for row in reuse.get("obligations") or [] if isinstance(row, dict)}
    result["facts"] = {"status": result["status"], "lots_count": len(result["lots"]),
                       "areas": sorted({str(x["area"]) for x in result["lots"]}),
                       "write_paths": sorted({p for x in result["lots"] for p in x["write_paths"]}),
                       "blocked": result.get("blocked", "")}
    if extended:
        result["facts"].update(
            request_date=case.get("request_date") or T7_DATE,
            lot_ids=[lot.get("id") for lot in lots],
            context=[x for x in run.get("kept_lines", []) if x.startswith(("T7_CONTEXT_", "T7_UX"))])
        if visual is not None:
            result["facts"]["visual"] = {k: visual.get(k) for k in ("status", "per", "criteria", "spec_bytes",
                                                                    "login_spec_bytes")}
    return result


def visual_side(tree: Path, case: dict) -> dict:
    """CHG-1200: the synthetic visual spec of the request's ficha, in the tree only."""
    import tempfile
    size = case["visual_spec"].split(":", 1)[1] if ":" in case["visual_spec"] else "auto"
    out = Path(tempfile.mkdtemp(prefix="lf-visual-")) / "visual_spec_facts.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("synthetic_visual_spec.py")),
                   str(tree), "request=" + case["request"], size, str(out)], tree, clean_env())
    return json.loads(out.read_text("utf-8")) if out.is_file() else {
        "status": "VISUAL_SYNTHETIC_FAILED:NO_REPORT", "rc": run["rc"]}


def context_split_side(tree: Path, case: dict, out_dir: Path) -> dict:
    """CHG-1200: the side's context measure and split in T7, CP3.6 and the
    CP3.4 net (context_split_rehearsal.py), offline, in disposable clones."""
    report, case_file = out_dir / "context_split.json", out_dir / "context_split_case.json"
    case_file.write_text(json.dumps(case, ensure_ascii=False), "utf-8")
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("context_split_rehearsal.py")),
                   str(tree), str(case_file), str(report)], tree, clean_env(), timeout=CONTEXT_SPLIT_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_CONTEXT_SPLIT_NO_REPORT",
        "facts": {"status": "REHEARSAL_CONTEXT_SPLIT_NO_REPORT"}}
    value["command"] = run
    return value


def pinned_main(tree: Path, case: dict):
    """CHG-0953: the main the side's T7 sees, pinned for the run (or live)."""
    from contextlib import contextmanager

    @contextmanager
    def pin():
        main = case.get("main_sha") or ""
        if not main:
            yield "LIVE"
            return
        if not SHA40.fullmatch(main):
            raise Rejected("REHEARSAL_BASE_INVALID")
        before = git(tree, "rev-parse", "--verify", "--quiet", MAIN_REF, check=False)
        git(tree, "update-ref", MAIN_REF, main)
        try:
            yield main
        finally:
            if before:
                git(tree, "update-ref", MAIN_REF, before)
            else:
                git(tree, "update-ref", "-d", MAIN_REF)
    return pin()


def remark_side(tree: Path, case: dict, sha: str, out_dir: Path) -> dict:
    """CHG-0922: the side's registry re-marked offline with its own code
    (registry_remark.py, in the throwaway tree), then t7-dry on that tree."""
    report = out_dir / "remark.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("registry_remark.py")),
                   str(tree), str(report)], tree, clean_env(), timeout=REMARK_TIMEOUT)
    remark = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_REMARK_NO_REPORT"}
    if remark.get("status") != "REMARK_DONE":
        return {"status": "REHEARSAL_REMARK_FAILED", "remark_command": run,
                "facts": {"status": "REHEARSAL_REMARK_FAILED", **{f"remark_{k}": v for k, v in remark.items()}}}
    value = t7_side(tree, case, sha)
    value["remark_command"] = run
    value["facts"].update({f"remark_{k}": v for k, v in remark.items() if k != "status"})
    return value


def suites_side(tree: Path, case: dict, out_dir: Path) -> dict:
    present = [t for t in case["tests"] if (tree / t).is_file()]
    missing = [t for t in case["tests"] if t not in present]
    report = out_dir / "junit.xml"
    result = {"missing": missing, "failed": [], "passed_count": 0}
    if not present:
        result["status"] = "REHEARSAL_TESTS_ABSENT"
    else:
        run = execute([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                       f"--junitxml={report}", *present], tree, clean_env())
        result["command"] = run
        if not report.is_file():
            result["status"] = "REHEARSAL_PYTEST_NO_REPORT"
        else:
            failed, passed = [], 0
            for case_el in ET.parse(report).getroot().iter("testcase"):
                name = f"{case_el.get('classname')}::{case_el.get('name')}"
                if case_el.find("failure") is not None or case_el.find("error") is not None:
                    failed.append(name)
                elif case_el.find("skipped") is None:
                    passed += 1
            result.update(status="REHEARSAL_SUITES_DONE", failed=sorted(failed), passed_count=passed)
    result["facts"] = {"status": result["status"], "failed_count": len(result["failed"]),
                       "missing_count": len(missing)}
    return result


def registry_side(tree: Path, case: dict, token: str) -> dict:
    remaining = quota(token)
    if remaining is None or remaining < REGISTRY_MIN_QUOTA:
        return {"status": "REHEARSAL_QUOTA_INSUFFICIENT", "quota_before": remaining,
                "facts": {"status": "REHEARSAL_QUOTA_INSUFFICIENT"}}
    run = execute([sys.executable, "-m", "pilot.workflow_entrypoint",
                   "pilot/orchestrator/implemented_registry.py", "--main-sha", case["base_sha"], "--write"],
                  tree, clean_env(token))
    target = tree / "pilot/registry/implemented.json"
    entries = json.loads(target.read_text("utf-8")).get("entries", []) if (
        run["rc"] == 0 and target.is_file()) else []
    status = "REHEARSAL_REGISTRY_DONE" if run["rc"] == 0 else "REHEARSAL_REGISTRY_BLOCKED"
    after = quota(token)
    return {"status": status, "command": run, "at": case["base_sha"], "entries": entries,
            "quota_before": remaining, "quota_after": after,
            "facts": {"status": status, "entries": len(entries),
                      "attested": sum(e.get("status") == "ATTESTED" for e in entries),
                      "calls_used": (remaining - after) if after is not None else None}}


def sweep_side(tree: Path, case: dict, token: str, label: str, out_dir: Path) -> dict:
    if not token:
        status = "SKIPPED_NO_READER_APP" if label == "base" else "REHEARSAL_TOKEN_MISSING"
        return {"status": status, "facts": {"status": status}}
    remaining = quota(token)
    if remaining is None or remaining < case["max_calls"] + QUOTA_MARGIN:
        return {"status": "REHEARSAL_QUOTA_INSUFFICIENT", "quota_before": remaining,
                "facts": {"status": "REHEARSAL_QUOTA_INSUFFICIENT"}}
    # CHG-1212: both sides sweep the same main (the base commit, on main and
    # with its own main CI); only the code differs. Before, the ref side swept
    # its own commit as if it were main, which has no main CI: the sweep
    # stopped at WAITING_MAIN_CI after one call and compared nothing.
    sha = case["base_sha"]
    report = out_dir / "sweep.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("dry_sweep.py")), str(tree), sha,
                   str(report), str(case["max_calls"])], tree, clean_env(token), timeout=25 * 60)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_SWEEP_NO_REPORT"}
    after = quota(token)
    totals = re.findall(r"API_CALLS:TOTAL[^0-9]*([0-9]+)", run["stdout_tail"] + run["stderr_tail"])
    value.update(command=run, quota_before=remaining, quota_after=after)
    value["facts"] = {"status": value.get("status"), "api_calls_total": value.get("api_calls_total"),
                      "api_calls_total_line": int(totals[-1]) if totals else None,
                      "gh_calls": value.get("gh_calls"),
                      "writes_intercepted": len(value.get("writes_intercepted") or []),
                      "writes_executed": value.get("writes_executed", 0),
                      "calls_used": (remaining - after) if after is not None else None,
                      "sweep_main": sha, "sweep_finished": sweep_finished(value)}
    return value


# CHG-1212: what process() returns, alone, when it stops before sweeping.
SWEEP_GATE_STATUSES = frozenset({"WAITING_MAIN_CI", "GITHUB_CI_ATASCADO", "IGNORED_SOURCE_EVENT"})


def sweep_finished(value: dict) -> bool:
    """CHG-1212: the side swept main to the end: dry_sweep finished without a
    crash or the call cap, and process() went past its main CI gate (a lone
    gate status means it compared nothing)."""
    if value.get("status") != "REHEARSAL_SWEEP_DONE" or value.get("error"):
        return False
    outcomes = value.get("outcomes")
    if not isinstance(outcomes, list):
        return False
    return not (len(outcomes) == 1 and isinstance(outcomes[0], dict)
                and outcomes[0].get("status") in SWEEP_GATE_STATUSES)


def sweep_unfinished(case: dict, sides: dict) -> list[str]:
    """CHG-1212: the sweep-dry sides that did not finish the sweep, so the
    rehearsal compared nothing there. The base side may skip without the reader
    App only in the PR self-test (no secrets there); a dispatch needs both."""
    unfinished = []
    for label in ("base", "ref"):
        facts = (sides.get(label) or {}).get("facts")
        if not isinstance(facts, dict):
            continue                    # a missing side already fails
        if (label == "base" and case.get("id") != "dispatch"
                and facts.get("status") == "SKIPPED_NO_READER_APP"):
            continue
        if facts.get("sweep_finished") is not True:
            unfinished.append(label)
    return unfinished


def side_stop(kind: str, side: dict) -> tuple[str, bool] | None:
    """CHG-1216: why a side did not finish its rehearsal, or None when it did.

    Returns (stop, declarable). A declarable stop is an outcome of the rehearsed
    code (a T7 block with its code, a rehearsal stopped at a named step, a
    canary's verdict): it fails unless the case declares it as expected. Any
    other stop (an error, no report, no quota, a missing token, a broken
    environment, a T7 failure without a code) always fails."""
    facts = side.get("facts") if isinstance(side.get("facts"), dict) else {}
    status = facts.get("status") or side.get("status")
    if not isinstance(status, str) or not status:
        return ("REHEARSAL_STATUS_ABSENT", False)
    if kind in T7_KINDS:
        if status == "T7_BLOCKED":
            code = facts.get("blocked") or side.get("blocked") or ""
            return (f"T7_BLOCKED:{code}", True) if code else ("T7_BLOCKED:SIN_CODIGO", False)
        if status.startswith("REHEARSAL_") or status == "T7_DONE":
            # T7_DONE: T7 exited 0 without saying what it planned.
            return (status, False)
        return None                     # LOTS_PLANNED, REQUIRES_DECISION, ...: T7's own result
    if not status.endswith("_DONE"):
        return (status, False)
    if kind in ("variant-path", "rule-coverage") and facts.get("stopped_at"):
        return ("STOPPED_AT:" + str(facts["stopped_at"]), True)
    if kind in T9_KINDS:
        reports = facts.get("reports")
        if not isinstance(reports, dict) or not reports:
            return ("T9_NO_REPORTS", False)
        failed = sorted(f"{k}:{v}" for k, v in reports.items() if v != "REPORT_BUILT")
        if failed:
            return ("T9_REPORT_FAILED:" + ",".join(failed), False)
        for key in ("prepare_status", "close_status"):
            value = facts.get(key)
            if isinstance(value, str) and "_FAILED" in value:
                return (value, False)
    if kind == "chromium-pin":
        if facts.get("examiner_env_rc") != 0:
            return (f"CHROMIUM_ENV_RC:{facts.get('examiner_env_rc')}", False)
        missing = [who for who in ("examiner", "worker") if not facts.get(f"{who}_browser_version")]
        if missing:
            return ("CHROMIUM_PROBE_FAILED:" + ",".join(missing), False)
        canary = facts.get("frontend_canary")
        if not isinstance(canary, str) or canary.startswith("REHEARSAL_"):
            return (f"CHROMIUM_CANARY_NOT_RUN:{canary}", False)
        if canary != "EXAM_READY_TO_PUBLISH":
            return ("CHROMIUM_CANARY:" + canary, True)
    if kind == "data-flyway" and not facts.get("restart_status"):
        return ("REHEARSAL_FLYWAY_RESTART_NO_REPORT", False)
    return None


def unfinished_sides(case: dict, sides: dict) -> tuple[list[str], list[dict]]:
    """CHG-1216: the general rule. Every side that runs must finish its
    rehearsal; a stop fails the rehearsal unless the case declares it as the
    expected result for that side. sweep-dry keeps its own rule (CHG-1212).
    Returns the failing stops and one expectation row per declared stop."""
    declared = {row["side"]: row["stop"] for row in case.get("expect_stop") or []}
    failing, rows = [], []
    for label in ("base", "ref"):
        side = sides.get(label)
        if not runs_side(case, label) or side is None:
            continue                    # a missing side already fails
        stop = None if case["kind"] == "sweep-dry" else side_stop(case["kind"], side)
        if case["kind"] == "verified-delivery" and stop is None:
            code = verified_delivery_stop(case, label, side["facts"])
            stop = (code, False) if code else None
        if label in declared:
            actual = stop[0] if stop else "FINISHED"
            rows.append({"side": label, "expect_stop": declared[label], "actual": actual,
                         "ok": actual == declared[label]})
        if stop and not (stop[1] and declared.get(label) == stop[0]):
            failing.append(f"{label}={stop[0]}")
    return failing, rows


def t9_side(tree: Path, case: dict, token: str, out_dir: Path) -> dict:
    """CHG-1114: T9 in read-only with the side's code (t9_report_rehearsal.py)."""
    remaining = quota(token)
    if remaining is None or remaining < T9_MIN_QUOTA:
        return {"status": "REHEARSAL_QUOTA_INSUFFICIENT", "quota_before": remaining,
                "facts": {"status": "REHEARSAL_QUOTA_INSUFFICIENT"}}
    report = out_dir / "t9.json"
    env = clean_env(token)
    env["GITHUB_REPOSITORY"] = os.environ.get("GITHUB_REPOSITORY", "")
    env.pop("GITHUB_OUTPUT", None)
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("t9_report_rehearsal.py")), str(tree),
                   case["base_sha"], str(report), *case["request"].split()], tree, env, timeout=T9_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_T9_NO_REPORT"}
    after = quota(token)
    value.update(command=run, quota_before=remaining, quota_after=after)
    rows = value.get("requests") or {}
    prepare, close = value.get("prepare") or {}, value.get("close") or {}
    value["facts"] = {
        "status": value.get("status"), "code": value.get("code"),
        "reports": {k: v.get("status") for k, v in rows.items()},
        "report_digests": {k: v.get("json_digest") for k, v in rows.items()},
        "markdown_digests": {k: v.get("markdown_digest") for k, v in rows.items()},
        "report_seconds": {k: v.get("seconds") for k, v in rows.items()},
        "report_api_calls": {k: v.get("api_calls") for k, v in rows.items()},
        "prepare_status": prepare.get("status"), "prepare_seconds": prepare.get("seconds"),
        "prepare_reports": prepare.get("reports"),
        "close_status": close.get("status"), "closed_now": close.get("closed_now"),
        "close_writes": [f"{w['method']} {w['path']}" for w in close.get("writes_intercepted") or []],
        "closed_output": (close.get("output") or "").strip(),
        "calls_used": (remaining - after) if after is not None else None}
    return value


def context_side(tree: Path, case: dict, out_dir: Path) -> dict:
    """CHG-0893: each lot's registration and the vendored Worker's own count."""
    report = out_dir / "context.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("context_budget.py")), str(tree),
                   str(report), *case["request"].split()], tree, clean_env(), timeout=CONTEXT_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_CONTEXT_NO_REPORT", "facts": {"status": "REHEARSAL_CONTEXT_NO_REPORT"}}
    value["command"] = run
    return value


def reuse_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0913: the side's registration and Worker gate on reused files that
    an earlier lot of the same request changed (attested or not)."""
    report = out_dir / "reuse.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("reuse_attested.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=REUSE_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_REUSE_NO_REPORT", "facts": {"status": "REHEARSAL_REUSE_NO_REPORT"}}
    value["command"] = run
    return value


def ficha_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0915: the side's "ficha lista para programar" warning at T7, its
    notice, the lot's "no definido" list and the examiner brief."""
    report = out_dir / "ficha.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("ficha_readiness.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=FICHA_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_FICHA_NO_REPORT", "facts": {"status": "REHEARSAL_FICHA_NO_REPORT"}}
    value["command"] = run
    return value


def ficha_decision_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0952: the side's brake (REQUIRES_DECISION, PG-10 packet, R1 resume)."""
    report = out_dir / "ficha_decision.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("ficha_decision.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=FICHA_DECISION_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_FICHA_DECISION_NO_REPORT",
        "facts": {"status": "REHEARSAL_FICHA_DECISION_NO_REPORT"}}
    value["command"] = run
    return value


def technical_profile_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0954: the side's D15 (profile pinned by new requests, stop without it)."""
    report = out_dir / "technical_profile.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("technical_profile.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=TECHNICAL_PROFILE_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_TECHNICAL_PROFILE_NO_REPORT",
        "facts": {"status": "REHEARSAL_TECHNICAL_PROFILE_NO_REPORT"}}
    value["command"] = run
    return value


def ficha_deferred_side(tree: Path, out_dir: Path) -> dict:
    """Owner decision 14/12/2026: the side's handling of deferred ficha items."""
    report = out_dir / "ficha_deferred.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("ficha_deferred.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=FICHA_DEFERRED_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_FICHA_DEFERRED_NO_REPORT",
        "facts": {"status": "REHEARSAL_FICHA_DEFERRED_NO_REPORT"}}
    value["command"] = run
    return value


def contract_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0931: the side's exam-vs-contract control (publish and T40)."""
    report = out_dir / "contract.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("exam_contract.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=CONTRACT_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_CONTRACT_NO_REPORT", "facts": {"status": "REHEARSAL_CONTRACT_NO_REPORT"}}
    value["command"] = run
    return value


def reference_gate_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0961: the side's reference gates before publishing and its T40 selection."""
    report = out_dir / "reference_gate.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("reference_gate.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=REFERENCE_GATE_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_REFERENCE_GATE_NO_REPORT",
        "facts": {"status": "REHEARSAL_REFERENCE_GATE_NO_REPORT"}}
    value["command"] = run
    return value


def shadow_side(tree: Path, case: dict, out_dir: Path) -> dict:
    """CHG-1032: the side's precheck on a shadow envelope; closed facts."""
    task, commit = SHADOW_REQUEST.fullmatch(case["request"]).groups()
    report = out_dir / "shadow.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("shadow_rehearsal.py")), str(tree),
                   str(report), task, commit], tree, clean_env(), timeout=SHADOW_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_SHADOW_PROPOSAL_NO_REPORT",
        "facts": {"status": "REHEARSAL_SHADOW_PROPOSAL_NO_REPORT"}}
    value["command"] = run
    return value


def precheck_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0963: the side's uncharged precheck on a real envelope."""
    report = out_dir / "precheck.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("precheck_rehearsal.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=PRECHECK_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_NATIVE_PRECHECK_NO_REPORT",
        "facts": {"status": "REHEARSAL_NATIVE_PRECHECK_NO_REPORT"}}
    value["command"] = run
    return value


def retire_trigger_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-0965: the side's E2 retire trigger (failed registration rehearsal)
    and stage watchdog on req-1338's real events. Only the job's read-only
    GITHUB_TOKEN goes in (as GH_TOKEN); the driver never sends a write."""
    report = out_dir / "retire-trigger.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("retire_trigger_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=RETIRE_TRIGGER_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_RETIRE_TRIGGER_NO_REPORT",
        "facts": {"status": "REHEARSAL_RETIRE_TRIGGER_NO_REPORT"}}
    value["command"] = run
    return value


def early_t40_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-1018: the side's early T40 of a registration draft on req-1364's
    real draft #1375. Only the job's read-only GITHUB_TOKEN goes in (as
    GH_TOKEN); the driver never sends a write."""
    report = out_dir / "early-t40.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("early_t40_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=EARLY_T40_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_EARLY_T40_NO_REPORT",
        "facts": {"status": "REHEARSAL_EARLY_T40_NO_REPORT"}}
    value["command"] = run
    return value


def reference_lot_side(tree: Path, out_dir: Path) -> dict:
    """CHG-1202: req-1571's Home lot by reference through the original Worker
    and its visible commands, with the side's own registration code. The side
    tree is both the code and main's data (the plan and templates)."""
    report = out_dir / "reference-lot.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("reference_lot_worker.py")),
                   str(tree), str(tree), str(report), "--commands"], tree, clean_env(),
                  timeout=REFERENCE_LOT_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_REFERENCE_LOT_NO_REPORT",
        "facts": {"status": "REHEARSAL_REFERENCE_LOT_NO_REPORT"}}
    value["command"] = run
    return value


def clean_label_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-1201: the side's Policy C on real labels, as of their real moments.
    Only the job's read-only GITHUB_TOKEN goes in (as GH_TOKEN); the driver
    never sends a write."""
    report = out_dir / "clean-label.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("clean_label_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=CLEAN_LABEL_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_CLEAN_LABEL_NO_REPORT",
        "facts": {"status": "REHEARSAL_CLEAN_LABEL_NO_REPORT"}}
    value["command"] = run
    return value


def destination_gate_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-1219: the side's destination gate on real issues, labels in memory only.
    Only the job's read-only GITHUB_TOKEN goes in (as GH_TOKEN); GET only."""
    report = out_dir / "destination-gate.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("destination_gate_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=DESTINATION_GATE_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_DESTINATION_GATE_NO_REPORT",
        "facts": {"status": "REHEARSAL_DESTINATION_GATE_NO_REPORT"}}
    value["command"] = run
    return value


def wake_ready_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-1154: the side's wake step on the real req1571frontend4, as of its
    CP3.6 runs. Only the job's read-only GITHUB_TOKEN goes in (as GH_TOKEN);
    the driver never sends a write."""
    report = out_dir / "wake-ready.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("wake_ready_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=WAKE_READY_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_WAKE_READY_NO_REPORT",
        "facts": {"status": "REHEARSAL_WAKE_READY_NO_REPORT"}}
    value["command"] = run
    return value


def verified_delivery_side(tree: Path, case: dict, out_dir: Path, read_token: str = "") -> dict:
    """CHG-1326: the side's Worker step on the files real runs left. Only the
    job's read-only GITHUB_TOKEN goes in (as GH_TOKEN), and never to the step."""
    report = out_dir / "verified-delivery.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("verified_delivery_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=VERIFIED_DELIVERY_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_VERIFIED_DELIVERY_NO_REPORT",
        "facts": {"status": "REHEARSAL_VERIFIED_DELIVERY_NO_REPORT"}}
    value["command"] = run
    return value


def verified_delivery_stop(case: dict, label: str, facts: dict) -> str | None:
    """CHG-1326: why a finished verified-delivery side proves nothing or fails.
    The base may not have the control yet: its results are only recorded. The
    PR self-test goes on when GitHub no longer keeps the artifacts (90 days)."""
    if facts.get("status") != "REHEARSAL_VERIFIED_DELIVERY_DONE":
        return None                     # side_stop already says it
    if case.get("id") == "dispatch" and facts.get("expired") != []:
        return "DELIVERY_RUNS_EXPIRED"
    if facts.get("control") is not True:
        return "DELIVERY_CONTROL_ABSENT" if label == "ref" else None
    if facts.get("not_ok") != []:
        return "DELIVERY_NOT_AS_EXPECTED"
    return None


def blocked_lot_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-0966: a blocked lot of a BLOCKED request gets no attempt (Worker gates
    and the sweep's R1 recovery) on real requests. Only the job's read-only
    GITHUB_TOKEN goes in (as GH_TOKEN); the driver never sends a write."""
    report = out_dir / "blocked-lot.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("blocked_lot_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=BLOCKED_LOT_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_BLOCKED_LOT_NO_REPORT",
        "facts": {"status": "REHEARSAL_BLOCKED_LOT_NO_REPORT"}}
    value["command"] = run
    return value


def variant_path_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-0984: the path of a registration variant, end to end, on the real
    request (variant_path_rehearsal.py). Only the job's read-only GITHUB_TOKEN
    goes in (as GH_TOKEN); every write is recorded, none is sent."""
    report = out_dir / "variant-path.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("variant_path_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=VARIANT_PATH_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_VARIANT_PATH_NO_REPORT",
        "facts": {"status": "REHEARSAL_VARIANT_PATH_NO_REPORT"}}
    value["command"] = run
    return value


def rule_coverage_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-0937: the per-rule coverage of a new exam (exam_rule_coverage_rehearsal.py),
    with only the job's read-only GITHUB_TOKEN (as GH_TOKEN); nothing is sent."""
    report = out_dir / "rule-coverage.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("exam_rule_coverage_rehearsal.py")),
                   str(tree), str(report)], tree, env, timeout=VARIANT_PATH_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_RULE_COVERAGE_NO_REPORT",
        "facts": {"status": "REHEARSAL_RULE_COVERAGE_NO_REPORT"}}
    value["command"] = run
    return value


def write_scope_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0967: the ficha and the profile against what the lots may write;
    reserved key names (the side's T7, offline, in a disposable clone)."""
    report = out_dir / "write_scope.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("write_scope_rehearsal.py")),
                   str(tree), str(report)], tree, clean_env(), timeout=WRITE_SCOPE_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_WRITE_SCOPE_NO_REPORT",
        "facts": {"status": "REHEARSAL_WRITE_SCOPE_NO_REPORT"}}
    value["command"] = run
    return value


def std_baseline_side(tree: Path, case: dict, out_dir: Path) -> dict:
    """CHG-0936: baseline-check on the case's target commit with the side's
    standards tools (and its pinned JSX parser, when it has one)."""
    report = out_dir / "std_baseline.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("std_baseline.py")), str(tree),
                   case["request"], str(report)], tree, clean_env(), timeout=STD_BASELINE_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_STD_BASELINE_NO_REPORT", "facts": {"status": "REHEARSAL_STD_BASELINE_NO_REPORT"}}
    value["command"] = run
    return value


def derivation_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0916: the side's per-case derivation checks (publish and T40)."""
    report = out_dir / "derivation.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("exam_derivation.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=DERIVATION_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_DERIVATION_NO_REPORT", "facts": {"status": "REHEARSAL_DERIVATION_NO_REPORT"}}
    value["command"] = run
    return value


def audit_ficha_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0917: the side's T7 finding policy and report validator on
    synthetic findings that need a decision of the ficha."""
    report = out_dir / "audit_ficha.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("audit_ficha_brecha.py")), str(tree),
                   str(report)], tree, clean_env(), timeout=AUDIT_FICHA_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_AUDIT_FICHA_NO_REPORT", "facts": {"status": "REHEARSAL_AUDIT_FICHA_NO_REPORT"}}
    value["command"] = run
    return value


def withdrawal_side(tree: Path, out_dir: Path, read_token: str = "") -> dict:
    """CHG-0919: the side's owner-withdrawal path (E2 retire, policy C, T32).
    CHG-0928: only the job's read-only GITHUB_TOKEN goes in (as GH_TOKEN), for
    the H3 probe that reads the real attempt proofs; every other probe of the
    driver runs without it."""
    report = out_dir / "withdrawal.json"
    env = clean_env()
    if read_token:
        env["GH_TOKEN"] = read_token
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("exam_withdrawal.py")), str(tree),
                   str(report)], tree, env, timeout=WITHDRAWAL_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_WITHDRAWAL_NO_REPORT", "facts": {"status": "REHEARSAL_WITHDRAWAL_NO_REPORT"}}
    value["command"] = run
    return value


def parity_side(tree: Path, case: dict, out_dir: Path) -> dict:
    """CHG-0897: the examiner's rehearsal and the Worker's T40 control on the
    DATA canary lot, for main's canary exam and the ref's (both sides run
    the same two exams). Synthetic exams only (rule 4)."""
    exams = out_dir / "exams"
    for label, sha in (("clean-db", case["base_sha"]), ("worker-state", case["ref_sha"])):
        (exams / label).mkdir(parents=True, exist_ok=True)
        for name in ("exam.py", "trace.json"):
            body = subprocess.run(["git", "-C", str(ROOT), "show", f"{sha}:{CANARY_EXAM}/{name}"],
                                  capture_output=True, stdin=subprocess.DEVNULL)
            if body.returncode != 0:
                return {"status": "REHEARSAL_PARITY_EXAM_ABSENT",
                        "facts": {"status": "REHEARSAL_PARITY_EXAM_ABSENT"}}
            (exams / label / name).write_bytes(body.stdout)
    report = out_dir / "parity.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("exam_parity.py")), str(tree),
                   str(report), str(exams)], tree, clean_env(), timeout=PARITY_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_PARITY_NO_REPORT", "facts": {"status": "REHEARSAL_PARITY_NO_REPORT"}}
    value["command"] = run
    return value


def demo_login_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0908: the examiner's rehearsal and the Worker's T40 control on the
    BACKEND canary lot with an exam that logs in with the demo account after
    the visible commands (backend-package runs the tests on the same database)."""
    exams = out_dir / "exams" / "demo-login"
    exams.mkdir(parents=True, exist_ok=True)
    for name in ("exam.py", "trace.json"):
        (exams / name).write_bytes((DEMO_LOGIN_EXAM / name).read_bytes())
    report = out_dir / "parity.json"
    run = execute([sys.executable, "-I", str(Path(__file__).with_name("exam_parity.py")), str(tree),
                   str(report), str(exams.parent), "--canary", "BACKEND",
                   "--surefire-order", DEMO_LOGIN_ORDER], tree, clean_env(), timeout=PARITY_TIMEOUT)
    value = json.loads(report.read_text("utf-8")) if report.is_file() else {
        "status": "REHEARSAL_PARITY_NO_REPORT", "facts": {"status": "REHEARSAL_PARITY_NO_REPORT"}}
    value["command"] = run
    return value


def read_text(path: Path) -> str:
    try:
        return path.read_text("utf-8", "replace")
    except OSError:
        return ""


def probe_browser(python: str, browsers: str, tree: Path) -> dict:
    """This checkout's chromium_pin.py probe (the same pin for both sides):
    the installed build's hashes against chromium_pin.json and browser.version."""
    if not Path(python).is_file():
        return {"status": "REHEARSAL_PYTHON_ABSENT", "python": python}
    run = execute([python, "-I", str(ROOT / "pilot/orchestrator/chromium_pin.py"), "probe",
                   "--browsers", browsers], tree, clean_env(), timeout=300)
    return last_json(run["stdout_tail"]) or {"status": "REHEARSAL_PROBE_NO_REPORT", "command": run}


def chromium_side(tree: Path, out_dir: Path) -> dict:
    """CHG-0912: what the examiner's environment gives with Playwright's hosts
    blocked (the side's examiner_env.sh ran in the previous step) against the
    Worker's own install, then the FRONTEND canary in that environment."""
    rc_text = read_text(out_dir / "examiner_env.rc").strip()
    env_rc = int(rc_text) if rc_text.lstrip("-").isdigit() else None
    env_out = read_text(out_dir / "examiner_env.out").strip().splitlines()
    env_err = read_text(out_dir / "examiner_env.err")
    source = ("fallback" if "CHROMIUM_FALLBACK" in env_err else
              "mirror" if "this repository's copy" in env_err else
              "cdn" if "Playwright's CDN" in env_err else None)
    examiner = probe_browser(EXAMINER_PYTHON, EXAMINER_BROWSERS, tree)
    worker = probe_browser(WORKER_PYTHON, WORKER_BROWSERS, tree)
    canary = {"status": "REHEARSAL_CANARY_NOT_RUN"}
    if Path(LF_PYTHON).exists():
        run = execute([LF_PYTHON, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/exam_canary.py",
                       "--area", "FRONTEND", "--python", LF_PYTHON], tree, clean_env(), timeout=CANARY_TIMEOUT)
        canary = {**(last_json(run["stdout_tail"]) or {"status": "REHEARSAL_CANARY_NO_REPORT"}),
                  "rc": run["rc"], "seconds": run["seconds"]}
    same = (examiner.get("browser_version") is not None
            and examiner.get("browser_version") == worker.get("browser_version")
            and examiner.get("tree_sha256") is not None
            and examiner.get("tree_sha256") == worker.get("tree_sha256"))
    return {"status": "REHEARSAL_CHROMIUM_DONE", "examiner_env_stdout": env_out[-5:],
            "examiner_env_log": [l for l in env_err.splitlines() if "hromium" in l or "CHROMIUM" in l][-12:],
            "examiner": examiner, "worker": worker, "canary": canary,
            "facts": {"status": "REHEARSAL_CHROMIUM_DONE",
                      "cdn_blocked": read_text(out_dir / "cdn_blocked").strip() == "true",
                      "examiner_env_rc": env_rc, "examiner_env_code": env_out[-1] if env_out else None,
                      "chromium_source": source, "fallback_warned": source == "fallback",
                      "examiner_browser_version": examiner.get("browser_version"),
                      "worker_browser_version": worker.get("browser_version"),
                      "examiner_pin": examiner.get("status"), "worker_pin": worker.get("status"),
                      "same_browser": same, "frontend_canary": canary.get("status")}}


def flyway_side(tree: Path, case: dict) -> dict:
    undo = case["undo"]
    number = int(UNDO.fullmatch(undo).group(1))
    if not (tree / undo).is_file():
        return {"status": "REHEARSAL_UNDO_ABSENT", "facts": {"status": "REHEARSAL_UNDO_ABSENT",
                                                             "verdict": "FAIL"}}
    migrations = Path(undo).parent.parent / "migration"
    found = {}
    for path in (tree / migrations).glob("V*__*.sql"):
        match = re.fullmatch(r"V([1-9][0-9]*)__[a-z][a-z0-9_]*\.sql", path.name)
        if match and int(match.group(1)) <= number:
            found[int(match.group(1))] = (migrations / path.name).as_posix()
    if number not in found:
        return {"status": "REHEARSAL_MIGRATION_ABSENT",
                "facts": {"status": "REHEARSAL_MIGRATION_ABSENT", "verdict": "FAIL"}}
    chain = [found[k] for k in sorted(found)]
    # CHG-1216: a broken environment (no database, not the disposable one) is
    # not a result of the migrations: it stops the rehearsal, and fails it.
    probe = execute(["psql", "-X", "-v", "ON_ERROR_STOP=1", "-c", GUARD], tree, clean_env(), 60)
    if probe["rc"] != 0:
        return {"status": "REHEARSAL_FLYWAY_ENV_BROKEN", "probe": probe,
                "facts": {"status": "REHEARSAL_FLYWAY_ENV_BROKEN", "verdict": "FAIL"}}
    base = ["psql", "-X", "-v", "ON_ERROR_STOP=1", "-1", "-c", GUARD,
            "-c", "DROP SCHEMA IF EXISTS public CASCADE", "-c", "CREATE SCHEMA public"]
    files = lambda paths: [x for p in paths for x in ("-f", p)]  # noqa: E731
    env = clean_env()
    steps = {
        "data-migration-visible": execute(base + files(chain), tree, env, 180),
        "data-rollback-visible": execute(base + files(chain + [undo, found[number]]), tree, env, 180),
        "data-flyway-restart-visible": execute(
            [sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/data_flyway_restart.py",
             "--undo", undo], tree, env, FLYWAY_TIMEOUT),
    }
    restart = last_json(steps["data-flyway-restart-visible"]["stdout_tail"]) or {}
    verdict = "PASS" if all(s["rc"] == 0 for s in steps.values()) else "FAIL"
    return {"status": "REHEARSAL_FLYWAY_DONE", "migrations": chain, "steps": steps, "restart": restart,
            "facts": {"status": "REHEARSAL_FLYWAY_DONE", "verdict": verdict,
                      "visibles_pass": all(steps[k]["rc"] == 0 for k in
                                           ("data-migration-visible", "data-rollback-visible")),
                      "restart_status": restart.get("status"), "code": restart.get("code"),
                      "undo_from_sha": case["undo_from_sha"]}}


def cmd_side(args) -> int:
    case = json.loads(os.environ["REHEARSAL_CASE"])
    tree, out = Path(args.tree), Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    label, kind = args.label, case["kind"]
    sha = side_sha(case, label)
    # GH_TOKEN is the job's read-only GITHUB_TOKEN. LF_GH_READ_TOKEN is the
    # read-only App token, minted only in the base job for sweep-dry from
    # main; the ref side never uses it, whatever the environment says.
    token = os.environ.get("LF_GH_READ_TOKEN", "") if label == "base" else ""
    read_token = os.environ.get("GH_TOKEN", "")
    if kind in T7_KINDS:
        with pinned_main(tree, case) as main:
            value = (t7_side(tree, case, sha) if kind == "t7-dry"
                     else remark_side(tree, case, sha, out.parent))
        value["main"] = main
        if isinstance(value.get("facts"), dict):
            value["facts"]["main"] = main
    elif kind == "suites-diff":
        value = suites_side(tree, case, out.parent)
    elif kind == "registry-diff":
        value = registry_side(tree, case, read_token)
    elif kind == "sweep-dry":
        value = sweep_side(tree, case, token if label == "base" else read_token, label, out.parent)
    elif kind == "data-flyway":
        value = flyway_side(tree, case)
    elif kind == "context-budget":
        value = context_side(tree, case, out.parent)
    elif kind == "exam-parity":
        value = parity_side(tree, case, out.parent)
    elif kind == "backend-demo-login":
        value = demo_login_side(tree, out.parent)
    elif kind == "chromium-pin":
        value = chromium_side(tree, out.parent)
    elif kind == "reuse-attested":
        value = reuse_side(tree, out.parent)
    elif kind == "ficha-readiness":
        value = ficha_side(tree, out.parent)
    elif kind == "exam-derivation":
        value = derivation_side(tree, out.parent)
    elif kind == "exam-contract":
        value = contract_side(tree, out.parent)
    elif kind == "audit-ficha-brecha":
        value = audit_ficha_side(tree, out.parent)
    elif kind == "exam-withdrawal":
        value = withdrawal_side(tree, out.parent, read_token)
    elif kind == "std-baseline":
        value = std_baseline_side(tree, case, out.parent)
    elif kind == "ficha-decision":
        value = ficha_decision_side(tree, out.parent)
    elif kind == "technical-profile":
        value = technical_profile_side(tree, out.parent)
    elif kind == "ficha-deferred":
        value = ficha_deferred_side(tree, out.parent)
    elif kind == "reference-gate":
        value = reference_gate_side(tree, out.parent)
    elif kind == "native-precheck":
        value = precheck_side(tree, out.parent)
    elif kind == "shadow-proposal":
        value = shadow_side(tree, case, out.parent)
    elif kind == "retire-trigger":
        value = retire_trigger_side(tree, out.parent, read_token)
    elif kind == "blocked-lot":
        value = blocked_lot_side(tree, out.parent, read_token)
    elif kind == "early-t40":
        value = early_t40_side(tree, out.parent, read_token)
    elif kind == "clean-label":
        value = clean_label_side(tree, out.parent, read_token)
    elif kind == "wake-ready":
        value = wake_ready_side(tree, out.parent, read_token)
    elif kind == "verified-delivery":
        value = verified_delivery_side(tree, case, out.parent, read_token)
    elif kind == "destination-gate":
        value = destination_gate_side(tree, out.parent, read_token)
    elif kind == "reference-lot":
        value = reference_lot_side(tree, out.parent)
    elif kind == "write-scope":
        value = write_scope_side(tree, out.parent)
    elif kind == "variant-path":
        value = variant_path_side(tree, out.parent, read_token)
    elif kind == "rule-coverage":
        value = rule_coverage_side(tree, out.parent, read_token)
    elif kind == "context-split":
        value = context_split_side(tree, case, out.parent)
    elif kind in T9_KINDS:
        value = t9_side(tree, case, read_token, out.parent)
    else:
        raise SystemExit("REHEARSAL_KIND_UNKNOWN")
    value.update(label=label, sha=sha, kind=kind, case=case["id"])
    out.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=1, default=str) + "\n",
                   "utf-8")
    print(json.dumps({"label": label, "kind": kind, **value.get("facts", {})}, sort_keys=True, default=str))
    return 0


# ------------------------------------------------------------------ compare

def diff_sides(kind: str, base: dict | None, ref: dict | None) -> dict:
    base, ref = base or {}, ref or {}
    if kind in T7_KINDS:
        key = lambda lot: json.dumps(lot, sort_keys=True)  # noqa: E731
        b, r = {key(x) for x in base.get("lots", [])}, {key(x) for x in ref.get("lots", [])}
        reuse_b, reuse_r = base.get("reuse", {}), ref.get("reuse", {})
        return {"lots_only_base": [json.loads(x) for x in sorted(b - r)],
                "lots_only_ref": [json.loads(x) for x in sorted(r - b)],
                "reuse_changed": {k: [reuse_b.get(k), reuse_r.get(k)]
                                  for k in sorted(set(reuse_b) | set(reuse_r), key=str)
                                  if reuse_b.get(k) != reuse_r.get(k)}}
    if kind in T9_KINDS:
        b, r = base.get("requests") or {}, ref.get("requests") or {}
        same = {k: (b.get(k) or {}).get("json_digest") is not None
                and (b.get(k) or {}).get("json_digest") == (r.get(k) or {}).get("json_digest")
                and (b.get(k) or {}).get("markdown_digest") == (r.get(k) or {}).get("markdown_digest")
                for k in sorted(set(b) | set(r))}
        return {"reports_identical": same, "all_identical": bool(same) and all(same.values()),
                "seconds": {k: [(b.get(k) or {}).get("seconds"), (r.get(k) or {}).get("seconds")] for k in same},
                "api_calls": {k: [(b.get(k) or {}).get("api_calls"), (r.get(k) or {}).get("api_calls")]
                              for k in same}}
    if kind == "suites-diff":
        b, r = set(base.get("failed", [])), set(ref.get("failed", []))
        return {"new_failures": sorted(r - b), "fixed": sorted(b - r), "common_failures": len(b & r),
                "missing_base": base.get("missing", []), "missing_ref": ref.get("missing", [])}
    if kind == "registry-diff":
        index = lambda rows: {(e.get("request"), e.get("lot"), e.get("area")): e for e in rows}  # noqa: E731
        b, r = index(base.get("entries", [])), index(ref.get("entries", []))
        changed = []
        for k in sorted(set(b) | set(r), key=str):
            if b.get(k) != r.get(k):
                old, new = b.get(k) or {}, r.get(k) or {}
                changed.append({"request": k[0], "lot": k[1], "area": k[2],
                                "status": [old.get("status"), new.get("status")],
                                "reasons": [old.get("reasons"), new.get("reasons")],
                                "rules_added": sorted(set(new.get("rule_codes") or [])
                                                      - set(old.get("rule_codes") or []))})
        same = all(json.dumps(b[k], sort_keys=True) == json.dumps(r.get(k), sort_keys=True)
                   for k in b if b[k].get("status") == "ATTESTED" and r.get(k, {}).get("status") == "ATTESTED")
        return {"changed": changed, "unchanged_attested_identical": same}
    if kind == "context-budget":
        key = lambda row: row.get("request", "registered") + ":" + row.get("task", "")  # noqa: E731
        b = {key(x): x for x in base.get("rows", [])}
        r = {key(x): x for x in ref.get("rows", [])}
        rows = []
        for k in sorted(set(b) | set(r)):
            old, new = b.get(k) or {}, r.get(k) or {}
            rows.append({"lot": k, "max_context_bytes": new.get("max_context_bytes", old.get("max_context_bytes")),
                         "payload": [old.get("vendor_payload"), new.get("vendor_payload")],
                         "verdict": [old.get("vendor_verdict"), new.get("vendor_verdict")],
                         "registration": [old.get("registration"), new.get("registration")],
                         "route_ekb": [old.get("route_ekb"), new.get("route_ekb")],
                         "same_context_without_ekb": (
                             old.get("generated_without_ekb_sha256") == new.get("generated_without_ekb_sha256")
                             and old.get("context_path_patterns") == new.get("context_path_patterns"))})
        return {"lots": rows,
                "changed": [x["lot"] for x in rows if x["payload"][0] != x["payload"][1]
                            or x["verdict"][0] != x["verdict"][1] or not x["same_context_without_ekb"]]}
    if kind in EXAMINER_KINDS:
        b, r = base.get("exams") or {}, ref.get("exams") or {}
        rows = {k: {"examiner": [(b.get(k) or {}).get("examiner"), (r.get(k) or {}).get("examiner")],
                    "worker": [(b.get(k) or {}).get("worker"), (r.get(k) or {}).get("worker")],
                    "agree": [(b.get(k) or {}).get("agree"), (r.get(k) or {}).get("agree")]}
                for k in sorted(set(b) | set(r))}
        return {"exams": rows, "loop": [base.get("loop"), ref.get("loop")]}
    if kind in CHROMIUM_KINDS:
        keys = ("examiner_env_code", "chromium_source", "examiner_browser_version",
                "worker_browser_version", "examiner_pin", "same_browser", "frontend_canary")
        b, r = base.get("facts") or {}, ref.get("facts") or {}
        return {k: [b.get(k), r.get(k)] for k in keys}
    if kind in ("reuse-attested", "ficha-readiness", "exam-derivation", "audit-ficha-brecha",
                "exam-withdrawal", "exam-contract", "std-baseline", "ficha-decision",
                "technical-profile", "ficha-deferred", "reference-gate", "native-precheck",
                "retire-trigger", "blocked-lot", "write-scope", "variant-path",
                "rule-coverage", "early-t40", "shadow-proposal", "context-split", "clean-label",
                "reference-lot", "wake-ready", "destination-gate", "verified-delivery"):
        b, r = base.get("facts") or {}, ref.get("facts") or {}
        keys = sorted((set(b) | set(r)) - {"status"})
        return {"facts": {k: [b.get(k), r.get(k)] for k in keys},
                "changed": [k for k in keys if b.get(k) != r.get(k)]}
    if kind == "sweep-dry":
        cb, cr = base.get("api_calls") or {}, ref.get("api_calls") or {}
        canon = lambda rows: {json.dumps(x, sort_keys=True, default=str) for x in rows or []}  # noqa: E731
        ob, orf = canon(base.get("outcomes")), canon(ref.get("outcomes"))
        return {"api_calls": {p: [cb.get(p), cr.get(p)] for p in sorted(set(cb) | set(cr))},
                "total": [base.get("api_calls_total"), ref.get("api_calls_total")],
                "outcomes_only_base": sorted(ob - orf)[:50], "outcomes_only_ref": sorted(orf - ob)[:50]}
    return {}


def check_expectations(expect: list, sides: dict) -> list[dict]:
    rows = []
    for item in expect:
        side, fact = item.get("side"), item.get("fact")
        actual = ((sides.get(side) or {}).get("facts") or {}).get(fact)
        if "equals" in item:
            ok = actual == item["equals"]
        elif "max" in item:
            ok = isinstance(actual, (int, float)) and actual <= item["max"]
        elif "contains" in item:
            ok = isinstance(actual, list) and all(x in actual for x in item["contains"])
        else:
            ok = False
        rows.append({**item, "actual": actual, "ok": ok})
    return rows


def record_notes(expect: list, sides: dict) -> list[dict]:
    """CHG-0936: a note records a fact that depends on live state (for example the
    calls a sweep of main spends) without deciding the verdict."""
    return [{**item, "actual": ((sides.get(item.get("side")) or {}).get("facts") or {}).get(item.get("fact"))}
            for item in expect if item.get("note") is True]


def check_changed(expect: list, diff: dict) -> list[dict]:
    """Registry expectations: an entry (request, area) moved to a status."""
    rows = []
    for item in expect:
        if "changed_to" not in item:
            continue
        request, area, status = item["changed_to"]
        actual = [c["status"] for c in diff.get("changed", [])
                  if c["request"] == request and c["area"] == area]
        rows.append({**item, "actual": actual, "ok": any(s[1] == status for s in actual)})
    return rows


def check_diff(expect: list, diff: dict) -> list[dict]:
    """CHG-1114: an expectation on the comparison of both sides (``{"diff": key,
    "equals": value}``), e.g. the T9 reports of main and ref are identical."""
    rows = []
    for item in expect:
        if "diff" not in item or "fact" in item:
            continue
        actual = diff.get(item["diff"])
        rows.append({**item, "actual": actual, "ok": "equals" in item and actual == item["equals"]})
    return rows


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-")[:60] or "ref"


def summary_markdown(artifact: dict) -> str:
    case = artifact["case"]
    lines = [f"## Ensayo `{case['kind']}` · caso `{case['id']}`", "",
             f"- ref: `{case['ref_input']}` = `{case['ref_sha'][:12]}`",
             f"- base: `{case['base_sha'][:12]}`"]
    if case.get("request"):
        lines.append(f"- pedido: `{case['request']}`")
    if case.get("main_sha"):
        lines.append(f"- main fijado: `{case['main_sha'][:12]}`")
    if case.get("request_date"):
        lines.append(f"- fecha del pedido: `{case['request_date']}`")
    if case.get("visual_spec"):
        lines.append(f"- especificación visual: `{case['visual_spec']}`")
    if case.get("undo"):
        lines.append(f"- U: `{case['undo']}`" + (f" (de `{case['undo_from_sha'][:12]}`)"
                                                 if case.get("undo_from_sha") else ""))
    if case.get("expect_stop"):
        lines.append("- parada esperada: " + ", ".join(f"`{r['side']}={r['stop']}`" for r in case["expect_stop"]))
    if case.get("notes"):
        lines.append(f"- notas: {case['notes']}")
    lines += ["", "| lado | hechos |", "|---|---|"]
    for label in ("base", "ref"):
        facts = (artifact["sides"].get(label) or {}).get("facts")
        lines.append(f"| {label} | `{json.dumps(facts, ensure_ascii=False, default=str)}` |")
    lines += ["", "<details><summary>diff</summary>", "", "```json",
              json.dumps(artifact["diff"], ensure_ascii=False, indent=1, default=str)[:20000], "```",
              "", "</details>"]
    if artifact["expectations"]:
        lines += ["", "| expectativa | real | ok |", "|---|---|---|"]
        for row in artifact["expectations"]:
            want = {k: v for k, v in row.items() if k not in ("actual", "ok")}
            lines.append(f"| `{json.dumps(want, ensure_ascii=False)}` | `{json.dumps(row['actual'], ensure_ascii=False, default=str)}` | {'sí' if row['ok'] else '**NO**'} |")
    if artifact.get("notes"):
        lines += ["", "| nota (no decide el veredicto) | real |", "|---|---|"]
        for row in artifact["notes"]:
            want = {k: v for k, v in row.items() if k not in ("actual", "note")}
            lines.append(f"| `{json.dumps(want, ensure_ascii=False)}` | `{json.dumps(row['actual'], ensure_ascii=False, default=str)}` |")
    lines.append(f"\nVeredicto: **{artifact['verdict']}**\n")
    return "\n".join(lines)


def reference_lot_stalled(sides: dict) -> list[str]:
    """CHG-1210: the reference-lot sides where the rehearsal itself failed: no
    report or an error, or the original Worker ran no visible command although
    nothing stopped it before them (its preflight passed and the proposal is
    within the lot's patch limit). A preflight that fails, or a proposal over
    the limit, is a result of the rehearsed code (both sides then rightly run
    no command) and stays a result."""
    stalled = []
    for label in ("base", "ref"):
        facts = (sides.get(label) or {}).get("facts")
        if not isinstance(facts, dict):
            continue                    # a missing side already fails
        size, limit = facts.get("patch_bytes"), facts.get("patch_limit")
        if (facts.get("status") != "REHEARSAL_REFERENCE_LOT_DONE"
                or (facts.get("worker_preflight") == "PASS" and type(size) is int
                    and type(limit) is int and size <= limit and not facts.get("commands"))):
            stalled.append(label)
    return stalled


def cmd_compare(args) -> int:
    case = json.loads(os.environ["REHEARSAL_CASE"])
    folder = Path(args.dir)
    sides = {}
    for label in ("base", "ref"):
        hits = sorted(folder.glob(f"**/side-{label}.json"))
        sides[label] = json.loads(hits[0].read_text("utf-8")) if hits else None
    diff = diff_sides(case["kind"], sides["base"], sides["ref"])
    judged = [e for e in case["expect"] if e.get("note") is not True]
    expectations = check_expectations([e for e in judged if "fact" in e], sides)
    expectations += check_changed(judged, diff)
    expectations += check_diff(judged, diff)
    notes = record_notes(case["expect"], sides)
    missing = [label for label in ("base", "ref") if runs_side(case, label) and sides[label] is None]
    stalled = reference_lot_stalled(sides) if case["kind"] == "reference-lot" else []
    unswept = sweep_unfinished(case, sides) if case["kind"] == "sweep-dry" else []
    unfinished, stop_rows = unfinished_sides(case, sides)
    expectations += stop_rows
    verdict = ("REHEARSAL_SIDE_MISSING:" + ",".join(missing) if missing else
               "REHEARSAL_REFERENCE_LOT_NO_COMMANDS:" + ",".join(stalled) if stalled else
               "REHEARSAL_SWEEP_NOT_FINISHED:" + ",".join(unswept) if unswept else
               "REHEARSAL_SIDE_UNFINISHED:" + ",".join(unfinished) if unfinished else
               "EXPECTATIONS_MET" if expectations and all(r["ok"] for r in expectations) else
               "EXPECTATIONS_NOT_MET" if expectations else "RECORDED")
    run_id = os.environ.get("GITHUB_RUN_ID", "local")
    name = f"rehearsal-{case['kind']}-{safe_name(case['ref_input'])}-{run_id}"
    if case["id"] != "dispatch":
        name += f"-{case['id']}"
    artifact = {"schema_version": SCHEMA, "case": case, "sides": sides, "diff": diff,
                "expectations": expectations, "notes": notes, "verdict": verdict, "run_id": run_id,
                "repository": os.environ.get("GITHUB_REPOSITORY", "")}
    out = Path(args.out_dir) / f"{name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=1, default=str) + "\n",
                   "utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    text = summary_markdown(artifact)
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    else:
        print(text)
    write_outputs({"artifact_name": name, "artifact_path": str(out)})
    print(json.dumps({"verdict": verdict, "artifact": name}))
    # A rehearsal records outcomes, it never fails on them (an expected FAIL
    # of the rehearsed code is a result). Only the self-test enforces its
    # expectations, and a missing side always fails, as does a reference-lot
    # side whose Worker ran no command with nothing stopping it (CHG-1210), as
    # does a sweep-dry side that did not finish the sweep (CHG-1212), as does
    # any side that stopped before comparing, unless the case declares that
    # stop as its expected result (CHG-1216).
    if missing or stalled or unswept or unfinished or (args.enforce and verdict != "EXPECTATIONS_MET"):
        print(f"::error title=Ensayo::{verdict}")
        return 1
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--label", choices=("base", "ref"), required=True)
    prepare.add_argument("--tree", required=True)
    side = sub.add_parser("side")
    side.add_argument("--label", choices=("base", "ref"), required=True)
    side.add_argument("--tree", required=True)
    side.add_argument("--out", required=True)
    compare = sub.add_parser("compare")
    compare.add_argument("--dir", required=True)
    compare.add_argument("--out-dir", required=True)
    compare.add_argument("--enforce", action="store_true")
    args = parser.parse_args(argv)
    return {"plan": cmd_plan, "prepare": cmd_prepare, "side": cmd_side,
            "compare": cmd_compare}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
