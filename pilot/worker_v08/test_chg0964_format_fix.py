"""CHG-0964: a failed format check comes back complete and actionable.

Synthetic repositories and a stand-in formatter only (no Maven here). The
end-to-end case with Maven Spotless on the real envelope of req1338backend2's
attempt 2 is the route-rehearsal kind native-precheck."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for _sub in ("vendor/programming-agent/src", "pilot/worker_v08", "pilot/orchestrator"):
    if str(ROOT / _sub) not in sys.path:
        sys.path.insert(0, str(ROOT / _sub))

import native_format_fix as ff                                 # noqa: E402
import native_feedback_delivery as fd                          # noqa: E402
import request_lifecycle                                       # noqa: E402,F401
import native_precheck as pc                                   # noqa: E402
import native_proposal_client                                  # noqa: E402
import native_run                                              # noqa: E402
import programming_agent_runner.worker_commands as wc          # noqa: E402
from programming_agent_runner.hashutil import (canonical_json_bytes,  # noqa: E402
                                               source_snapshot_sha256)
from programming_agent_runner.worker_patch import inspect_patch, parse_patch_proposal  # noqa: E402
from programming_agent_runner.worker_spec import parse_worker_task  # noqa: E402

TASK = "req9backend1"
PACK = "e" * 64
POM = "apps/svc/pom.xml"
JAVA = "apps/svc/src/main/java/x/Hello.java"
BASE_JAVA = "apps/svc/src/main/java/x/Base.java"
CHECK = ["mvn", "-B", "-q", "-f", POM, "spotless:check"]
UGLY = "class Hello {\n   int  a=1;\n}\n"
PRETTY = "class Hello {\n    int a = 1;\n}\n"


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


# --- which commands have a formatter ------------------------------------------

def test_only_the_registered_maven_spotless_check_has_a_formatter():
    assert ff.fixer_argv(CHECK) == tuple(CHECK[:5]) + ("spotless:apply",)
    for argv in (["mvn", "-B", "-q", "-f", "/abs/pom.xml", "spotless:check"],
                 ["mvn", "-B", "-q", "-f", "../pom.xml", "spotless:check"],
                 ["mvn", "-B", "-q", "-f", "apps/svc/build.xml", "spotless:check"],
                 ["mvn", "-B", "-q", "-f", POM, "package"],
                 ["mvn", "-B", "-q", "-f", POM, "spotless:check", "-X"],
                 ["mvn", "-B", "-f", POM, "spotless:check"],
                 ["mvn", "-B", "-q", "-f", "-Dexec=x/pom.xml", "spotless:check"],
                 ["python3", "-c", "spotless:check"]):
        assert ff.fixer_argv(argv) is None, argv


# --- the copy: base + the proposal's patch, then the formatter ----------------

def _source(tmp_path, *, base_ugly=False):
    source = tmp_path / "source"
    (source / "apps/svc/src/main/java/x").mkdir(parents=True)
    _git(source, "init", "-q", "-b", "main")
    _git(source, "config", "user.name", "t")
    _git(source, "config", "user.email", "t@example.invalid")
    (source / POM).write_text("<project/>\n")
    (source / JAVA).write_text("class Hello {\n}\n")
    (source / BASE_JAVA).write_text("class Base {\n" + ("   int  b=2;\n" if base_ugly else "") + "}\n")
    _git(source, "add", ".")
    _git(source, "commit", "-q", "-m", "base")
    base = json.loads((ROOT / "pilot/worker_v08/native_tasks/req186contrato1.json")
                      .read_text())["task_spec"]
    spec = dict(base, task_id="LF-WORKER-NATIVE-REQ9BACKEND1",
                base_head_sha=_git(source, "rev-parse", "HEAD"),
                source_snapshot_sha256=source_snapshot_sha256(source),
                write_path_patterns=[JAVA], context_path_patterns=[POM],
                protected_path_patterns=["pilot/**"],
                acceptance_commands=[
                    {"name": "package", "argv": ["python3", "-c", "print('ok')"],
                     "timeout_seconds": 60, "max_output_bytes": 32000},
                    {"name": "std-be-05-spotless-check", "argv": CHECK,
                     "timeout_seconds": 600, "max_output_bytes": 16000}])
    return source, spec


def _proposal_value(source, text=UGLY):
    (source / JAVA).write_text(text)
    patch = subprocess.run(["git", "-C", str(source), "diff"], check=True,
                           capture_output=True, text=True).stdout
    _git(source, "checkout", "--", JAVA)
    return {"schema_version": 1, "summary": "add a field", "patch": patch,
            "changed_paths": [JAVA]}


def _parsed(source, spec_dict, text=UGLY):
    spec = parse_worker_task(spec_dict)
    proposal = parse_patch_proposal(_proposal_value(source, text), spec)
    return spec, proposal, inspect_patch(proposal, spec)


def _formatter(*, status="PASS", touch_base=False, calls=None, output="formatted\n"):
    """Stand-in for spotless:apply: rewrites the proposal's file as a formatter would."""
    def run(workspace, command):
        if calls is not None:
            calls.append((Path(workspace), tuple(command.argv), command.timeout_seconds))
        assert command.argv[-1] == "spotless:apply"
        if status == "PASS":
            target = Path(workspace) / JAVA
            target.write_text(target.read_text().replace("   int  a=1;", "    int a = 1;"))
            if touch_base:
                (Path(workspace) / BASE_JAVA).write_text("class Base {\n    int b = 2;\n}\n")
        return wc.AcceptanceResult(command.name, command.argv, status,
                                   "COMMAND_SUCCEEDED" if status == "PASS" else "EXIT_NONZERO",
                                   0 if status == "PASS" else 1, output, "", 1234)
    return run


