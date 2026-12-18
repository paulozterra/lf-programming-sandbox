"""CHG-1103: deployment package of a complete request (offline, synthetic git)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import generate_package as g  # noqa: E402
import package_v2  # noqa: E402

DEPLOY = json.loads((ROOT / "pilot/config/projects/sandbox.json").read_text(encoding="utf-8"))["deploy"]
MIG = DEPLOY["migrations"]["path"]
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


class Repo:
    """A throwaway repository with Train-style merges (CHG-1023: own config only)."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.env = {**os.environ, **IDENTITY}
        self.run("init", "-q", "-b", "main")
        self.write("README.md", "base\n")
        self.commit("base")

    def run(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self, message: str) -> str:
        self.run("add", "-A")
        self.run("commit", "-q", "--allow-empty", "-m", message)
        return self.run("rev-parse", "HEAD")

    def merge(self, pr: int, title: str, files: dict[str, str]) -> str:
        """A first-parent Train merge: 'Merge PR #N via sandbox-train' + PR title."""
        main = self.run("rev-parse", "HEAD")
        self.run("checkout", "-q", "-b", f"pr{pr}")
        for path, text in files.items():
            self.write(path, text)
        self.commit(title)
        self.run("checkout", "-q", "main")
        self.run("merge", "-q", "--no-ff", f"pr{pr}", "-m", f"Merge PR #{pr} via sandbox-train\n\n{title}")
        assert self.run("rev-parse", "HEAD^1") == main
        return self.run("rev-parse", "HEAD")


# The synthetic repositories carry no project configuration: they use the
# requests folder of this repository's active project.
REQUESTS_ROOT = g.requests_root(ROOT)


@pytest.fixture(autouse=True)
def _project_storage(monkeypatch):
    monkeypatch.setattr(g, "requests_root", lambda root: REQUESTS_ROOT)


def test_requests_root_comes_from_the_project_storage():
    from pilot.config import project_config

    assert REQUESTS_ROOT == project_config.storage(root=ROOT)["requests_root"].rstrip("/")


@pytest.fixture
def repo(tmp_path):
    r = Repo(tmp_path / "repo")
    r.merge(10, "intake req-7", {"pilot/runs/req-7/request.md": "Implementa algo\n"})
    return r


def outcome(merged: dict[str, str]) -> dict:
    return {"stage": g.COMPLETE, "merged": merged, "planned": list(merged)}


def build(repo, merged, **kw):
    head = repo.run("rev-parse", "HEAD")
    return g.build(repo.root, "req-7", outcome(merged), DEPLOY, head,
                   ci_run=kw.pop("ci_run", "https://github.com/o/r/actions/runs/1"),
                   generated_at="2026-12-18T00:00:00Z", **kw)


