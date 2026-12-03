"""A5: the deterministic gates around the event-driven auditor."""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import auditor_job as aj  # noqa: E402

INPUT = {"schema_version": "LF_DEEP_AUDIT_INPUT_V2", "evidence_destination": "pilot/runs/req-9/audit"}


def issue(**over):
    base = {"state": "open", "user": {"login": "github-actions[bot]"}, "labels": [{"name": "audit-request"}],
            "title": "[AUDIT][lf] req-9",
            "body": "<!-- audit-request:req-9 -->\ntexto\n```json\n" + json.dumps(INPUT) + "\n```"}
    base.update(over)
    return base


def test_route_issue_is_accepted():
    assert aj.parse_issue(issue()) == ("req-9", "lf", INPUT)


@pytest.mark.parametrize("over,code", [
    ({"user": {"login": "someone"}}, "AUDITOR_ISSUE_NOT_FROM_ROUTE"),
    ({"state": "closed"}, "AUDITOR_ISSUE_NOT_OPEN"),
    ({"labels": []}, "AUDITOR_ISSUE_NOT_LABELLED"),
    ({"title": "req-9"}, "AUDITOR_ISSUE_MALFORMED"),
    ({"body": "<!-- audit-request:req-9 --><!-- audit-request:req-8 -->```json\n{}\n```"}, "AUDITOR_ISSUE_MALFORMED"),
    ({"body": "<!-- audit-request:req-9 -->\n```json\n" + json.dumps(dict(INPUT, evidence_destination="pilot/x"))
      + "\n```"}, "AUDITOR_INPUT_MISMATCH"),
    ({"body": "<!-- audit-request:../x -->\n```json\n{}\n```"}, "AUDITOR_ISSUE_MALFORMED"),
])
def test_untrusted_or_malformed_issues_are_rejected(over, code):
    with pytest.raises(aj.JobError, match=code):
        aj.parse_issue(issue(**over))


def test_model_writes_outside_its_folder_are_caught():
    assert aj.changed_outside("req-9", ["pilot/runs/req-9/audit/draft.json",
                                        "pilot/runs/req-9/audit/evidence/x.json"]) == []
    assert aj.changed_outside("req-9", ["pilot/runs/req-9/audit/a", ".github/workflows/x.yml",
                                        "pilot/runs/req-99/audit/a"]) == [".github/workflows/x.yml",
                                                                          "pilot/runs/req-99/audit/a"]


def test_prompt_template_keeps_the_model_without_github():
    text = (HERE / "auditor_prompt.md").read_text()
    assert "{request}" in text and "{skill_dir}" in text and "No tienes acceso a GitHub" in text


def test_workflow_strips_github_credentials_from_the_model_step():
    wf = (HERE.parents[1] / ".github/workflows/audit-auditor.yml").read_text()
    step = wf.split("- name: Audit with Claude", 1)[1].split("- name:", 1)[0]
    assert "unset GH_TOKEN GITHUB_TOKEN" in step and "github.token" not in step
    assert "ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}" in step
    assert "persist-credentials: false" in wf
    # A6: API-billed path is owner-dispatched only, never fired by issue events.
    on = wf.split("\non:", 1)[1].split("\npermissions:", 1)[0]
    assert "workflow_dispatch" in on and "issues" not in on


# --- CHG-0785: bot publication of a branch pushed by the scheduled auditor ---
import subprocess  # noqa: E402

import yaml  # noqa: E402

from pilot.orchestrator.request_lifecycle import RequestStateError  # noqa: E402

PUBLISH_WF = HERE.parents[1] / ".github/workflows/audit-publish.yml"


def test_publish_workflow_is_dispatch_only_with_minimal_permissions():
    doc = yaml.safe_load(PUBLISH_WF.read_text(encoding="utf-8"))
    on = doc.get("on", doc.get(True))
    assert list(on) == ["workflow_dispatch"]
    assert set(on["workflow_dispatch"]["inputs"]) == {"issue", "request", "rehearsal", "hand_to_train"}
    assert doc["permissions"] == {}
    job = doc["jobs"]["publish"]
    assert job["permissions"] == {"contents": "read", "pull-requests": "write", "issues": "write",
                                  "actions": "write", "checks": "read"}
    assert job["if"] == ("github.actor == github.repository_owner && "
                         "github.triggering_actor == github.repository_owner")
    text = PUBLISH_WF.read_text(encoding="utf-8")
    assert "ANTHROPIC" not in text and "claude-code" not in text and "secrets." not in text
    assert "persist-credentials: false" in text
    steps = {s.get("name"): s for s in job["steps"]}
    assert steps["Hand to the train when every check is green"]["if"] == \
        "${{ !inputs.rehearsal && inputs.hand_to_train }}"
    assert "!inputs.rehearsal" in steps["Report a blocked publication on the issue"]["if"]


def test_api_auditor_path_is_kept_as_it_was():
    wf = (HERE.parents[1] / ".github/workflows/audit-auditor.yml").read_text()
    assert "auditor_job.py publish --request" in wf and "publish-branch" not in wf
    import inspect
    assert list(inspect.signature(aj.publish).parameters) == ["request", "project", "issue", "repo", "summary"]