def test_build_returns_the_formatters_whole_diff_on_the_proposals_own_file(tmp_path):
    source, spec_dict = _source(tmp_path)
    spec, proposal, facts = _parsed(source, spec_dict)
    calls = []
    private = tmp_path / "private"
    report = ff.build(source, spec, proposal, facts, ["std-be-05-spotless-check"], private,
                      run_command=_formatter(calls=calls))
    assert report["status"] == "APPLIED" and report["reason"] == "FORMAT_DIFF_READY"
    assert report["paths"] == [JAVA] and report["paths_outside_proposal"] == []
    assert "-   int  a=1;" in report["diff"] and "+    int a = 1;" in report["diff"]
    assert report["diff"].startswith("diff --git a/" + JAVA)
    assert report["diff_chars"] == len(report["diff"]) and report["diff_truncated"] is False
    # The formatter ran once, in a disposable copy (not the source), with the
    # registered check's timeout and the exact apply argv.
    (workspace, argv, timeout), = calls
    assert argv == tuple(CHECK[:5]) + ("spotless:apply",) and timeout == 600
    assert not workspace.resolve().is_relative_to(source.resolve())
    assert (source / JAVA).read_text() == "class Hello {\n}\n"
    assert _git(source, "status", "--porcelain") == ""
    # The copy is gone and the diff applies on the proposal's own result.
    assert list(private.iterdir()) == []
    applied = tmp_path / "applied"
    _git(tmp_path, "clone", "-q", str(source), str(applied))
    subprocess.run(["git", "-C", str(applied), "apply", "-"], input=proposal.patch,
                   text=True, check=True)
    subprocess.run(["git", "-C", str(applied), "apply", "-"], input=report["diff"],
                   text=True, check=True)
    assert (applied / JAVA).read_text() == PRETTY