def test_package_of_a_complete_request_is_valid_and_sealed(repo):
    base = repo.run("rev-parse", "HEAD^1")
    a = repo.merge(11, "[DRAFT][CP3.5][CHG-0901] Verified native req7backend1 run 1",
                   {"apps/time-service/src/main/java/A.java": "class A {}\n",
                    f"{MIG}/V2__b.sql": "select 2;\n", f"{MIG}/V10__c.sql": "select 10;\n"})
    b = repo.merge(12, "[DRAFT][CP3.5][CHG-0902] Verified native req7frontend2 run 2",
                   {"apps/time-service/Dockerfile": "FROM x\n"})
    package = build(repo, {"SOL-002": b, "SOL-001": a})
    report = package_v2.validate(package, DEPLOY)
    assert report["valid"], report["errors"]
    assert package["identity"]["package_sha256"] == package_v2.package_sha256(package)
    ident = package["identity"]
    assert ident["request"] == "req-7" and ident["commit_sha"] == repo.run("rev-parse", "HEAD")
    assert ident["lots"] == [{"lot": "SOL-001", "pr": 11, "chg": "CHG-0901"},
                             {"lot": "SOL-002", "pr": 12, "chg": "CHG-0902"}]
    assert (ident["pr"], ident["chg"]) == (12, "CHG-0902")  # the lot that completed the request
    assert ident["compared_to"] == {"kind": "request_base", "commit_sha": base, "package": None}
    assert ident["profile_sha256"] == g.profile_sha256(DEPLOY)
    assert package["project"] == "lf-sandbox" and package["environments"] == ["local"]
    units = {u["name"]: u for u in package["units"]}
    assert units["time-service"]["changed"] and not units["web"]["changed"]
    assert units["time-service"]["build"]["dockerfile"] == "apps/time-service/Dockerfile"
    assert units["web"]["build"]["dockerfile"] is None  # declared, absent on main: a gap
    assert [m["file"] for m in package["database"]["migrations"]] == ["V2__b.sql", "V10__c.sql"]
    assert [m["order"] for m in package["database"]["migrations"]] == [1, 2]
    assert package["risk"]["level"] == "medium" and "V2__b.sql" in package["risk"]["rollback"]
    assert package["runtime"]["time-service"]["env"] == DEPLOY["units"][0]["env"]
    assert all("value" not in e for u in package["runtime"].values() for e in u["env"])
    codes = {x["code"] for x in report["gaps"]}
    assert codes == {"PACKAGE_GAP:units.build.dockerfile"}


def test_checksum_is_sha256_of_the_file_at_the_sha(repo):
    import hashlib
    a = repo.merge(11, "[CHG-0901] lot", {f"{MIG}/V2__b.sql": "select 2;\n"})
    package = build(repo, {"SOL-001": a})
    assert package["database"]["migrations"][0]["checksum"] == hashlib.sha256(b"select 2;\n").hexdigest()


def test_no_migrations_low_risk_and_rollback_says_so(repo):
    a = repo.merge(11, "[CHG-0901] lot", {"frontend/src/x.ts": "export {}\n"})
    package = build(repo, {"SOL-001": a})
    assert package["risk"]["level"] == "low"
    assert package["risk"]["rollback"] == "Redesplegar la imagen anterior (web). Este pedido no trae migraciones."
    assert package["database"] == {"migrations": [], "path": MIG}


def test_rewritten_applied_migration_is_a_breaking_high_risk(repo):
    repo.merge(9, "[CHG-0900] earlier", {f"{MIG}/V1__a.sql": "select 1;\n"})
    repo.run("checkout", "-q", "main")
    # The request base must be after V1: bring the request in again (a new intake).
    repo.merge(13, "intake req-8", {"pilot/runs/req-8/request.md": "x\n"})
    a = repo.merge(14, "[CHG-0903] lot", {f"{MIG}/V1__a.sql": "select 11;\n"})
    head = repo.run("rev-parse", "HEAD")
    package = g.build(repo.root, "req-8", outcome({"SOL-001": a}), DEPLOY, head, ci_run=None)
    assert package["risk"]["level"] == "high"
    assert package["risk"]["breaking_changes"] == ["Migración ya aplicada modificada: V1__a.sql"]
    report = package_v2.validate(package, DEPLOY)
    assert report["valid"]
    assert {"PACKAGE_GAP:quality.ci_run", "PACKAGE_GAP:quality.integration_tests"} <= {
        x["code"] for x in report["gaps"]}


def test_units_change_since_the_previous_package_of_the_project(repo):
    first = repo.merge(11, "[CHG-0901] lot", {"apps/time-service/A.java": "1\n", "frontend/a.ts": "1\n"})
    previous = build(repo, {"SOL-001": first})
    name = g.package_name("req-6", previous["identity"]["commit_sha"])
    previous["identity"]["request"] = "req-6"
    repo.merge(15, "package", {f"{g.PACKAGES_DIR}/{name}.json": json.dumps(package_v2.seal(previous))})
    later = repo.merge(16, "[CHG-0904] lot", {"frontend/b.ts": "2\n"})
    package = build(repo, {"SOL-001": first, "SOL-002": later})
    assert package["identity"]["compared_to"] == {
        "kind": "previous_package", "commit_sha": previous["identity"]["commit_sha"], "package": name}
    units = {u["name"]: u["changed"] for u in package["units"]}
    assert units == {"time-service": False, "web": True}


