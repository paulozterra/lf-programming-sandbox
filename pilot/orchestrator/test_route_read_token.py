"""CHG-0739: the route's own read-only GitHub App token (offline).

Reads (GET) of the four route workflows may use LF_GH_READ_TOKEN; every write
keeps GH_TOKEN (github-actions[bot]); a missing secret changes nothing. A fake
`gh` first on PATH records the token of every call, as in M3; urllib callers
are checked through the Authorization header of each request.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys

import pytest
import yaml

from pilot import github_tokens as gt
from pilot.orchestrator import chain_lots as cl
from pilot.orchestrator import request_lifecycle as rl

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pilot"))
import request_failure_notify as rfn  # noqa: E402
import train_handoff as th  # noqa: E402

READ, BOT = "read-app-token", "bot-actions-token"
APP_SHA = "f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc"   # v3.4.0, verified release
JOBS = {   # (workflow, job) -> the only steps that receive LF_GH_READ_TOKEN
    ("chain-lots.yml", "chain"): {"Reconcile trusted merge, DAG, attempts; prepare draft successors only"},
    ("request-failure-watchdog.yml", "notify"): {"Notify request submitter from failed run",
                                                 # CHG-1015: the UX silence alert reads with it too.
                                                 "UX routine silence alert (CHG-1003, scheduled sweep only)",
                                                 # CHG-1030: the programmer watchdog reads with it too.
                                                 "Programmer watchdog, notices only (CHG-1030, scheduled sweep only)",
                                                 # CHG-1045: the examiner claim expiry notice reads with it too.
                                                 "Examiner claim expiry notice (CHG-1045, scheduled sweep only)"},
    ("r1-reconcile.yml", "wake"): {"Inspect CP3.6 queue and dispatch current-main sweep only when stale"},
    ("train-handoff.yml", "route"): {"Validate Train merger, dispatch ci.yml on exact main, gate next stage"},
    ("train-handoff.yml", "watch"): {"Wait for exactly the expected next workflow or report stalled stage"},
    # CHG-0881: only the base side of a sweep-dry rehearsal (main code).
    ("route-rehearsal.yml", "base"): {"Base side"},
    # CHG-1231: the Train reads with it; its writes keep the owner's token.
    ("sandbox-train.yml", "merge"): {"Merge checked HEAD; fail closed"},
}
TRAIN_WRITE_TOKEN = "${{ secrets.TRAIN_PUSH_TOKEN || github.token }}"
WORKFLOWS = {name for name, _ in JOBS}
READ_ENV = "${{ steps.read_token.outputs.token }}"


# --------------------------------------------------------------------------
# read_token() and the gh argv classification
# --------------------------------------------------------------------------
def test_read_token_prefers_the_app_token_and_falls_back_to_gh_token():
    assert gt.app_read_token({"GH_TOKEN": BOT}) == "" and gt.app_read_token(
        {"LF_GH_READ_TOKEN": READ}) == READ
    assert gt.read_token({"LF_GH_READ_TOKEN": READ, "GH_TOKEN": BOT}) == READ
    assert gt.read_token({"LF_GH_READ_TOKEN": "", "GH_TOKEN": BOT}) == BOT   # failed step
    assert gt.read_token({"GH_TOKEN": BOT}) == BOT                           # no secret
    assert gt.read_token({"GITHUB_TOKEN": BOT}) == BOT
    assert gt.read_token({}) == ""


@pytest.mark.parametrize("argv, is_read", [
    (["gh", "api", "repos/o/r/issues/1"], True),
    (["gh", "api", "--include", "repos/o/r/issues/1"], True),
    (["gh", "api", "repos/o/r/runs", "--jq", ".total_count"], True),
    (["gh", "run", "download", "7", "--repo", "o/r", "--name", "x"], True),
    (["gh", "api", "-X", "PATCH", "repos/o/r/issues/1"], False),
    (["gh", "api", "-XDELETE", "repos/o/r/issues/comments/1"], False),
    (["gh", "api", "--method", "POST", "repos/o/r/x"], False),
    (["gh", "api", "--method=PUT", "repos/o/r/x"], False),
    (["gh", "api", "repos/o/r/issues/1/comments", "-f", "body=x"], False),   # implicit POST
    (["gh", "api", "repos/o/r/x", "-Fa=1"], False),
    (["gh", "api", "repos/o/r/x", "--raw-field", "a=1"], False),
    (["gh", "api", "repos/o/r/x", "--input", "-"], False),
    (["gh", "api", "graphql", "-f", "query=q"], False),
    (["gh", "issue", "comment", "1", "--body", "x"], False),
    (["gh", "pr", "create", "--title", "t"], False),
    (["gh", "pr", "list", "--json", "number"], False),
    (["gh", "workflow", "run", "ci.yml"], False),
    (["gh", "label", "create", "x"], False),
    (["git", "push", "origin", "main"], False),
])
def test_only_rest_reads_are_classified_as_reads(argv, is_read):
    assert gt.is_gh_rest_read(argv) is is_read
    env = gt.gh_read_env(argv, {"LF_GH_READ_TOKEN": READ, "GH_TOKEN": BOT})
    assert (env["GH_TOKEN"] if env else BOT) == (READ if is_read else BOT)


def test_without_the_app_token_the_environment_is_inherited_unchanged():
    for argv in (["gh", "api", "repos/o/r/issues/1"], ["gh", "issue", "comment", "1"]):
        assert gt.gh_read_env(argv, {"GH_TOKEN": BOT}) is None
        assert gt.gh_read_env(argv, {"GH_TOKEN": BOT, "LF_GH_READ_TOKEN": ""}) is None


# --------------------------------------------------------------------------
# A recording fake gh (M3 style) for chain_lots.run and its CP3.6 callers
# --------------------------------------------------------------------------
FAKE_GH = """#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps({{"token": os.environ.get("GH_TOKEN", ""), "argv": args}}) + "\\n")
state = os.environ["FAKE_GH_STATE"]
rows = json.load(open(state)) if os.path.exists(state) else []
if args[:2] == ["issue", "comment"]:
    rows.append({{"id": len(rows) + 1, "user": {{"login": "github-actions[bot]"}},
                 "body": args[args.index("--body") + 1]}})
    json.dump(rows, open(state, "w"))