def test_build_names_base_files_the_formatter_changed_but_shows_only_the_proposals(tmp_path):
    source, spec_dict = _source(tmp_path, base_ugly=True)
    spec, proposal, facts = _parsed(source, spec_dict)
    report = ff.build(source, spec, proposal, facts, ["std-be-05-spotless-check"],
                      tmp_path / "private", run_command=_formatter(touch_base=True))
    assert report["status"] == "APPLIED"
    assert report["paths"] == [JAVA] and report["paths_outside_proposal"] == [BASE_JAVA]
    assert BASE_JAVA not in report["diff"]


def test_build_reports_no_changes_and_formatter_failure(tmp_path):
    source, spec_dict = _source(tmp_path)
    spec, proposal, facts = _parsed(source, spec_dict, text=PRETTY)
    report = ff.build(source, spec, proposal, facts, ["std-be-05-spotless-check"],
                      tmp_path / "p1", run_command=_formatter())
    assert report["status"] == "NO_CHANGES" and report["diff"] == ""
    assert report["reason"] == "FORMATTER_LEFT_NO_DIFF"
    spec, proposal, facts = _parsed(source, spec_dict)
    report = ff.build(source, spec, proposal, facts, ["std-be-05-spotless-check"],
                      tmp_path / "p2", run_command=_formatter(status="FAIL", output="syntax error\n"))
    assert report["status"] == "FORMATTER_FAILED"
    assert report["commands"][0]["stdout"] == "syntax error\n"
    assert "syntax error" in ff.section(report, 30_000, "x")


def test_build_runs_nothing_without_a_failed_format_check(tmp_path):
    source, spec_dict = _source(tmp_path)
    spec, proposal, facts = _parsed(source, spec_dict)
    calls = []
    for failed in ([], ["package"], ["unknown"]):
        report = ff.build(source, spec, proposal, facts, failed, tmp_path / "p",
                          run_command=_formatter(calls=calls))
        assert report == ff.empty()
    assert calls == [] and ff.section(ff.empty(), 30_000, "x") == ""


def test_build_never_raises_and_keeps_only_a_fixed_code(tmp_path):
    source, spec_dict = _source(tmp_path)
    spec, proposal, facts = _parsed(source, spec_dict)

    def broken(workspace, command):
        raise RuntimeError("untrusted text /secret/path")
    report = ff.build(source, spec, proposal, facts, ["std-be-05-spotless-check"],
                      tmp_path / "p", run_command=broken)
    assert report["status"] == "ERROR"
    assert report["reason"] == "FORMAT_FIX_ROUTE_ERROR:RuntimeError"
    assert "untrusted" not in json.dumps(report)
    # A source that drifted from the registered base is an ERROR too.
    (source / POM).write_text("<changed/>\n")
    report = ff.build(source, spec, proposal, facts, ["std-be-05-spotless-check"],
                      tmp_path / "p2", run_command=_formatter())
    assert report["status"] == "ERROR"


def test_timeout_cap_bounds_the_formatter_below_the_registered_timeout(tmp_path):
    source, spec_dict = _source(tmp_path)
    spec, proposal, facts = _parsed(source, spec_dict)
    calls = []
    ff.build(source, spec, proposal, facts, ["std-be-05-spotless-check"], tmp_path / "p",
             run_command=_formatter(calls=calls), timeout_cap=240)
    assert calls[0][2] == 240


def test_masking_of_the_formatter_output_and_the_diff(tmp_path):
    private = tmp_path / "private"
    text = f"{private}/lf-format-fix-abc/commands/apps/svc/pom.xml failed"
    assert ff.public_text(text, private) == "<worker-workspace>/apps/svc/pom.xml failed"
    assert ff.public_text("see holdout file", private) == "[OMITIDO:PATRON_PRIVADO]"
    assert ff.public_text("-----BEGIN RSA PRIVATE KEY-----", private).startswith("[")


