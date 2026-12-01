"""M3 (CHG-0724): resilient GitHub reader for D22, typed cause, rate-limit
diagnostics. Synthetic only: no network, injected process/sleep/clock/jitter."""
import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

from pilot.orchestrator import request_lifecycle as rl  # noqa: E402

TOKEN = "ghs_SYNTHETIC_TOKEN_DO_NOT_LOG_123"
SECRET_BODY = "issue title with private-ish text"


def resp(status=200, body=None, headers=None, rc=None, stderr=""):
    body = json.dumps({"number": 1}) if body is None else body
    lines = [f"HTTP/1.1 {status} X"] + [f"{k}: {v}" for k, v in (headers or {}).items()]
    out = "\r\n".join(lines) + "\r\n\r\n" + body
    return SimpleNamespace(stdout=out, stderr=stderr,
                           returncode=(0 if 200 <= status < 300 else 1) if rc is None else rc)


class Fake:
    """Scripted gh process plus a fake clock; sleep only advances the clock."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.sleeps = []
        self.now = 1_000_000.0

    def run(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            self.now += kwargs.get("timeout", 0)
            raise item
        return item

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def clock(self):
        return self.now


@pytest.fixture
def fake(monkeypatch):
    """Point 11: time is injected; a real sleep would fail the test."""
    import time
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("real sleep")))
    monkeypatch.setattr(rl._GitHubIO, "budget_used", 0.0)
    monkeypatch.setattr(rl._GitHubIO, "ratelimit_remaining", None)

    def install(*script):
        f = Fake(script)
        monkeypatch.setattr(rl._GitHubIO, "run", f.run)
        monkeypatch.setattr(rl._GitHubIO, "sleep", f.sleep)
        monkeypatch.setattr(rl._GitHubIO, "clock", f.clock)
        monkeypatch.setattr(rl._GitHubIO, "random", lambda: 0.5)
        return f
    return install


def _fail(path="issues/1"):
    with pytest.raises(rl.RequestStateError) as info:
        rl.github_issue_api(path)
    assert str(info.value) == rl.CODE  # public code unchanged for Python consumers
    return info.value


# 1 ------------------------------------------------------------------------------------
def test_502_then_200_returns_after_one_retry(fake):
    f = fake(resp(502, "<html>bad gateway</html>"), resp(200, json.dumps({"number": 1})))
    assert rl.github_issue_api("issues/1") == {"number": 1}
    assert len(f.calls) == 2 and len(f.sleeps) == 1
    assert f.sleeps[0] == pytest.approx(2.25)  # 2 s base + 2*0.25*0.5 jitter at rand=0.5


def test_reads_are_get_only_with_include_and_bounded_timeout(fake):
    f = fake(resp(200))
    rl.github_issue_api("issues/1")
    argv, kwargs = f.calls[0]
    assert argv == ["gh", "api", "--include", "repos/owner/repo/issues/1"]
    assert not {"-X", "--method", "-f", "-F", "--input"} & set(argv)
    assert kwargs["timeout"] == rl.GITHUB_READ_TIMEOUT_SECONDS and kwargs["check"] is False


# 2 ------------------------------------------------------------------------------------
def test_primary_rate_limit_waits_until_near_reset_then_200(fake):
    f = fake(None)
    reset = int(f.now) + 5
    f.script = [resp(403, json.dumps({"message": "API rate limit exceeded"}),
                     {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)}),
                resp(200, json.dumps([1, 2]), {"X-RateLimit-Remaining": "4999"})]
    assert rl.github_issue_api("issues/1/events") == [1, 2]
    assert f.sleeps == [pytest.approx(6.0)]  # reset - now + 1
    assert rl.ratelimit_remaining() == 4999


def test_primary_rate_limit_with_distant_reset_fails_closed_without_waiting(fake):
    f = fake(None)
    f.script = [resp(403, json.dumps({"message": "API rate limit exceeded"}),
                     {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(f.now) + 3600)})]
    error = _fail()
    assert error.cause == rl.GITHUB_RATE_LIMIT and f.sleeps == []
    assert rl.describe(error) == "REQUEST_STATE_UNRESOLVED:GITHUB_RATE_LIMIT"


# 3 ------------------------------------------------------------------------------------
def test_secondary_limit_respects_retry_after(fake):
    f = fake(resp(403, json.dumps({"message": "You have exceeded a secondary rate limit"}),
                  {"Retry-After": "7", "X-RateLimit-Remaining": "4000"}),
             resp(200))
    assert rl.github_issue_api("issues/1") == {"number": 1}
    assert f.sleeps == [7.0]


def test_429_without_headers_is_secondary_with_backoff(fake):
    f = fake(resp(429, "{}"), resp(429, "{}"), resp(200))
    rl.github_issue_api("issues/1")
    assert f.sleeps == [pytest.approx(2.25), pytest.approx(4.5)]


# 4 ------------------------------------------------------------------------------------
def test_timeout_twice_then_200(fake):
    timeout = subprocess.TimeoutExpired(cmd="gh", timeout=30)
    f = fake(timeout, timeout, resp(200))
    assert rl.github_issue_api("issues/1") == {"number": 1}
    assert len(f.calls) == 3 and len(f.sleeps) == 2


def test_gh_network_error_without_response_is_retried(fake):
    f = fake(SimpleNamespace(stdout="", stderr="error connecting to api.github.com: dial tcp: i/o timeout",
                             returncode=1), resp(200))
    rl.github_issue_api("issues/1")
    assert len(f.sleeps) == 1


# 5 ------------------------------------------------------------------------------------
def test_persistent_5xx_exhausts_bound_fail_closed(fake):
    f = fake(resp(503, "unavailable"))
    error = _fail()
    assert error.cause == rl.GITHUB_5XX
    assert rl.describe(error) == "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"
    assert len(f.calls) <= rl.GITHUB_READ_MAX_RETRIES + 1
    assert sum(f.sleeps) <= rl.GITHUB_READ_CALL_WAIT_SECONDS


def test_process_budget_caps_total_retry_time_across_reads(fake, monkeypatch):
    f = fake(resp(503, "unavailable"))
    for _ in range(5):
        _fail()
    assert sum(f.sleeps) <= rl.GITHUB_READ_CHECK_BUDGET_SECONDS
    assert rl._GitHubIO.budget_used <= rl.GITHUB_READ_CHECK_BUDGET_SECONDS + 1e-9
    before = len(f.sleeps)
    _fail()
    assert len(f.sleeps) == before  # budget spent: no further waiting


def test_worst_case_check_fits_shortest_job():
    # worker-native-trigger runs the D22 gate in a 5-minute job.
    worst = (rl.GITHUB_READ_CHECK_BUDGET_SECONDS
             + (rl.GITHUB_READ_MAX_RETRIES + 1) * rl.GITHUB_READ_TIMEOUT_SECONDS)
    assert worst <= 240
    text = (ROOT / ".github/workflows/worker-native-trigger.yml").read_text("utf-8")
    assert "timeout-minutes: 5" in text


# 6 ------------------------------------------------------------------------------------
@pytest.mark.parametrize("status,body,cause", [
    (404, '{"message":"Not Found"}', rl.GITHUB_NOT_FOUND),
    (403, '{"message":"Resource not accessible by integration"}', rl.GITHUB_AUTH),
    (401, '{"message":"Bad credentials"}', rl.GITHUB_AUTH),
])
def test_not_found_and_permission_errors_are_not_retried(fake, status, body, cause):
    f = fake(resp(status, body, {"X-RateLimit-Remaining": "4000"}))
    error = _fail()
    assert error.cause == cause and len(f.calls) == 1 and f.sleeps == []


def test_missing_token_is_auth_without_any_call(fake, monkeypatch):
    f = fake(resp(200))
    monkeypatch.delenv("GH_TOKEN")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert _fail().cause == rl.GITHUB_AUTH and f.calls == []


# 7 ------------------------------------------------------------------------------------
@pytest.mark.parametrize("body", ["not json", "42", '"text"'])
def test_invalid_json_is_not_retried(fake, body):
    f = fake(resp(200, body))
    error = _fail()
    assert error.cause == rl.INVALID_RESPONSE and len(f.calls) == 1 and f.sleeps == []


# 8 ------------------------------------------------------------------------------------
def test_state_change_between_reads_is_state_changed_without_retrying_decision(fake, monkeypatch):
    fake(resp(200))
    revisions = iter(["a" * 40, "b" * 40, "b" * 40])
    views = []

    def view(api, root):
        views.append(1)
        return SimpleNamespace(revision=next(revisions))
    monkeypatch.setattr(rl, "current_view", view)
    monkeypatch.setattr(rl, "_issue", lambda request, api: {"number": 973, "state": "open"})
    monkeypatch.setattr(rl, "control_state", lambda request, api: rl.OPEN)
    monkeypatch.setattr(rl, "_terminal_classification", lambda *a, **k: rl.OPEN)
    with pytest.raises(rl.RequestStateError) as info:
        rl.request_state("req-973", rl.github_issue_api)
    assert str(info.value) == rl.CODE and info.value.cause == rl.STATE_CHANGED
    assert rl.describe(info.value) == "REQUEST_STATE_UNRESOLVED:STATE_CHANGED"
    assert len(views) == 2  # one decision, one revalidation read; no full re-run


def test_typed_cause_survives_fail_closed_rewraps(fake, monkeypatch):
    fake(resp(502, "bad"))
    monkeypatch.setattr(rl, "current_view", lambda api, root: SimpleNamespace(revision="a" * 40))
    with pytest.raises(rl.RequestStateError) as info:
        rl.request_state("req-973", rl.github_issue_api)  # _issue -> reader -> 5xx
    assert str(info.value) == rl.CODE and info.value.cause == rl.GITHUB_5XX


def test_untyped_failure_is_other():
    try:
        try:
            raise KeyError("x")
        except KeyError as exc:
            raise rl.RequestStateError(rl.CODE) from exc
    except rl.RequestStateError as error:
        assert error.cause == rl.OTHER
    assert rl.RequestStateError(rl.CODE, cause="NOT_A_CAUSE").cause == rl.OTHER


# 9 ------------------------------------------------------------------------------------
def _typed():
    try:
        try:
            rl.unresolved(rl.GITHUB_5XX)
        except rl.RequestStateError as inner:
            raise rl.RequestStateError(rl.CODE) from inner
    except rl.RequestStateError as error:
        return error


def test_consumer_gate_prints_suffixed_code(monkeypatch, capsys):
    import request_lifecycle_gate as gate

    def checker(task, root):
        raise _typed()
    monkeypatch.setattr(gate, "require_task_open", checker)
    monkeypatch.setattr(sys, "argv", ["gate", "--control", ".", "--task", "req973backend1"])
    assert gate.main() == 1
    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"
    assert lines[0].split(":", 1)[0] == "REQUEST_STATE_UNRESOLVED"
    assert re.fullmatch(r"GITHUB_RATELIMIT_REMAINING=(?:[0-9]+|UNKNOWN)", lines[1])


@pytest.mark.parametrize("code", ["REQUEST_CLOSED", "REQUEST_SUSPENDED"])
def test_consumer_gate_keeps_inactive_codes_unchanged(monkeypatch, capsys, code):
    import request_lifecycle_gate as gate

    def checker(task, root):
        raise rl.RequestStateError(code)
    monkeypatch.setattr(gate, "require_task_open", checker)
    monkeypatch.setattr(sys, "argv", ["gate", "--control", ".", "--task", "req973backend1"])
    assert gate.main() == 1
    assert capsys.readouterr().err.splitlines()[0] == code


def test_consumer_gate_success_logs_ratelimit_only(monkeypatch, capsys):
    import request_lifecycle_gate as gate
    monkeypatch.setattr(gate, "require_task_open", lambda task, root: "req-973")
    monkeypatch.setattr(rl._GitHubIO, "ratelimit_remaining", 4321)
    monkeypatch.setattr(sys, "argv", ["gate", "--control", ".", "--task", "req973backend1"])
    assert gate.main() == 0
    out = capsys.readouterr()
    assert out.out.strip() == "REQUEST_OPEN_VERIFIED"
    assert out.err.strip() == "GITHUB_RATELIMIT_REMAINING=4321"


def test_consumer_cli_prints_suffixed_code(monkeypatch, capsys):
    def deny(request, api):
        raise _typed()
    monkeypatch.setattr(rl, "require_open", deny)
    monkeypatch.setattr(sys, "argv", ["rl", "--request", "req-973"])
    with pytest.raises(SystemExit) as exit_info:
        rl.main()
    assert exit_info.value.code == 1
    out = capsys.readouterr()
    assert out.out.strip() == "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"
    assert out.err.startswith("GITHUB_RATELIMIT_REMAINING=")


def test_consumer_t22_feedback_blocked_is_suffixed(fake, monkeypatch, tmp_path):
    import native_feedback_delivery as nfd
    fake(resp(503, "unavailable"))
    monkeypatch.setattr(nfd, "parse_feedback", lambda payload, attempt: {})
    monkeypatch.setattr(nfd, "issue_for_task", lambda root, task: 973)
    with pytest.raises(nfd.FeedbackBlocked) as info:
        nfd.publish(lambda *a: "", nfd._lifecycle_api, "owner/repo", tmp_path, "req973backend1",
                    "a" * 40, 2, {}, "FAIL")
    assert str(info.value) == "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"


def test_unchanged_python_consumers_still_see_the_bare_code():
    error = _typed()
    assert str(error) == "REQUEST_STATE_UNRESOLVED"
    import chain_lots
    assert chain_lots.safe_failure_code(error) == "REQUEST_STATE_UNRESOLVED"
    assert chain_lots.per_request_block("req-973", "x", error)["code"] == "REQUEST_STATE_UNRESOLVED"
    # native_pending_recovery: same pattern on str(exc)
    assert re.fullmatch(r"(?:R1_[A-Z0-9_]+|REQUEST_STATE_UNRESOLVED)", str(error))
    from pilot import request_failure_notify as notify
    api = SimpleNamespace(api=lambda method, path: (_ for _ in ()).throw(error))
    assert notify.notification_lifecycle(api, 973) == "REQUEST_STATE_UNRESOLVED"


def test_examiner_procedure_accepts_suffix():
    text = (ROOT / "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md").read_text("utf-8")
    assert "con o sin sufijo `:<CAUSA>`" in text


# 10 -----------------------------------------------------------------------------------
def test_logs_never_contain_token_or_response_body(fake, monkeypatch, capsys):
    import request_lifecycle_gate as gate
    fake(resp(403, json.dumps({"message": SECRET_BODY}), {"X-RateLimit-Remaining": "17"}))

    def checker(task, root):
        rl.github_issue_api("issues/973")
    monkeypatch.setattr(gate, "require_task_open", checker)
    monkeypatch.setattr(sys, "argv", ["gate", "--control", ".", "--task", "req973backend1"])
    assert gate.main() == 1
    out = capsys.readouterr()
    text = out.out + out.err
    assert TOKEN not in text and SECRET_BODY not in text and "owner/repo" not in text
    assert text.splitlines() == ["REQUEST_STATE_UNRESOLVED:GITHUB_AUTH",
                                 "GITHUB_RATELIMIT_REMAINING=17"]


def test_error_objects_carry_no_body_or_token(fake):
    fake(resp(500, SECRET_BODY))
    error = _fail()
    assert SECRET_BODY not in repr(error.args) and TOKEN not in repr(error.args)


# M3.3 ---------------------------------------------------------------------------------
def test_ratelimit_diagnostic_uses_last_seen_header_without_extra_calls(fake):
    f = fake(resp(200, headers={"X-RateLimit-Remaining": "88"}),
             resp(200, headers={"X-RateLimit-Remaining": "87"}))
    rl.github_issue_api("issues/1")
    rl.github_issue_api("issues/1")
    assert rl.ratelimit_line() == "GITHUB_RATELIMIT_REMAINING=87"
    assert all("rate_limit" not in " ".join(argv) for argv, _ in f.calls)


def test_entry_points_log_ratelimit_after_check():
    gate = (ROOT / "pilot/worker_v08/request_lifecycle_gate.py").read_text("utf-8")
    t22 = (ROOT / "pilot/worker_v08/native_feedback_delivery.py").read_text("utf-8")
    cli = (ROOT / "pilot/orchestrator/request_lifecycle.py").read_text("utf-8")
    assert gate.count("print(ratelimit_line(), file=sys.stderr)") == 3
    assert "print(ratelimit_line(), file=__import__(\"sys\").stderr)" in t22
    assert cli.count("print(ratelimit_line(), file=_project_sys.stderr)") == 2


# CP3.5 (owner extension): D22 read through the same resilient reader --------------------
def _cp35():
    import native_verified_integration as cp35
    return cp35


def test_cp35_reads_d22_with_resilient_reader_and_typed_cause(fake, monkeypatch, capsys):
    cp35 = _cp35()
    monkeypatch.setenv("GITHUB_REPOSITORY", cp35.REPOSITORY)
    f = fake(resp(503, SECRET_BODY, {"X-RateLimit-Remaining": "321"}))
    seen = []

    def checker(task, root, api):
        seen.append(api)
        api("issues/973")  # the very reader CP3.5 hands to require_task_open
    monkeypatch.setattr(cp35, "require_task_open", checker)
    monkeypatch.setattr(cp35, "gh_api", lambda *a: pytest.fail("legacy transport used for D22"))
    with pytest.raises(cp35.IntegrationBlocked) as info:
        cp35._require_live_task(Path("."), "req973backend1")
    assert str(info.value) == "CP35_REQUEST_STATE_UNRESOLVED:GITHUB_5XX"
    assert seen == [cp35.lifecycle_api]
    assert 1 < len(f.calls) <= rl.GITHUB_READ_MAX_RETRIES + 1  # retried, bounded
    assert sum(f.sleeps) <= rl.GITHUB_READ_CALL_WAIT_SECONDS
    assert f.calls[0][0] == ["gh", "api", "--include", f"repos/{cp35.REPOSITORY}/issues/973"]
    err = capsys.readouterr().err
    assert err.strip() == "GITHUB_RATELIMIT_REMAINING=321"
    assert SECRET_BODY not in err and TOKEN not in err


def test_cp35_retries_transient_then_passes(fake, monkeypatch):
    cp35 = _cp35()
    monkeypatch.setenv("GITHUB_REPOSITORY", cp35.REPOSITORY)
    f = fake(resp(502, "bad"), resp(200, json.dumps({"number": 973})))
    monkeypatch.setattr(cp35, "require_task_open", lambda task, root, api: api("issues/973"))
    cp35._require_live_task(Path("."), "req973backend1")  # no IntegrationBlocked
    assert len(f.calls) == 2 and len(f.sleeps) == 1


@pytest.mark.parametrize("code", ["REQUEST_CLOSED", "REQUEST_SUSPENDED"])
def test_cp35_inactive_codes_unchanged(monkeypatch, code):
    cp35 = _cp35()

    def checker(task, root, api):
        raise rl.RequestStateError(code)
    monkeypatch.setattr(cp35, "require_task_open", checker)
    with pytest.raises(cp35.IntegrationBlocked) as info:
        cp35._require_live_task(Path("."), "req973backend1")
    assert str(info.value) == "CP35_" + code


def test_cp35_reader_is_bound_to_fixed_repository(fake, monkeypatch):
    cp35 = _cp35()
    f = fake(resp(200))
    monkeypatch.setenv("GITHUB_REPOSITORY", "someone/else")
    with pytest.raises(rl.RequestStateError) as info:
        cp35.lifecycle_api("issues/973")
    assert info.value.cause == rl.GITHUB_AUTH and f.calls == []


def test_cp35_typed_code_survives_cp36_extraction():
    """chain_lots keeps CP35 codes with ':' from prepare_native_lot's stderr line."""
    import chain_lots
    pattern = r"(CP35_BLOCKED|TEMPLATE_WORKER_SCHEMA_INVALID):([A-Z0-9_:-]{1,120})"
    assert pattern in (ROOT / "pilot/orchestrator/chain_lots.py").read_text("utf-8")
    line = "CP35_BLOCKED:CP35_REQUEST_STATE_UNRESOLVED:GITHUB_5XX:INSPECT_BRANCH_BEFORE_RETRY"
    match = re.search(pattern, line)
    detail = match.group(1) + ":" + match.group(2).rstrip(":")
    code = "CP36_COMMAND_FAILED:prepare_native_lot.py:" + detail
    assert chain_lots.safe_failure_code(ValueError(code)) == code