elif args[:1] == ["api"] and "-X" not in args and "/comments" in args[-1]:
    print(json.dumps(rows))
elif args[:1] == ["api"] and "-X" not in args:
    print(json.dumps({{"number": 7, "state": "open"}}))
"""


@pytest.fixture
def gh_log(tmp_path, monkeypatch):
    bin_dir = tmp_path / "fake-gh-bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable))
    gh.chmod(0o755)
    log = tmp_path / "gh.log"
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setenv("FAKE_GH_STATE", str(tmp_path / "comments.json"))
    monkeypatch.setenv("GH_TOKEN", BOT)
    monkeypatch.setenv("GITHUB_TOKEN", BOT)
    monkeypatch.setenv("LF_GH_READ_TOKEN", READ)

    def calls():
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]
    return calls


def _split(calls):
    reads = [c for c in calls if gt.is_gh_rest_read(["gh", *c["argv"]])]
    writes = [c for c in calls if not gt.is_gh_rest_read(["gh", *c["argv"]])]
    return reads, writes


def test_chain_lots_reads_use_the_app_token_and_writes_keep_gh_token(gh_log):
    assert cl.api("issues/7") == {"number": 7, "state": "open"}          # uncached read
    assert cl.lifecycle_api("pulls/8")["number"] == 7
    cl.run("gh", "run", "download", "11", "--repo", cl.REPO, "--name", "x", "--dir", "d")
    cl.run("gh", "api", "-X", "PATCH", f"repos/{cl.REPO}/issues/7", "-f", "state=closed")
    cl.run("gh", "api", f"repos/{cl.REPO}/issues/7/comments", "-f", "body=x")
    cl.run("gh", "issue", "comment", "7", "--repo", cl.REPO, "--body", "hello")
    cl.run("gh", "pr", "create", "--repo", cl.REPO, "--title", "t", "--body", "b")
    cl.run("gh", "workflow", "run", "ci.yml", "--repo", cl.REPO, "--ref", "main")
    reads, writes = _split(gh_log())
    assert len(reads) == 3 and {c["token"] for c in reads} == {READ}
    assert len(writes) == 5 and {c["token"] for c in writes} == {BOT}   # negative: no write reads


def test_chain_lots_without_the_secret_uses_gh_token_everywhere(gh_log, monkeypatch):
    monkeypatch.setenv("LF_GH_READ_TOKEN", "")      # the token step failed or no secret
    cl.api("issues/7")
    cl.run("gh", "issue", "comment", "7", "--repo", cl.REPO, "--body", "hello")
    assert {c["token"] for c in gh_log()} == {BOT}
    monkeypatch.delenv("LF_GH_READ_TOKEN")
    cl.api("issues/7")
    assert {c["token"] for c in gh_log()} == {BOT}


def test_cp36_t22_feedback_publication_reads_with_app_token_writes_as_bot(gh_log, tmp_path,
                                                                          monkeypatch):
    # native_feedback_delivery is unchanged: CP3.6 passes chain_lots.run.
    import pilot.worker_v08.native_feedback_delivery as nfd
    monkeypatch.setattr(nfd, "issue_for_task", lambda root, task: 7)
    monkeypatch.setattr(nfd, "request_state", lambda request, api, root=None: nfd.OPEN)
    monkeypatch.setattr(nfd, "parse_feedback", lambda payload, attempt: json.loads(payload))
    api = lambda route: {"number": 7, "state": "open"}
    assert nfd.publish(cl.run, api, cl.REPO, tmp_path, "req7backend1", "a" * 40, 1,
                       {"ok": True}, "FAIL") == "FEEDBACK_PUBLISHED"
    reads, writes = _split(gh_log())
    assert [c["token"] for c in reads] == [READ]                 # comments GET
    assert [(c["argv"][:2], c["token"]) for c in writes] == [(["issue", "comment"], BOT)]


def test_cp36_s2_canonical_post_reads_with_app_token_writes_and_deletes_as_bot(gh_log, tmp_path,
                                                                               monkeypatch):
    # native_s2_signal is unchanged: CP3.6 passes chain_lots.run (D22 stubbed open).
    import pilot.worker_v08.native_s2_signal as s2
    monkeypatch.setattr(s2, "_open_or_reason", lambda request, api, root: None)
    body = "<!-- LF_TEST_S2 -->\nveredicto"
    assert s2._post_canonical(cl.run, None, cl.REPO, tmp_path, "req-7", 7,
                              body.split("\n")[0], body) == "PUBLISHED"
    # A byte-identical duplicate is reconciled with a DELETE: a write.
    state = Path(os.environ["FAKE_GH_STATE"])
    rows = json.loads(state.read_text())
    state.write_text(json.dumps(rows + [dict(rows[0], id=99)]))
    assert s2._post_canonical(cl.run, None, cl.REPO, tmp_path, "req-7", 7,
                              body.split("\n")[0], body) == "DUPLICATES_RECONCILED"
    reads, writes = _split(gh_log())
    assert reads and {c["token"] for c in reads} == {READ}
    kinds = [(c["argv"][0], c["argv"][1]) for c in writes]
    assert ("issue", "comment") in kinds and ("api", "-X") in kinds
    assert {c["token"] for c in writes} == {BOT}


# --------------------------------------------------------------------------
# M3 reader: only the injected token changes
# --------------------------------------------------------------------------
def _m3_reader(monkeypatch, env):
    seen = []

    class Done:
        returncode, stderr = 0, ""
        stdout = "HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n\r\n{\"number\": 1}"

    def run(argv, env=None, **kwargs):
        seen.append(env["GH_TOKEN"])
        return Done()
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "LF_GH_READ_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(rl._GitHubIO, "run", run)
    monkeypatch.setattr(rl._GitHubIO, "deadline", None)
    return seen


def test_m3_reader_injects_the_app_token_and_falls_back(monkeypatch):
    seen = _m3_reader(monkeypatch, {"GH_TOKEN": BOT, "LF_GH_READ_TOKEN": READ})
    assert rl.github_issue_api("issues/1") == {"number": 1} and seen == [READ]
    seen = _m3_reader(monkeypatch, {"GH_TOKEN": BOT})
    assert rl.github_issue_api("issues/1") == {"number": 1} and seen == [BOT]
    seen = _m3_reader(monkeypatch, {"GITHUB_TOKEN": BOT, "LF_GH_READ_TOKEN": ""})
    assert rl.github_issue_api("issues/1") == {"number": 1} and seen == [BOT]


# --------------------------------------------------------------------------
# urllib callers: Train handoff (T9.2/T52) and the T9.1 notifier
# --------------------------------------------------------------------------
@pytest.fixture
def urllib_auth(monkeypatch):
    seen = []
    monkeypatch.delenv("LF_GH_READ_TOKEN", raising=False)

    def urlopen(request, timeout=None):
        seen.append((request.get_method(), request.headers["Authorization"]))
        return io.BytesIO(b"{}")
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return seen


@pytest.mark.parametrize("make, call", [
    (lambda *t: th.Github(*t), lambda api, m: api.call(m, "/issues/1", None if m == "GET" else {})),
    (lambda *t: rfn.Github(*t), lambda api, m: api.api(m, "/issues/1", None if m == "GET" else {})),
])
def test_urllib_get_uses_the_read_token_and_post_keeps_gh_token(urllib_auth, make, call):
    api = make(BOT, READ)
    for method in ("GET", "POST", "GET", "POST"):
        call(api, method)
    assert urllib_auth == [("GET", "Bearer " + READ), ("POST", "Bearer " + BOT)] * 2
    urllib_auth.clear()
    legacy = make(BOT)                               # no read token in env: as before
    for method in ("GET", "POST"):
        call(legacy, method)
    assert {auth for _, auth in urllib_auth} == {"Bearer " + BOT}


@pytest.mark.parametrize("cls, call", [
    (lambda: th.Github, lambda api, m: api.call(m, "/issues/1", None if m == "GET" else {})),
    (lambda: rfn.Github, lambda api, m: api.api(m, "/issues/1", None if m == "GET" else {})),
])
def test_urllib_entry_points_take_the_read_token_from_the_step_env(monkeypatch, urllib_auth,
                                                                   cls, call):
    # main() still builds Github(GH_TOKEN); the step env decides the GET token.
    monkeypatch.setenv("LF_GH_READ_TOKEN", READ)
    api = cls()(BOT)
    call(api, "GET"), call(api, "POST")
    monkeypatch.setenv("LF_GH_READ_TOKEN", "")       # failed token step
    api = cls()(BOT)
    call(api, "GET"), call(api, "POST")
    assert urllib_auth == [("GET", "Bearer " + READ), ("POST", "Bearer " + BOT),
                           ("GET", "Bearer " + BOT), ("POST", "Bearer " + BOT)]


# --------------------------------------------------------------------------
# Workflows (static): optional token step, read steps only, never candidate code
# --------------------------------------------------------------------------
def _workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name, job_name", sorted(JOBS))
def test_workflow_token_step_is_optional_pinned_and_read_only(name, job_name):
    read_steps = JOBS[(name, job_name)]
    steps = _workflow(name)["jobs"][job_name]["steps"]
    token = [s for s in steps if s.get("id") == "read_token"]
    assert len(token) == 1
    step = token[0]
    assert step["uses"] == "actions/create-github-app-token@" + APP_SHA
    assert step["continue-on-error"] is True          # missing secret: nothing breaks
    assert step["with"]["app-id"] == "${{ secrets.LF_READER_APP_ID }}"
    assert step["with"]["private-key"] == "${{ secrets.LF_READER_APP_PRIVATE_KEY }}"
    permissions = {k: v for k, v in step["with"].items() if k.startswith("permission-")}
    assert permissions and set(permissions.values()) == {"read"}
    index = steps.index(step)
    exposed = {s.get("name") for s in steps if "LF_GH_READ_TOKEN" in json.dumps(s)}
    assert exposed == read_steps                       # only the steps that read
    for s in steps:
        if s.get("name") in read_steps:
            assert steps.index(s) > index
            assert s["env"]["LF_GH_READ_TOKEN"] == READ_ENV   # empty if the step failed
            assert name == "chain-lots.yml" or s["env"]["GH_TOKEN"] == (
                TRAIN_WRITE_TOKEN if name == "sandbox-train.yml" else "${{ github.token }}")
    text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
    assert "echo" not in "\n".join(l for l in text.splitlines() if "LF_GH_READ_TOKEN" in l)


def test_chg1015_ux_watchdog_t48_and_ux_review_read_with_the_app_token(monkeypatch):
    import subprocess as sp
    from pilot.audit import request_trigger
    from pilot.ux import ux_review_request, ux_watchdog
    seen = []

    def fake(argv, **kwargs):
        env = kwargs.get("env") or {}
        seen.append((argv[2] == "-X", env.get("GH_TOKEN")))
        return sp.CompletedProcess(argv, 0, "[]", "")
    monkeypatch.setenv("GH_TOKEN", BOT)
    monkeypatch.setenv("LF_GH_READ_TOKEN", READ)
    for module in (ux_watchdog, ux_review_request):
        monkeypatch.setattr(module.subprocess, "run", fake)
        module._gh(["repos/o/r/issues?state=open&per_page=100"])
        module._gh(["-X", "POST", "repos/o/r/issues/1/comments"], {"body": "x"})
    monkeypatch.setattr(request_trigger.subprocess, "run", fake)
    request_trigger.gh("repos/o/r/issues?state=all&per_page=100&page=1")
    request_trigger.gh("-X", "POST", "repos/o/r/issues", data={"title": "t"})
    # Reads carry the App token; writes inherit the environment (GH_TOKEN, the bot).
    assert seen == [(False, READ), (True, None)] * 3
    seen.clear()
    monkeypatch.setenv("LF_GH_READ_TOKEN", "")
    ux_watchdog._gh(["repos/o/r/issues?state=open&per_page=100"])
    assert seen == [(False, None)]                       # no App token: as before


def test_every_job_of_the_four_workflows_is_accounted_for():
    # Both Train handoff jobs (route and watch) carry the optional step; no
    # other job of these workflows receives the read token.
    for name in WORKFLOWS:
        for job_name, job in _workflow(name)["jobs"].items():
            has = "LF_GH_READ_TOKEN" in json.dumps(job) or "read_token" in json.dumps(job)
            assert has == ((name, job_name) in JOBS), (name, job_name)
    assert {job for name, job in JOBS if name == "train-handoff.yml"} == {"route", "watch"}


def test_train_watch_polling_reuses_the_notifier_class(monkeypatch, urllib_auth):
    import request_stage_watchdog as rsw
    assert rsw.Github is rfn.Github            # same, already modified class
    source = (ROOT / "pilot/request_stage_watchdog.py").read_text(encoding="utf-8")
    assert 'api = Github(os.environ.get("GH_TOKEN", ""))' in source
    monkeypatch.setenv("LF_GH_READ_TOKEN", READ)
    api = rsw.Github(BOT)
    api.api("GET", "/actions/runs?per_page=1")
    api.api("POST", "/issues/1/comments", {"body": "x"})
    assert urllib_auth == [("GET", "Bearer " + READ), ("POST", "Bearer " + BOT)]


def test_chain_lots_keeps_gh_token_at_job_level():
    env = _workflow("chain-lots.yml")["jobs"]["chain"]["env"]
    assert env["GH_TOKEN"] == env["GITHUB_TOKEN"] == "${{ github.token }}"
    assert "LF_GH_READ_TOKEN" not in env


def test_r1_reconcile_reads_with_fallback_and_dispatches_as_bot():
    run = [s for s in _workflow("r1-reconcile.yml")["jobs"]["wake"]["steps"]
           if s.get("name", "").startswith("Inspect CP3.6")][0]["run"]
    assert 'read_gh() { GH_TOKEN="${LF_GH_READ_TOKEN:-${GH_TOKEN:-}}" gh "$@"; }' in run
    lines = [l.strip() for l in run.splitlines()]
    api_lines = [l for l in lines if " api " in l and "gh" in l and not l.startswith("read_gh()")]
    assert len(api_lines) == 4 and all("read_gh api " in l for l in api_lines)
    dispatch = [l for l in lines if "workflow run" in l]
    assert dispatch == ["gh workflow run chain-lots.yml --repo \"$GITHUB_REPOSITORY\" --ref main \\"]


@pytest.mark.parametrize("app_token", [READ, ""])
def test_r1_reconcile_script_runs_reads_with_app_token_and_dispatch_as_bot(tmp_path, app_token):
    import subprocess
    run = [s for s in _workflow("r1-reconcile.yml")["jobs"]["wake"]["steps"]
           if s.get("name", "").startswith("Inspect CP3.6")][0]["run"]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    (bin_dir / "gh").write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        f"open({str(log)!r}, 'a').write(json.dumps([os.environ.get('GH_TOKEN'), args[:2]]) + '\\n')\n"
        "if args[0] == 'api':\n"
        "    url = args[1]\n"
        "    if 'status=completed' in url: print(json.dumps({'workflow_runs': []}))\n"
        "    elif 'git/ref/heads/main' in url: print('b' * 40)\n"
        "    else: print(0)\n")
    (bin_dir / "gh").chmod(0o755)
    env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
               GITHUB_REPOSITORY="paulozterra/lf-programming-sandbox", RUNNER_TEMP=str(tmp_path),
               GH_TOKEN=BOT, LF_GH_READ_TOKEN=app_token)
    result = subprocess.run(["bash", "-c", run], env=env, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert [c[1][0] for c in calls] == ["api"] * 4 + ["workflow"]
    assert [c[0] for c in calls] == [app_token or BOT] * 4 + [BOT]


def test_worker_native_and_other_workflows_never_get_the_read_token():
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        if path.name in WORKFLOWS:
            continue
        assert "LF_GH_READ_TOKEN" not in text and "LF_READER_APP" not in text, path.name