def test_section_shows_the_whole_diff_or_its_head_with_the_exact_size():
    report = dict(ff.empty(), status="APPLIED", reason="FORMAT_DIFF_READY",
                  paths=[JAVA], diff="diff --git a/x b/x\n" + "+" * 5000 + "\n",
                  diff_chars=5020)
    whole = ff.section(report, 30_000, "el artefacto `native-format-fix`")
    assert report["diff"].rstrip("\n") in whole and "recortado" not in whole
    cut = ff.section(report, 2_000, "el artefacto `native-format-fix`")
    assert "Diff recortado" in cut and f"de {len(report['diff'])} caracteres" in cut
    assert "`format-fix.diff`" in cut and len(cut) < 2_000
    report["diff"] = "~~~~~~ inside\n"
    assert "~~~~~~~diff" in ff.section(report, 30_000, "x")


# --- in the precheck --------------------------------------------------------------

def _envelope(tmp_path, source):
    proposal = _proposal_value(source)
    value = {"task_pack_sha256": PACK,
             "proposal_sha256": hashlib.sha256(canonical_json_bytes(proposal)).hexdigest(),
             "proposal": proposal, "author": "GPT_NATIVE"}
    checkout = tmp_path / "proposal"
    file = checkout / "pilot/native_proposals" / f"{TASK}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(canonical_json_bytes(value))
    return checkout