def test_package_of_another_project_is_not_a_previous_package(repo):
    a = repo.merge(11, "[CHG-0901] lot", {"frontend/a.ts": "1\n"})
    other = build(repo, {"SOL-001": a})
    other["project"] = "other"
    other["identity"]["request"] = "req-6"
    repo.merge(15, "package", {f"{g.PACKAGES_DIR}/other.json": json.dumps(other)})
    package = build(repo, {"SOL-001": a})
    assert package["identity"]["compared_to"]["kind"] == "request_base"


# -- idempotence, gates and publication ------------------------------------------

class FakeAPI:
    def __init__(self, ci="success", comments=()):
        self.calls_made = []
        self.ci = ci
        self.comments = list(comments)
        self.calls = 0

    def call(self, method, path, payload=None):
        self.calls += 1
        self.calls_made.append((method, path, payload))
        if "/actions/workflows/ci.yml/runs" in path:
            if self.ci is None:
                return {"workflow_runs": []}
            conclusion = "success" if self.ci == "success" else None
            status = "completed" if self.ci in ("success", "failure") else "in_progress"
            if self.ci == "failure":
                conclusion = "failure"
            return {"workflow_runs": [{"id": 77, "status": status, "conclusion": conclusion,
                                       "run_attempt": 1, "created_at": "2026-12-18T00:00:00Z"}]}
        if path.endswith("/comments?per_page=100&page=1"):
            return self.comments
        if method == "POST" and path.endswith("/pulls"):
            return {"html_url": "https://github.com/o/r/pull/99"}
        return {}


@pytest.mark.parametrize("state, expected", [("success", "success"), ("running", "wait"),
                                             ("failure", "wait"), (None, "wait")])
def test_main_ci_must_be_green_on_the_sha(state, expected):
    verdict, url = g.main_ci(FakeAPI(ci=state), "a" * 40)
    assert verdict == expected
    assert (url is not None) == (expected == "success")


