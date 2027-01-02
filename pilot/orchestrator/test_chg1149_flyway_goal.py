"""CHG-1149 (E3): the migration cycle of a DATA lot whose product does not
migrate at start runs the product's own Flyway goal; the sandbox starts its
service as before. No Maven, no database."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "pilot/orchestrator"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import generate_chain  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402
from pilot.orchestrator import data_flyway_restart as dfr  # noqa: E402

GOAL = "org.flywaydb:flyway-maven-plugin:11.20.3:migrate"
SALY = pc.area_component("DATA", "maven", "saly")
SANDBOX = pc.area_component("DATA", "maven", "sandbox")


@pytest.fixture
def ran(monkeypatch):
    """Every program the script would run, answered with exit 0."""
    calls = []

    def run(argv, **kw):
        calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(dfr.subprocess, "run", run)
    monkeypatch.setattr(dfr.subprocess, "Popen", lambda *a, **k: pytest.fail("no service is started"))
    for name, value in {"DB_URL": "jdbc:postgresql://127.0.0.1:5432/pilot", "DB_USERNAME": "pilot",
                        "DB_PASSWORD": "x"}.items():
        monkeypatch.setenv(name, value)
    return calls


def test_the_product_runs_its_own_goal_up_to_the_version(monkeypatch, ran):
    monkeypatch.setattr(dfr, "component", lambda: SALY)
    goal = dfr.runner(SALY)
    # It is, word for word, a goal that filled the lot's cache: it runs offline.
    assert goal in SALY["commands"]["prepare_cache"] and goal[-1] == GOAL
    assert ran == []                       # nothing is packaged
    dfr.start(goal, 3)
    ((argv, kw),) = ran
    assert argv == [*goal, "-Dflyway.target=3", "-Dflyway.locations=filesystem:"
                    + (ROOT / SALY["migrations_root"]).as_posix()]
    assert (kw["env"]["FLYWAY_URL"], kw["env"]["FLYWAY_USER"]) == ("jdbc:postgresql://127.0.0.1:5432/pilot", "pilot")
    assert not any("x" == part or "PASSWORD" in part for part in argv)
    assert dfr.rollback_dir() == ROOT / SALY["commands"]["rollback_root"]


def test_the_cycle_is_the_same_one(monkeypatch, tmp_path):
    from pilot.orchestrator.test_data_flyway_restart import FakeDatabase, no_history, proper, undo_file
    db = FakeDatabase(proper)
    db.install(monkeypatch)
    monkeypatch.setattr(dfr, "start", dfr.start)
    assert dfr.cycle(["mvn", GOAL], undo_file(tmp_path))["status"] == "PASS" and db.starts == 2
    FakeDatabase(no_history).install(monkeypatch)
    with pytest.raises(dfr.Failed, match="DATA_FLYWAY_U_HISTORY_NOT_REVERTED"):
        dfr.cycle(["mvn", GOAL], undo_file(tmp_path))


def test_a_failed_migration_names_the_sql_error(monkeypatch, ran):
    monkeypatch.setattr(dfr, "component", lambda: SALY)
    out = "[INFO] x\n[ERROR] Message    : ERROR: syntax error\n[ERROR]\n" + "[ERROR] help\n" * 40
    monkeypatch.setattr(dfr.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 1, out, ""))
    with pytest.raises(dfr.Failed) as caught:
        dfr.start(["mvn", GOAL], 1)
    assert caught.value.code == "DATA_FLYWAY_START_FAILED" and "syntax error" in caught.value.detail


def test_without_a_database_nothing_runs(monkeypatch, ran):
    monkeypatch.delenv("DB_URL")
    with pytest.raises(dfr.Failed, match="DATA_FLYWAY_ENV_DATABASE"):
        dfr.start(["mvn", GOAL], 1)
    assert ran == []


def test_a_product_without_one_goal_is_refused_when_planned_and_when_run(monkeypatch):
    paths = ["core/src/main/resources/db/migration/V2__a.sql", "core/src/main/resources/db/rollback/U2__a.sql"]
    real = pc._repo_config
    for goals in ([], [SALY["commands"]["prepare_cache"][1]] * 2):
        profile = copy.deepcopy(real("saly"))
        profile["components"]["core"]["commands"]["prepare_cache"] = goals
        with pytest.raises(dfr.Failed, match="DATA_FLYWAY_NOT_CONFIGURED"):
            dfr.runner(profile["components"]["core"])
        monkeypatch.setattr(pc, "_repo_config", lambda project=None, p=profile: json.loads(json.dumps(p)))
        with pytest.raises(ValueError, match="T3_DATA_FLYWAY_RESTART_NOT_CONFIGURED"):
            generate_chain.acceptance("DATA", paths, data_chain=[], data_flyway=True, project="saly")
    monkeypatch.setattr(pc, "_repo_config", real)
    names = [c["name"] for c in generate_chain.acceptance("DATA", paths, data_chain=[], data_flyway=True, project="saly")]
    assert names[-1] == "data-flyway-restart-visible"


def test_the_sandbox_still_starts_its_service(monkeypatch):
    seen = []
    monkeypatch.setattr(dfr, "package", lambda pom: seen.append(pom) or Path("app.jar"))
    assert dfr.runner(SANDBOX) == Path("app.jar") and seen == [SANDBOX["build_file"]]
    monkeypatch.setattr(dfr.subprocess, "Popen", lambda argv, **k: seen.append(argv) or (_ for _ in ()).throw(OSError()))
    with pytest.raises(dfr.Failed, match="DATA_FLYWAY_ENV_JAVA"):
        dfr.start(Path("app.jar"), 2)
    assert seen[1] == ["java", "-jar", "app.jar", "--server.port=0", "--spring.flyway.target=2"]
    monkeypatch.setattr(dfr, "component", lambda: SANDBOX)
    assert dfr.rollback_dir() == ROOT / "apps/time-service/src/main/resources/db/rollback"