@pytest.fixture
def maven_free(tmp_path, monkeypatch):
    """The registered spotless:check fails like Spotless; spotless:apply formats."""
    source, spec = _source(tmp_path)
    monkeypatch.setattr(native_run, "load_registration", lambda control, task: (spec, "0" * 64))
    monkeypatch.setattr(native_proposal_client, "task_pack_sha256", lambda *a: PACK)
    for key in ("DB_URL", "DB_USERNAME", "DB_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    real = wc.run_acceptance_command
    formatter = _formatter(output="")

    def run(workspace, command):
        if command.argv[-1] == "spotless:check":
            return wc.AcceptanceResult(command.name, command.argv, "FAIL", "EXIT_NONZERO", 1,
                                       "", "[ERROR] The following files had format violations:\n"
                                       "(40 more lines that didn't fit)\n", 900)
        if command.argv[-1] == "spotless:apply":
            return formatter(workspace, command)
        return real(workspace, command)
    monkeypatch.setattr(wc, "run_acceptance_command", run)
    control = tmp_path / "control"
    control.mkdir()
    return source, control


def test_precheck_report_and_comment_carry_the_whole_format_diff(tmp_path, maven_free):
    source, control = maven_free
    private = tmp_path / "private"
    report = pc.run(control, source, _envelope(tmp_path, source), private, TASK, 7, "b" * 40)
    assert report["status"] == "FAIL" and report["error"] is None
    assert [c["status"] for c in report["commands"]] == ["PASS", "FAIL"]
    fix = report["format_fix"]
    assert fix["status"] == "APPLIED" and fix["paths"] == [JAVA]
    assert "+    int a = 1;" in fix["diff"]
    assert report["charged"] is False and report["hidden_exam"] == "NOT_RUN"
    body = pc.comment_body(report)
    assert "### Formato: `spotless:apply` sobre tu parche" in body
    assert fix["diff"].rstrip("\n") in body
    assert body.index("### Formato") < body.index("### Comandos visibles")
    public = tmp_path / "public"
    pc.write_report(public, report)
    assert (public / "format-fix.diff").read_text() == fix["diff"]
    assert json.loads((public / "format-fix.json").read_text())["status"] == "APPLIED"


def test_precheck_without_a_format_failure_has_no_format_section(tmp_path, maven_free, monkeypatch):
    source, control = maven_free
    real = wc.run_acceptance_command

    def passing(workspace, command):
        if command.argv[-1] == "spotless:check":
            return wc.AcceptanceResult(command.name, command.argv, "PASS", "COMMAND_SUCCEEDED",
                                       0, "", "", 5)
        return real(workspace, command)
    monkeypatch.setattr(wc, "run_acceptance_command", passing)
    report = pc.run(control, source, _envelope(tmp_path, source), tmp_path / "private",
                    TASK, 7, "b" * 40)
    assert report["status"] == "PASS" and report["format_fix"] == ff.empty()
    assert "### Formato" not in pc.comment_body(report)


# --- in every attempt: native_run + the visible feedback ---------------------------

def _visible(status, reason="EXIT_NONZERO"):
    return {"attempts": [{"acceptance": [
        {"name": "package", "status": "PASS", "reason": "COMMAND_SUCCEEDED"},
        {"name": "std-be-05-spotless-check", "status": status, "reason": reason}]}]}


def test_only_a_check_that_ran_and_reported_violations_gets_the_formatter():
    rows = [{"name": "a", "status": "FAIL", "reason": "EXIT_NONZERO"},
            {"name": "b", "status": "FAIL", "reason": "TIMEOUT"},
            {"name": "c", "status": "FAIL", "reason": "OUTPUT_LIMIT_EXCEEDED"},
            {"name": "d", "status": "BLOCKED", "reason": "COMMAND_START_FAILED: FileNotFoundError"},
            {"name": "e", "status": "PASS", "reason": "COMMAND_SUCCEEDED"}, "junk"]
    assert ff.violation_names(rows) == ["a"]


def test_attempt_writes_the_format_fix_last_and_only_for_a_failed_format_check(
        tmp_path, monkeypatch):
    source, spec_dict = _source(tmp_path)
    spec, proposal, _ = _parsed(source, spec_dict)
    seen = []

    def fake_build(src, sp, prop, facts, failed, private, *, run_command=None, timeout_cap=None):
        seen.append((failed, timeout_cap))
        return dict(ff.empty(), status="APPLIED", diff="diff --git a/x b/x\n", paths=[JAVA])
    monkeypatch.setattr(ff, "build", fake_build)
    public = tmp_path / "private/public"
    native_run._format_fix(source, spec, proposal, _visible("PASS", "COMMAND_SUCCEEDED"),
                           tmp_path / "private", public)
    native_run._format_fix(source, spec, proposal, _visible("FAIL", "TIMEOUT"),
                           tmp_path / "private", public)
    assert seen == [] and not public.exists()
    native_run._format_fix(source, spec, proposal, _visible("FAIL"), tmp_path / "private", public)
    assert seen == [(["std-be-05-spotless-check"], native_run.FORMAT_FIX_TIMEOUT_SECONDS)]
    assert sorted(p.name for p in public.iterdir()) == ["format-fix.diff", "format-fix.json"]

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(ff, "build", boom)
    native_run._format_fix(source, spec, proposal, _visible("FAIL"), tmp_path / "private",
                           tmp_path / "other")   # never raises


def test_format_fix_runs_after_every_existing_step_of_a_failed_attempt():
    text = (ROOT / "pilot/worker_v08/native_run.py").read_text("utf-8")
    body = text[text.index("    if outcome.receipt[\"status\"] != \"PASS\":"):]
    branch = body[:body.index("        return False")]
    assert branch.index("_examiner_control(") < branch.index("finalize(") < branch.index("_format_fix(")
    # The feedback and status receipts are written before, and untouched by, the fix.
    fix = text[text.index("def _format_fix("):text.index("def _control_receipt(")]
    for name in ('"feedback.json"', '"status.json"', '"attempt-proof.json"', "_control_receipt("):
        assert name not in fix
    assert native_run.FORMAT_FIX_TIMEOUT_SECONDS < 600


def _feedback(attempt=2):
    return {"schema_version": fd.SCHEMA, "attempt": attempt, "kind": "VISIBLE_ACCEPTANCE_ONLY",
            "commands": [{"name": "std-be-05-spotless-check", "status": "FAIL",
                          "reason": "EXIT_NONZERO", "returncode": 1,
                          "stdout_excerpt": "", "stderr_excerpt": "violations"}]}


def _publisher(tmp_path, monkeypatch, comments=0):
    import request_lifecycle
    from pilot.orchestrator import request_lifecycle as rl
    monkeypatch.setattr(fd, "issue_for_task", lambda root, task: 77)
    for module in (rl, request_lifecycle):
        monkeypatch.setattr(module, "request_state", lambda *a, **k: rl.OPEN)
    posted = []
    existing = [{"user": {"login": "someone"}, "body": "x"}] * comments

    def run(*args):
        if args[:2] == ("gh", "api"):
            page = int(args[2].rsplit("page=", 1)[1])
            return json.dumps(existing[(page - 1) * 100: page * 100])
        posted.append(args[args.index("--body") + 1])
        existing.append({"user": {"login": "github-actions[bot]"}, "body": posted[-1]})
        return ""
    return run, (lambda route: {"number": 77, "state": "open"}), posted


def _fix(diff="diff --git a/x b/x\n-   int  a=1;\n+    int a = 1;\n"):
    return dict(ff.empty(), status="APPLIED", reason="FORMAT_DIFF_READY", paths=[JAVA],
                diff=diff, diff_chars=len(diff))


def test_attempt_notice_is_its_own_comment_once_per_attempt(tmp_path, monkeypatch):
    run, api, posted = _publisher(tmp_path, monkeypatch)
    sha = "c" * 40
    assert ff.publish(run, api, ff.REPO, tmp_path, TASK, sha, 2, _fix(), 4242) == "FORMAT_FIX_PUBLISHED"
    body = posted[-1]
    assert body.startswith(f"<!-- LF_NATIVE_FORMAT_FIX:{TASK}:{sha}:2 -->\n")
    assert "LF_NATIVE_VISIBLE_FEEDBACK" not in body
    assert "### Formato: `spotless:apply` sobre tu parche" in body and "+    int a = 1;" in body
    assert "actions/runs/4242" in body and len(body) < 65_000
    assert ff.publish(run, api, ff.REPO, tmp_path, TASK, sha, 2, _fix(), 4242) == \
        "FORMAT_FIX_ALREADY_PUBLISHED"
    assert ff.publish(run, api, ff.REPO, tmp_path, TASK, sha, 2, None, 4242) == \
        "FORMAT_FIX_NOT_APPLICABLE"
    assert ff.publish(run, api, ff.REPO, tmp_path, TASK, sha, 2, ff.empty(), 4242) == \
        "FORMAT_FIX_NOT_APPLICABLE"
    assert len(posted) == 1


def test_attempt_notice_keeps_room_for_the_ledgers_feedback_comments(tmp_path, monkeypatch):
    run, api, posted = _publisher(tmp_path, monkeypatch, comments=fd.MAX - ff.COMMENT_HEADROOM)
    assert ff.publish(run, api, ff.REPO, tmp_path, TASK, "c" * 40, 2, _fix(), 1) == \
        "FORMAT_FIX_SKIPPED_ISSUE_NEAR_COMMENT_LIMIT"
    assert posted == []


def test_attempt_notice_keeps_the_comment_under_githubs_limit(tmp_path, monkeypatch):
    run, api, posted = _publisher(tmp_path, monkeypatch)
    big = "diff --git a/x b/x\n" + ("+" + "y" * 99 + "\n") * 2000
    ff.publish(run, api, ff.REPO, tmp_path, TASK, "c" * 40, 2, _fix(big), 4242)
    body = posted[-1]
    assert len(body) <= 65_000 and "Diff recortado" in body
    assert "`native-format-fix` de la corrida https://github.com/" + ff.REPO + "/actions/runs/4242" in body


def test_read_drops_only_the_notice_when_the_file_is_unsafe(tmp_path):
    good = dict(ff.empty(), status="APPLIED", diff="diff\n", paths=[JAVA])
    path = tmp_path / "format-fix.json"
    assert ff.read(None) is None and ff.read(path) is None
    path.write_text(json.dumps(good))
    assert ff.read(path) == good
    for bad in (dict(good, extra=1), dict(good, status="WEIRD"), dict(good, diff="holdout x"),
                dict(good, schema_version="X"), dict(good, paths=[3])):
        path.write_text(json.dumps(bad))
        assert ff.read(path) is None
    path.write_text("not json")
    assert ff.read(path) is None


def test_the_visible_feedback_delivery_is_not_edited():
    # Pinned consumer of the attempt ledger (S2 R3-07): byte-identical.
    import test_s2_r1
    path = "pilot/worker_v08/native_feedback_delivery.py"
    assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == test_s2_r1.LEDGER_PINNED[path]


def test_cli_publishes_only_for_a_claimed_attempt_of_this_run(tmp_path, monkeypatch):
    public = tmp_path / "public"
    public.mkdir()
    report = public / "format-fix.json"
    report.write_text(json.dumps(_fix()))
    args = ["publish", "--control", str(tmp_path), "--task", TASK, "--sha", "c" * 40,
            "--attempt", "2", "--run-id", "55", "--report", str(report)]
    monkeypatch.setenv("GITHUB_REPOSITORY", ff.REPO)
    monkeypatch.setenv("GITHUB_RUN_ID", "55")
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert ff.main(args) == 1
    monkeypatch.setenv("GH_TOKEN", "x")
    assert ff.main(args) == 0          # no attempt proof: nothing published
    (public / "attempt-proof.json").write_text(json.dumps(
        {"task_id": TASK, "attempt": 1, "run_id": 55, "task_pack_sha256": PACK}))
    assert ff.main(args) == 1          # proof of another attempt
    seen = []
    monkeypatch.setattr(ff, "publish", lambda *a: seen.append(a) or "FORMAT_FIX_PUBLISHED")
    (public / "attempt-proof.json").write_text(json.dumps(
        {"task_id": TASK, "attempt": 2, "run_id": 55, "task_pack_sha256": PACK}))
    assert ff.main(args) == 0 and seen and seen[0][7]["status"] == "APPLIED"


def test_workflow_uploads_the_fix_apart_and_publishes_it_after_the_feedback():
    doc = yaml.safe_load((ROOT / ".github/workflows/worker-native.yml").read_text("utf-8"))
    steps = doc["jobs"]["native"]["steps"]
    names = [s.get("name") for s in steps]
    bundle = steps[names.index("Upload cost and visible-only feedback")]
    # The feedback bundle keeps its exact three files (integration reads it exactly).
    assert [line.rsplit("/", 1)[-1] for line in bundle["with"]["path"].splitlines() if line.strip()] == [
        "feedback.json", "cost.json", "status.json"]
    upload = steps[names.index("Upload format fix of a failed format check (CHG-0964)")]
    assert upload["with"]["name"] == ff.ARTIFACT
    assert upload["if"] == "always()" and upload["with"]["if-no-files-found"] == "ignore"
    t22_name = "Publish schema-checked visible native feedback to original request issue (T22)"
    t22 = steps[names.index(t22_name)]
    assert "format" not in t22["run"]
    notice_name = "Publish format fix of a failed format check to the request issue (CHG-0964)"
    notice = steps[names.index(notice_name)]
    assert names.index(t22_name) + 1 == names.index(notice_name)
    assert notice["if"] == t22["if"] and notice["continue-on-error"] is True
    assert notice["timeout-minutes"] == 2
    assert "native_format_fix.py publish" in notice["run"]
    assert '--report "$report"' in notice["run"]


def test_continuous_mode_tells_the_constructor_to_use_the_format_diff():
    text = (ROOT / "pilot/orchestrator/MODO_CONTINUO.md").read_text("utf-8")
    line = next(l for l in text.splitlines() if "CHG-0964" in l)
    for needle in ("spotless:apply", "`git diff` **completo**", "format-fix.diff",
                   "prueba previa", "LF_NATIVE_FORMAT_FIX:<tarea>:<SHA-de-propuesta>:<intento>",
                   "después del feedback visible", "no información del examen"):
        assert needle in line, needle
