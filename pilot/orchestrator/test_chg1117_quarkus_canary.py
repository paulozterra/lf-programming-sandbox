"""CHG-1117: the Quarkus canary, offline. It runs in its own workflow
(.github/workflows/quarkus-canary.yml), never in ci.yml."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from pilot.orchestrator import exam_canary as today
from pilot.orchestrator import exam_canary_quarkus as qc
from pilot.orchestrator.exam_convention_v2 import lint as convention_lint
from pilot.orchestrator.publish_exam import FAIL_CODE, TRACE_KINDS, lint_script

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/quarkus-canary.yml"
OWN_FILES = {".github/workflows/quarkus-canary.yml", "pilot/orchestrator/exam_canary_quarkus.py",
             "pilot/orchestrator/fixtures/quarkus_canary/**",
             "pilot/orchestrator/test_chg1117_quarkus_canary.py"}


def test_the_source_is_one_pinned_commit_written_in_one_place():
    data = qc.source()
    assert re.fullmatch(r"[0-9a-f]{40}", data["commit_sha"])
    holders = subprocess.run(["git", "grep", "--untracked", "-l", data["commit_sha"], "--", "pilot", ".github"],
                             cwd=ROOT, capture_output=True, text=True).stdout.split()
    assert holders == ["pilot/orchestrator/fixtures/quarkus_canary/source.json"]


@pytest.mark.parametrize("field,value", [("commit_sha", "2ce3a2f"), ("commit_sha", "main"),
                                         ("repo", "https://github.com/x/y"), ("repo", "x")])
def test_a_malformed_source_is_refused(tmp_path, monkeypatch, field, value):
    data = json.loads(qc.SOURCE.read_text("utf-8"))
    data[field] = value
    (tmp_path / "source.json").write_text(json.dumps(data), "utf-8")
    monkeypatch.setattr(qc, "SOURCE", tmp_path / "source.json")
    with pytest.raises(SystemExit, match="QUARKUS_CANARY_SOURCE_INVALID"):
        qc.source()


def _clone(tmp_path: Path, monkeypatch, origin: str) -> tuple[Path, str]:
    repo = tmp_path / "clone"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test"]
    subprocess.run([*git, "init", "-q"], check=True)
    (repo / "f").write_text("x", "utf-8")
    subprocess.run([*git, "add", "f"], check=True)
    subprocess.run([*git, "commit", "-qm", "c"], check=True)
    subprocess.run([*git, "remote", "add", "origin", origin], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()
    pinned = {"schema_version": "LF_QUARKUS_CANARY_SOURCE_V1", "repo": "example/product",
              "commit_sha": head}
    (tmp_path / "source.json").write_text(json.dumps(pinned), "utf-8")
    monkeypatch.setattr(qc, "SOURCE", tmp_path / "source.json")
    return repo, head


def test_a_clone_of_the_pinned_repo_and_commit_passes(tmp_path, monkeypatch):
    repo, head = _clone(tmp_path, monkeypatch, "https://github.com/example/product.git")
    assert qc.verify(repo) == {"repo": "example/product", "commit_sha": head}


def test_another_origin_head_or_a_dirty_tree_is_refused_before_anything_runs(tmp_path, monkeypatch):
    repo, head = _clone(tmp_path, monkeypatch, "https://github.com/example/other.git")
    with pytest.raises(SystemExit, match="SOURCE_MISMATCH:origin"):
        qc.verify(repo)
    subprocess.run(["git", "-C", str(repo), "remote", "set-url", "origin",
                    "https://github.com/example/product.git"], check=True)
    (tmp_path / "source.json").write_text(json.dumps(
        {**json.loads((tmp_path / "source.json").read_text("utf-8")), "commit_sha": "0" * 40}), "utf-8")
    with pytest.raises(SystemExit, match="SOURCE_MISMATCH:head"):
        qc.verify(repo)
    (tmp_path / "source.json").write_text(json.dumps(
        {**json.loads((tmp_path / "source.json").read_text("utf-8")), "commit_sha": head}), "utf-8")
    (repo / "f").write_text("changed", "utf-8")
    with pytest.raises(SystemExit, match="SOURCE_MISMATCH:dirty"):
        qc.verify(repo)


@pytest.mark.parametrize("area", sorted(qc.CASES))
def test_each_exam_passes_the_publisher_lints_and_its_trace_names_every_code(area):
    script = (qc.FIXTURES / area.lower() / "exam.py").read_text("utf-8")
    lint_script(script)
    convention_lint(script)
    trace = json.loads((qc.FIXTURES / area.lower() / "trace.json").read_text("utf-8"))
    assert set(trace) == set(FAIL_CODE.findall(script))
    for entry in trace.values():
        assert entry["trace"].startswith(TRACE_KINDS) and entry["derived_from"] == [entry["trace"]]


@pytest.mark.parametrize("area", sorted(qc.CASES))
def test_every_mutant_writes_only_inside_its_lot(area):
    mutants = qc.FIXTURES / area.lower() / "mut"
    found = sorted(p for p in mutants.iterdir() if p.is_dir())
    assert found, area
    for mutant in found:
        files = [p.relative_to(mutant).as_posix() for p in mutant.rglob("*") if p.is_file()]
        assert files and set(files) <= set(qc.CASES[area]["write_paths"]), (mutant.name, files)


def test_the_backend_mutants_are_the_answer_and_the_layer_rule():
    names = sorted(p.name for p in (qc.FIXTURES / "backend" / "mut").iterdir())
    assert names == ["arch-domain-jakarta", "info-name"]
    probe = next((qc.FIXTURES / "backend/mut/arch-domain-jakarta").rglob("*.java")).read_text("utf-8")
    assert "package pe.saly.core.canary.domain;" in probe and "import jakarta.ws.rs." in probe
    script = (qc.FIXTURES / "backend" / "exam.py").read_text("utf-8")
    assert 'LAYER_RULE = "domain_sin_quarkus_jakarta_ni_jpa"' in script


def test_the_three_canaries_of_today_are_not_changed_or_reached():
    assert sorted(today.CANARIES) == ["BACKEND", "DATA", "FRONTEND"]
    # The new files are outside today's canary scope: its CI job does not run
    # for them, and its cases, fixtures and commands stay as they are.
    assert not today.in_scope(sorted(f.replace("/**", "/x") for f in OWN_FILES))
    assert all(not str(c.get("request", "")).startswith("req-99001") for c in today.CANARIES.values())
    assert not set(qc.CASES[a]["request"] for a in qc.CASES) & {c["request"] for c in today.CANARIES.values()}


def test_the_workflow_is_its_own_informative_and_not_required():
    flow = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    triggers = flow.get("on", flow.get(True))
    assert set(triggers) == {"workflow_dispatch", "pull_request"}
    assert set(triggers["pull_request"]["paths"]) == OWN_FILES
    assert flow["permissions"] == {"contents": "read"}
    (job,) = flow["jobs"].values()
    assert "informativo" in job["name"]
    from pilot.config.route_identity import REQUIRED_PR_CHECKS
    assert job["name"] not in REQUIRED_PR_CHECKS
    assert "quarkus" not in (ROOT / ".github/workflows/ci.yml").read_text("utf-8").lower().replace(
        "quarkus-hexagonal", "")
    checkout = job["steps"][0]
    assert checkout["with"]["persist-credentials"] is False


def test_findings_name_the_file_and_what_the_profile_should_give():
    for name, finding in qc.FINDINGS.items():
        assert (ROOT / finding["file"]).is_file(), name
        assert finding["function"] in (ROOT / finding["file"]).read_text("utf-8")
        assert finding["profile"]


def test_a_diagnostic_never_reads_as_ready(monkeypatch, capsys):
    monkeypatch.setattr(qc, "verify", lambda path: {"repo": "r", "commit_sha": "0" * 40})
    monkeypatch.setattr(qc, "run", lambda name, worktree, python: {
        "status": "EXAM_REFERENCE_FAILS_VISIBLE:std-be-05-spotless-check",
        "finding": "std-be-05-spotless-check",
        "diagnostic": {"status": "EXAM_READY_TO_PUBLISH"}})
    monkeypatch.setattr("sys.argv", ["x", "--worktree", "w", "--area", "BACKEND"])
    assert qc.main() == 0
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert out == ("QUARKUS_CANARY_VERDICT:empty:NOT_READY:"
                   "BACKEND=EXAM_REFERENCE_FAILS_VISIBLE:std-be-05-spotless-check")


def test_every_mutant_has_its_expected_failure_code_in_the_trace():
    for area, expected in qc.EXPECTED_CODES.items():
        mutants = {p.name for p in (qc.FIXTURES / area.lower() / "mut").iterdir() if p.is_dir()}
        assert set(expected) == mutants, area
        trace = json.loads((qc.FIXTURES / area.lower() / "trace.json").read_text("utf-8"))
        assert all(code in trace and not trace[code]["trace"].startswith("env:")
                   for code in expected.values()), area


def test_each_measure_row_runs_on_tracked_files_without_a_target(tmp_path):
    repo = tmp_path / "clone"
    (repo / "core" / "target").mkdir(parents=True)
    (repo / "core" / "target" / "left.jar").write_text("x", "utf-8")
    (repo / "core" / "pom.xml").write_text("<project/>", "utf-8")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "core/pom.xml"], check=True)
    copy = qc.tracked_copy(repo, tmp_path / "work")
    assert (copy / "core" / "pom.xml").is_file() and not (copy / "core" / "target").exists()


def test_the_transfer_and_resolver_lines_are_counted_apart():
    out = ("Downloading from google-maven-central: https://x/a.pom\n"
           "Downloaded from google-maven-central: https://x/a.pom (0 B at 0 B/s)\n"
           "[INFO] Downloaded from central: https://y/b.jar (1 kB at 1 kB/s)\n"
           "WARN [org.ecl.aet.int.imp.DefaultArtifactResolver] something\n")
    row = qc._row(0, out, 1.0, mode="explicit", goal="verify")
    assert (row["transfer_lines"], row["resolver_warning_lines"]) == (3, 1)
    assert (row["central"], row["mirror"]) == (1, 1)