def test_already_packaged_by_file_branch_or_issue_marker(repo, tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    repo.run("remote", "add", "origin", str(origin))
    repo.run("push", "-q", "origin", "main")
    head = repo.run("rev-parse", "HEAD")
    assert g.already_packaged(repo.root, "req-7", head, FakeAPI()) is None
    marked = FakeAPI(comments=[{"body": g.marker("req-7"), "user": {"login": g.BOT}}])
    assert g.already_packaged(repo.root, "req-7", head, marked) == "PACKAGE_COMMENTED"
    forged = FakeAPI(comments=[{"body": g.marker("req-7"), "user": {"login": "someone"}}])
    assert g.already_packaged(repo.root, "req-7", head, forged) is None
    repo.run("push", "-q", "origin", f"main:refs/heads/{g.BRANCH_PREFIX}req-7-{head[:12]}")
    assert g.already_packaged(repo.root, "req-7", head, FakeAPI()) == "PACKAGE_BRANCH_EXISTS"
    repo.merge(20, "package", {f"{g.PACKAGES_DIR}/req-7-{head[:12]}.json": "{}"})
    assert g.already_packaged(repo.root, "req-7", repo.run("rev-parse", "HEAD"), None) == "PACKAGE_ON_MAIN"
    assert g.already_packaged(repo.root, "req-70", repo.run("rev-parse", "HEAD"), None) is None


def test_publish_opens_a_draft_with_only_the_package_and_comments_the_gaps(repo, tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    repo.run("remote", "add", "origin", str(origin))
    a = repo.merge(11, "[CHG-0901] lot", {"frontend/a.ts": "1\n"})
    repo.run("push", "-q", "origin", "main")
    package = build(repo, {"SOL-001": a})
    report = package_v2.validate(package, DEPLOY)
    api = FakeAPI()
    os.environ.update(IDENTITY)
    try:
        done = g.publish(repo.root, api, "req-7", package, report)
    finally:
        for key in IDENTITY:
            os.environ.pop(key, None)
    head = package["identity"]["commit_sha"]
    name = f"req-7-{head[:12]}"
    assert done["branch"] == g.BRANCH_PREFIX + name
    files = subprocess.run(["git", "--git-dir", str(origin), "diff", "--name-only", head, done["branch"]],
                           capture_output=True, text=True, check=True).stdout.split()
    assert files == [f"{g.PACKAGES_DIR}/{name}.json"]
    stored = subprocess.run(["git", "--git-dir", str(origin), "show", f"{done['branch']}:{files[0]}"],
                            capture_output=True, text=True, check=True).stdout
    assert json.loads(stored) == package
    methods = [(m, p.split("?")[0]) for m, p, _ in api.calls_made]
    assert methods == [("POST", f"/repos/{g.REPO}/pulls"),
                       ("POST", f"/repos/{g.REPO}/actions/workflows/ci.yml/dispatches"),
                       ("POST", f"/repos/{g.REPO}/issues/7/comments")]
    pr = api.calls_made[0][2]
    assert pr["draft"] is True and pr["base"] == "main" and pr["head"] == done["branch"]
    comment = api.calls_made[2][2]["body"]
    assert comment.startswith(g.marker("req-7")) and name in comment
    assert "PACKAGE_GAP:units.build.dockerfile" in comment
    assert "ready-to-merge" not in json.dumps(api.calls_made[1:])  # never labels


def test_publish_refuses_when_main_moved(repo, tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    repo.run("remote", "add", "origin", str(origin))
    a = repo.merge(11, "[CHG-0901] lot", {"frontend/a.ts": "1\n"})
    package = build(repo, {"SOL-001": a})
    repo.merge(12, "other", {"x.txt": "y\n"})
    repo.run("push", "-q", "origin", "main")
    api = FakeAPI()
    os.environ.update(IDENTITY)
    try:
        with pytest.raises(g.GenerateError, match="MAIN_MOVED_BEFORE_DRAFT"):
            g.publish(repo.root, api, "req-7", package, package_v2.validate(package, DEPLOY))
    finally:
        for key in IDENTITY:
            os.environ.pop(key, None)
    assert api.calls_made == []


def run_publish(monkeypatch, repo, *, deploy=DEPLOY, complete=None, ci="success", baseline=()):
    monkeypatch.setenv("GH_TOKEN", "x")
    api = FakeAPI(ci=ci)
    monkeypatch.setattr(g, "GitHub", lambda token: api)
    monkeypatch.setattr(g, "deploy_section", lambda root: deploy)
    monkeypatch.setattr(g, "complete_requests", lambda root: complete or [])
    monkeypatch.setattr(g, "load_config", lambda: {"baseline_requests": list(baseline)})
    monkeypatch.setattr(g, "already_packaged", lambda *a: None)
    published = []
    monkeypatch.setattr(g, "publish", lambda root, api, slug, package, report:
                        published.append((slug, package)) or {"name": slug, "pr": "u"})
    return api, published


def test_profile_without_deploy_does_nothing(monkeypatch, repo, capsys):
    api, published = run_publish(monkeypatch, repo, deploy=None)
    assert g.run_publish(repo.root, None) == 0
    assert "DEPLOY_PACKAGE_SKIPPED:PROFILE_WITHOUT_DEPLOY" in capsys.readouterr().out
    assert api.calls == 0 and published == []


def test_baseline_requests_and_red_ci_publish_nothing(monkeypatch, repo, capsys):
    a = repo.merge(11, "[CHG-0901] lot", {"frontend/a.ts": "1\n"})
    complete = [("req-7", outcome({"SOL-001": a}))]
    api, published = run_publish(monkeypatch, repo, complete=complete, baseline=["req-7"])
    assert g.run_publish(repo.root, None) == 0 and published == [] and api.calls == 0
    api, published = run_publish(monkeypatch, repo, complete=complete, ci="running")
    assert g.run_publish(repo.root, None) == 0 and published == []
    assert "DEPLOY_PACKAGE_WAIT_MAIN_CI:req-7" in capsys.readouterr().out


def test_green_ci_publishes_one_valid_package_per_request(monkeypatch, repo, capsys):
    a = repo.merge(11, "[CHG-0901] lot", {"frontend/a.ts": "1\n"})
    complete = [("req-7", outcome({"SOL-001": a})), ("req-9", outcome({"SOL-001": a}))]
    api, published = run_publish(monkeypatch, repo, complete=complete)
    monkeypatch.setattr(g, "request_base", lambda root, slug, head: repo.run("rev-parse", "HEAD~1"))
    assert g.run_publish(repo.root, "req-7") == 0
    assert [slug for slug, _ in published] == ["req-7"]
    assert published[0][1]["quality"]["ci_run"] == f"https://github.com/{g.REPO}/actions/runs/77"
    assert "API_CALLS:DEPLOY_PACKAGE:1" in capsys.readouterr().err


# main when the generator's baseline was written (CHG-0972: real requests are
# read pinned to a commit, never from the live tree).
MAIN_D7E52F9 = "d7e52f940ad29e2c2f75d13c3d5d16b0f8a50a6c"
MAIN_4F57519 = "4f57519df7471ffb8d42a672a6f28b800785f2ce"


def _has(sha):
    return subprocess.run(["git", "cat-file", "-e", sha], cwd=ROOT, capture_output=True).returncode == 0


@pytest.mark.skipif(not _has(MAIN_D7E52F9), reason="needs the main history (fetch-depth: 0)")
def test_generator_config_lists_only_existing_requests():
    from pilot import pinned_repo

    config = g.load_config()
    for slug in config["baseline_requests"]:
        assert g.SLUG.fullmatch(slug)
        assert pinned_repo.files(f"{REQUESTS_ROOT}/{slug}/request.md", sha=MAIN_D7E52F9)


@pytest.mark.skipif(not (_has(MAIN_4F57519) and _has(MAIN_D7E52F9)),
                    reason="needs the main history (fetch-depth: 0)")
def test_real_req1226_dry_run_matches_the_template_example_shape(tmp_path, monkeypatch):
    from pilot import pinned_repo

    # The request's files pinned at d7e52f9 (T9 already recorded it complete),
    # a real Git checkout with history; the package is built at 4f57519, main
    # when its last lot merged. The deploy section is today's profile.
    pinned = pinned_repo.checkout(tmp_path / "pinned", sha=MAIN_D7E52F9, paths=None)
    monkeypatch.setattr(g, "deploy_section", lambda root: DEPLOY)
    out = tmp_path / "req-1226.json"
    assert g.main(["--dry-run", "--request", "req-1226", "--sha", MAIN_4F57519,
                   "--root", str(pinned), "--out", str(out)]) == 0
    package = json.loads(out.read_text(encoding="utf-8"))
    example = json.loads((HERE / "fixtures/sandbox-gap.json").read_text(encoding="utf-8"))
    assert package["project"] == example["project"]
    assert package["identity"]["repo"] == example["identity"]["repo"]
    assert package["runtime"]["time-service"]["env"] == example["runtime"]["time-service"]["env"]
    assert [u["name"] for u in package["units"]] == [u["name"] for u in example["units"]]
    assert package["identity"]["lots"][-1] == {"lot": "SOL-001", "pr": 1296, "chg": "CHG-0935"}
    assert {"lot": "SOL-002", "pr": 1260, "chg": "CHG-0910"} in package["identity"]["lots"]
