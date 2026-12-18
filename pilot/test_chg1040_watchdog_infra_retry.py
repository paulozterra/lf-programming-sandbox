"""CHG-1040: the route watchdog and T21's relaunch (offline).

The original automatic Worker run that failed before the admission is not
notified while T21 relaunches it (or still can, for one hour); the relaunch
itself is notified as always when it fails."""
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
spec = importlib.util.spec_from_file_location("request_failure_notify", HERE / "request_failure_notify.py")
notify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notify)

from pilot.orchestrator.native_infra_retry import RETRY_GRACE_SECONDS  # noqa: E402
from pilot.orchestrator.test_t21_native_infra_retry import job_failing  # noqa: E402

TASK = "req1426backend3"
SHA = "c4ead05ca3893b0b9c4f53a07cd1d8be0a413b19"
ENDED = datetime(2026, 12, 18, 20, 1, 19, tzinfo=timezone.utc)
WORKER = ".github/workflows/worker-native.yml"


def run(title=f"lf-native-auto-lf/native-proposal/{TASK}-{SHA}", event="workflow_run",
        conclusion="failure", id=50377212738):
    return {"id": id, "path": WORKER, "event": event, "conclusion": conclusion, "display_title": title,
            "updated_at": ENDED.strftime("%Y-%m-%dT%H:%M:%SZ")}


class Api:
    def __init__(self, rows=()):
        self.rows, self.reads = list(rows), []

    def api(self, method, path, body=None):
        assert method == "GET"
        self.reads.append(path)
        assert path == "/actions/workflows/worker-native.yml/runs?per_page=100"
        return {"workflow_runs": self.rows}


CHECKOUT = [job_failing("Checkout trusted main control code")]
RETRY = {"id": 50381322462, "event": "workflow_dispatch",
         "display_title": f"lf-native-infra-retry-{TASK}-{SHA}"}


def test_real_case_relaunched_is_not_notified():
    api = Api([RETRY, run()])
    assert notify.infra_retry_deferral(api, run(), CHECKOUT, ENDED + timedelta(hours=5)) == notify.INFRA_RELAUNCHED
    assert len(api.reads) == 1


def test_waits_one_hour_for_the_relaunch_then_notifies_as_before():
    api = Api([run()])
    assert notify.infra_retry_deferral(api, run(), CHECKOUT, ENDED + timedelta(minutes=2)) == notify.INFRA_PENDING
    late = ENDED + timedelta(seconds=RETRY_GRACE_SECONDS)
    assert notify.infra_retry_deferral(api, run(), CHECKOUT, late) is None


def test_after_admission_or_other_runs_notify_as_before_without_reads():
    api = Api([RETRY])
    after = [job_failing("Execute original run_verified_worker using native proposal (single attempt)")]
    assert notify.infra_retry_deferral(api, run(), after, ENDED) is None
    manual = run(title=f"lf-native-{TASK}-a1-{SHA}", event="workflow_dispatch")
    assert notify.infra_retry_deferral(api, manual, CHECKOUT, ENDED) is None
    assert notify.infra_retry_deferral(api, run(conclusion="timed_out"), CHECKOUT, ENDED) is None
    other = dict(run(), path=".github/workflows/ci.yml")
    assert notify.infra_retry_deferral(api, other, CHECKOUT, ENDED) is None
    assert api.reads == []


def test_a_relaunch_with_another_sha_or_event_does_not_count():
    api = Api([dict(RETRY, display_title=f"lf-native-infra-retry-{TASK}-{'d' * 40}"),
               dict(RETRY, event="workflow_run")])
    assert notify.infra_retry_deferral(api, run(), CHECKOUT, ENDED + timedelta(hours=2)) is None


def test_the_relaunch_itself_is_bound_to_its_request_and_notified():
    relaunch = run(title=f"lf-native-infra-retry-{TASK}-{SHA}", event="workflow_dispatch", id=50381322462)
    assert notify._worker_title_task(relaunch) == TASK
    # Its own failure is never deferred (it is not the automatic run).
    assert notify.infra_retry_deferral(Api(), relaunch, CHECKOUT, ENDED) is None


def test_check_run_returns_the_deferral_before_emitting(monkeypatch):
    calls = []
    monkeypatch.setattr(notify, "notify_t20_retry_exhaustion", lambda api, run: "T20_NOT_RETRY_EXHAUSTION")
    monkeypatch.setattr(notify, "emit", lambda *a: calls.append("emit") or "RUTA_NOTIFIED")

    class Full(Api):
        def api(self, method, path, body=None):
            if path.endswith("/jobs?per_page=100"):
                return {"jobs": CHECKOUT}
            return super().api(method, path, body)
    source = dict(run(), updated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert notify.check_run(Full([run()]), source) == notify.INFRA_PENDING and calls == []
    assert notify.check_run(Full([RETRY]), run()) == notify.INFRA_RELAUNCHED and calls == []
    # A failure after the admission goes to emit exactly as before.
    class After(Full):
        def api(self, method, path, body=None):
            if path.endswith("/jobs?per_page=100"):
                return {"jobs": [job_failing("Execute original run_verified_worker using native proposal (single attempt)")]}
            return super().api(method, path, body)
    assert notify.check_run(After(), run()) == "RUTA_NOTIFIED" and calls == ["emit"]


def test_inventory_lists_every_route_area_and_the_pending_items():
    text = (HERE / "orchestrator/REINTENTO_INFRA.md").read_text()
    for name in ("worker-native.yml", "chain-lots.yml", "ci.yml", "exam-rehearsal.yml", "sandbox-train.yml",
                 "train-handoff.yml", "t7-request.yml", "request-intake.yml", "worker-native-precheck",
                 "Rutina UX", "bot_ci_retry", "T27", "T27.1", "exam_t40_failure"):
        assert name in text, name
    for item in range(1, 13):
        assert f"**P{item}," in text, item