SUMMARY = {"rules": 38, "security": 10, "findings": 6, "confirmed": 6}


def test_pr_body_starts_with_the_guard_prefix_and_marks_only_rehearsals():
    import re
    guard = re.compile(r"^Auditoría automática del pedido `(req-[1-9][0-9]*)` \(issue #([1-9][0-9]*)\)\. ")
    normal, rehearsal = aj.pr_body("req-9", 901, SUMMARY), aj.pr_body("req-9", 901, SUMMARY, True)
    assert guard.match(normal).groups() == ("req-9", "901") == guard.match(rehearsal).groups()
    assert aj.REHEARSAL_LINE not in normal
    assert rehearsal == normal + "\n\n" + aj.REHEARSAL_LINE


def test_blocked_reason_is_a_fixed_code_only():
    assert aj.safe_code("AUDITOR_EMPTY_BRANCH") == "AUDITOR_EMPTY_BRANCH"
    assert aj.safe_code("AUDITOR_REPORT_INVALID:SKILL:LOCATION_HASH_MISMATCH:F-x") == "AUDITOR_REPORT_INVALID"
    assert aj.safe_code("Command '['git']' returned") == "UNCLASSIFIED"
    assert aj.safe_code("") == "UNCLASSIFIED"


@pytest.fixture
def repo(tmp_path):
    """Temporary repository: main with an earlier commit, no remote."""
    def git(*args):
        return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               "-c", "core.autocrlf=false", *args], capture_output=True, text=True,
                              check=True).stdout.strip()
    def commit(files: dict, msg="c", allow_empty=False):
        for name, text in files.items():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_text(text)
            git("add", name)
        git("commit", "-qm", msg, *(["--allow-empty"] if allow_empty else []))
        return git("rev-parse", "HEAD")
    git("init", "-q", "-b", "main")
    first = commit({"README.md": "x\n"})
    main = commit({"app.txt": "y\n"})
    return tmp_path, git, commit, first, main


AUDIT = {"pilot/runs/req-9/audit/audit_input_v2.json": "{}\n", "pilot/runs/req-9/audit/report.json": "{}\n"}


@pytest.mark.parametrize("rehearsal", [False, True])
def test_empty_branch_is_rejected(repo, rehearsal):
    root, git, commit, _first, main = repo
    sha = commit({}, "ENSAYO", allow_empty=True)
    with pytest.raises(aj.JobError, match="AUDITOR_EMPTY_BRANCH"):
        aj.check_commits(root, main, sha, "req-9", rehearsal)


@pytest.mark.parametrize("rehearsal", [False, True])
def test_branch_already_in_main_is_rejected(repo, rehearsal):
    root, git, commit, first, main = repo
    for sha in (first, main):
        with pytest.raises(aj.JobError, match="AUDITOR_BRANCH_ALREADY_IN_MAIN"):
            aj.check_commits(root, main, sha, "req-9", rehearsal)


def test_new_audit_passes_only_in_normal_mode(repo):
    root, git, commit, _first, main = repo
    sha = commit(AUDIT)
    assert aj.check_commits(root, main, sha, "req-9", False) == ("pilot/runs/req-9/audit/", sorted(AUDIT))
    with pytest.raises(aj.JobError, match="AUDITOR_REHEARSAL_NOT_IDENTICAL"):
        aj.check_commits(root, main, sha, "req-9", True)


def test_rehearsal_needs_a_copy_identical_to_main(repo):
    root, git, commit, _first, before = repo
    main = commit(AUDIT, "audit merged")
    git("checkout", "-q", "-b", "rehearsal", before)
    same = commit(AUDIT, "ENSAYO")
    assert aj.check_commits(root, main, same, "req-9", True)[0] == "pilot/runs/req-9/audit/"
    with pytest.raises(aj.JobError, match="AUDITOR_AUDIT_ALREADY_PRESENT"):
        aj.check_commits(root, main, same, "req-9", False)
    git("checkout", "-q", "-b", "drift", before)
    drift = commit(dict(AUDIT, **{"pilot/runs/req-9/audit/report.json": '{"x": 1}\n'}), "ENSAYO")
    with pytest.raises(aj.JobError, match="AUDITOR_REHEARSAL_NOT_IDENTICAL"):
        aj.check_commits(root, main, drift, "req-9", True)


@pytest.mark.parametrize("extra,error", [
    ({"app.txt": "changed\n"}, aj.JobError),                              # modified, not added
    ({"pilot/runs/req-9/state.json": "{}\n"}, RequestStateError),          # outside the audit folder
    ({"pilot/runs/req-10/audit/x.json": "{}\n"}, RequestStateError),       # another request
    ({"pilot/runs/req-9/audit/.gitattributes": "* filter=x\n"}, aj.JobError),
])
def test_branch_scope_is_only_new_files_of_the_request_audit(repo, extra, error):
    root, git, commit, _first, main = repo
    sha = commit(dict(AUDIT, **extra))
    with pytest.raises(error):
        aj.check_commits(root, main, sha, "req-9", False)
