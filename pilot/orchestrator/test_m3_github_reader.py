"""M3 (CHG-0724): resilient GitHub reader for D22, typed cause, rate-limit
diagnostics. Synthetic only: injected process/sleep/clocks/jitter, and a fake
`gh` first on PATH that fails the test if anything shells out to it, even
with a token present."""
import json
import os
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

from pilot import pinned_repo  # noqa: E402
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
    """Scripted gh process plus fake wall/monotonic clocks; sleep only advances
    the clocks. A script item may be ("slow", seconds, response): the call
    lasts that long, bounded by the timeout it was given."""

    def __init__(self, script, *, router=None):
        self.script = list(script)
        self.router = router
        self.calls = []
        self.sleeps = []
        self.now = 1_000_000.0

    def run(self, argv, **kwargs):
        self.calls.append((argv, kwargs, self.now))
        if self.router is not None:
            return self.router(argv[-1].split("/", 3)[3])
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, tuple) and item and item[0] == "slow":
            _, seconds, response = item
            if seconds > kwargs["timeout"]:
                self.now += kwargs["timeout"]
                raise subprocess.TimeoutExpired(cmd="gh", timeout=kwargs["timeout"])
            self.now += seconds
            return response
        if isinstance(item, BaseException):
            self.now += kwargs.get("timeout", 0)
            raise item
        return item

    def sleep(self, seconds):
        assert seconds >= 0
        self.sleeps.append(seconds)
        self.now += seconds

    def clock(self):
        return self.now


@pytest.fixture(autouse=True)
def no_real_gh(tmp_path, monkeypatch):
    """Network isolation: a fake `gh` first on PATH records and fails any real
    invocation, with a (dummy) token present; reader process state is reset."""
    bin_dir = tmp_path / "fake-gh-bin"
    bin_dir.mkdir()
    marker = tmp_path / "gh-invoked"
    gh = bin_dir / "gh"
    gh.write_text(f"#!/bin/sh\necho invoked >> '{marker}'\nexit 97\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    for name, value in (("run", None), ("sleep", None), ("clock", None), ("monotonic", None),
                        ("random", None), ("budget_used", 0.0), ("ratelimit_remaining", None),
                        ("blocked_until", None), ("blocked_cause", None), ("deadline", None)):
        monkeypatch.setattr(rl._GitHubIO, name, value)
    yield
    assert not marker.exists(), "a test shelled out to gh"


@pytest.fixture
def fake(monkeypatch):
    """Point 11: time is injected; a real sleep would fail the test.
    P2 (CHG-0737): except the stdlib's own Popen.wait(timeout) poll of a local
    subprocess (git in MainView): it is not the reader's backoff, is bounded
    by that subprocess timeout and, under load, may sleep a few milliseconds."""
    import time
    real_sleep = time.sleep

    def guarded_sleep(seconds):
        if sys._getframe(1).f_globals.get("__name__") == "subprocess":
            return real_sleep(seconds)
        raise AssertionError("real sleep")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(time, "sleep", guarded_sleep)

    def install(*script, router=None):
        f = Fake(script, router=router)
        monkeypatch.setattr(rl._GitHubIO, "run", f.run)
        monkeypatch.setattr(rl._GitHubIO, "sleep", f.sleep)
        monkeypatch.setattr(rl._GitHubIO, "clock", f.clock)
        monkeypatch.setattr(rl._GitHubIO, "monotonic", f.clock)
        monkeypatch.setattr(rl._GitHubIO, "random", lambda: 0.5)
        return f
    return install


def _fail(path="issues/1"):
    with pytest.raises(rl.RequestStateError) as info:
        rl.github_issue_api(path)
    assert str(info.value) == rl.CODE  # public code unchanged for Python consumers
    return info.value


def test_isolation_fixture_catches_real_gh_calls(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    error = _fail()  # real subprocess path -> fake gh on PATH -> exit 97, no network
    assert error.cause == rl.OTHER
    marker = Path(os.environ["PATH"].split(os.pathsep)[0]).parent / "gh-invoked"
    assert marker.exists()
    marker.unlink()  # expected here only; any other test leaving it fails


# 1 ------------------------------------------------------------------------------------
def test_502_then_200_returns_after_one_retry(fake):
    f = fake(resp(502, "<html>bad gateway</html>"), resp(200, json.dumps({"number": 1})))
    assert rl.github_issue_api("issues/1") == {"number": 1}
    assert len(f.calls) == 2 and len(f.sleeps) == 1
    assert f.sleeps[0] == pytest.approx(2.25)  # 2 s base + 2*0.25*0.5 jitter


def test_reads_are_get_only_with_include_and_bounded_timeout(fake):
    f = fake(resp(200))
    rl.github_issue_api("issues/1")
    argv, kwargs, _ = f.calls[0]
    assert argv == ["gh", "api", "--include", "repos/owner/repo/issues/1"]
    assert not {"-X", "--method", "-f", "-F", "--input"} & set(argv)
    assert kwargs["timeout"] == rl.GITHUB_READ_TIMEOUT_SECONDS and kwargs["check"] is False


# 2 ------------------------------------------------------------------------------------
def test_primary_rate_limit_waits_until_near_reset_then_200(fake):
    f = fake(None)
    f.script = [resp(403, json.dumps({"message": "API rate limit exceeded"}),
                     {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(f.now) + 5)}),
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


def test_retry_after_and_primary_reset_wait_for_the_larger(fake, monkeypatch):
    """M1: both headers present -> the larger mandatory wait."""
    f = fake(None)
    f.script = [resp(403, json.dumps({"message": "API rate limit exceeded"}),
                     {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(f.now) + 10),
                      "Retry-After": "30"}),
                resp(200)]
    rl.github_issue_api("issues/1")
    assert f.sleeps == [30.0]
    monkeypatch.setattr(rl._GitHubIO, "budget_used", 0.0)
    f2 = fake(None)
    f2.script = [resp(403, json.dumps({"message": "API rate limit exceeded"}),
                      {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(f2.now) + 40),
                       "Retry-After": "5"}),
                 resp(200)]
    rl.github_issue_api("issues/1")
    assert f2.sleeps == [pytest.approx(41.0)]


# 3 ------------------------------------------------------------------------------------
def test_secondary_limit_respects_retry_after(fake):
    f = fake(resp(403, json.dumps({"message": "You have exceeded a secondary rate limit"}),
                  {"Retry-After": "7", "X-RateLimit-Remaining": "4000"}),
             resp(200))
    assert rl.github_issue_api("issues/1") == {"number": 1}
    assert f.sleeps == [7.0]


def test_secondary_without_headers_waits_at_least_60s_then_exponential(fake, monkeypatch):
    f = fake(resp(429, "{}"), resp(200))
    rl.github_issue_api("issues/1")
    assert f.sleeps == [60.0]
    # A second wait would be 120 s (> 75 s per read): fail closed, never truncated.
    monkeypatch.setattr(rl._GitHubIO, "budget_used", 0.0)
    g = fake(resp(429, "{}"))
    error = _fail()
    assert error.cause == rl.GITHUB_SECONDARY_LIMIT and g.sleeps == [60.0]
    assert rl._required_wait(rl.GITHUB_SECONDARY_LIMIT, {}, 1, 0.0, lambda: 0.5) == (120.0, True)


def test_mandatory_wait_longer_than_bound_is_not_truncated(fake):
    f = fake(resp(403, json.dumps({"message": "secondary rate limit"}), {"Retry-After": "100"}))
    error = _fail()
    assert error.cause == rl.GITHUB_SECONDARY_LIMIT and f.sleeps == [] and len(f.calls) == 1


# B1.1 (R2): a valid Retry-After is mandatory on any retryable response ----------------
def _http_date(seconds_from_now, now):
    from email.utils import formatdate
    return formatdate(now + seconds_from_now, usegmt=True)


def test_503_without_retry_after_uses_ordinary_backoff(fake):
    f = fake(resp(503, "unavailable"), resp(200))
    rl.github_issue_api("issues/1")
    assert f.sleeps == [pytest.approx(2.25)] and rl._GitHubIO.blocked_until is None


def test_503_retry_after_is_mandatory(fake):
    f = fake(resp(503, "unavailable", {"Retry-After": "60"}), resp(200))
    assert rl.github_issue_api("issues/1") == {"number": 1}
    assert f.sleeps == [60.0] and f.calls[1][2] - f.calls[0][2] >= 60.0


def test_503_retry_after_that_does_not_fit_fails_closed_without_sleep(fake):
    f = fake(resp(503, "unavailable", {"Retry-After": "120"}))
    error = _fail()
    assert error.cause == rl.GITHUB_5XX and f.sleeps == [] and len(f.calls) == 1


def test_503_retry_after_http_date(fake):
    f = fake(None)
    f.script = [resp(503, "unavailable", {"Retry-After": _http_date(60, f.now)}), resp(200)]
    rl.github_issue_api("issues/1")
    assert f.sleeps == [pytest.approx(60.0, abs=1.0)]
    assert rl._retry_after({"retry-after": _http_date(-30, f.now)}, f.now) == 0.0


@pytest.mark.parametrize("value", ["soon", "-5", "1.5", "Mon, 99 Foo 2026 10:00:00 GMT", ""])
def test_invalid_retry_after_is_ignored(fake, value):
    f = fake(resp(503, "unavailable", {"Retry-After": value}), resp(200))
    rl.github_issue_api("issues/1")
    assert f.sleeps == [pytest.approx(2.25)]
    assert rl._retry_after({"retry-after": value}, f.now) is None


def test_503_mandatory_wait_blocks_other_checks(fake):
    f = fake(resp(503, "unavailable", {"Retry-After": "120"}), resp(200))
    assert _fail().cause == rl.GITHUB_5XX
    calls = len(f.calls)

    @rl.bounded_check
    def another_check():
        return rl.github_issue_api("issues/2")
    with pytest.raises(rl.RequestStateError) as info:
        another_check()                          # 120 s pending does not fit: no request
    assert info.value.cause == rl.GITHUB_5XX and len(f.calls) == calls and f.sleeps == []
    blocked = rl._GitHubIO.blocked_until
    f.now += 100                                 # 20 s left: waited, then the request
    assert another_check() == {"number": 1}
    assert f.sleeps == [pytest.approx(20.0)] and f.calls[-1][2] >= blocked


def test_429_without_headers_still_waits_at_least_60s(fake):
    f = fake(resp(429, "{}"), resp(200))
    rl.github_issue_api("issues/1")
    assert f.sleeps == [60.0]


# 4 ------------------------------------------------------------------------------------
def test_timeout_twice_then_200(fake):
    timeout = subprocess.TimeoutExpired(cmd="gh", timeout=30)
    f = fake(timeout, timeout, resp(200))
    assert rl.github_issue_api("issues/1") == {"number": 1}
    assert len(f.calls) == 3 and len(f.sleeps) == 2


def test_timeout_and_network_backoff_is_capped(fake):
    timeout = subprocess.TimeoutExpired(cmd="gh", timeout=30)
    f = fake(timeout, timeout, timeout, timeout, resp(200))
    rl.github_issue_api("issues/1")
    assert max(f.sleeps) <= 8.0 * 1.25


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
    assert len(f.calls) == rl.GITHUB_READ_MAX_RETRIES + 1
    assert f.sleeps == [pytest.approx(x) for x in (2.25, 4.5, 9.0, 18.0)]
    assert sum(f.sleeps) <= rl.GITHUB_READ_CALL_WAIT_SECONDS


def test_process_budget_caps_total_retry_time_across_reads(fake):
    f = fake(resp(503, "unavailable"))
    for _ in range(20):
        _fail()
    assert rl._GitHubIO.budget_used <= rl.GITHUB_READ_PROCESS_BUDGET_SECONDS + 1e-9
    before = len(f.sleeps)
    _fail()
    assert len(f.sleeps) == before  # budget spent: no further waiting


def test_check_deadline_counts_successful_slow_reads_and_never_overruns(fake):
    """B2: several slow but successful reads; the check never exceeds its deadline,
    each gh timeout is reduced to the time left, and no call starts after it."""
    f = fake(("slow", 40.0, resp(200)))
    start = f.now

    @rl.bounded_check
    def check():
        for _ in range(10):
            rl.github_issue_api("issues/1")
    with pytest.raises(rl.RequestStateError) as info:
        check()
    assert info.value.cause == rl.GITHUB_TIMEOUT
    assert f.now - start <= rl.GITHUB_READ_CHECK_DEADLINE_SECONDS + 1e-9
    for _, kwargs, at in f.calls:
        left = start + rl.GITHUB_READ_CHECK_DEADLINE_SECONDS - at
        assert left >= rl.GITHUB_READ_MIN_CALL_SECONDS   # no call starts without time left
        assert kwargs["timeout"] <= left + 1e-9          # gh timeout cut to what is left
    assert any(kwargs["timeout"] < rl.GITHUB_READ_TIMEOUT_SECONDS for _, kwargs, _ in f.calls)
    assert rl._GitHubIO.deadline is None  # released after the check


def test_check_deadline_blocks_before_another_call(fake):
    f = fake(("slow", 29.9, resp(200)))

    @rl.bounded_check
    def check():
        for _ in range(6):
            rl.github_issue_api("issues/1")
    with pytest.raises(rl.RequestStateError) as info:
        check()
    assert info.value.cause == rl.GITHUB_TIMEOUT
    assert len(f.calls) == 5  # 5 x 29.9 s = 149.5 s; < 1 s left: typed block, no 6th call


def test_decision_after_deadline_is_blocked_on_return(fake):
    """B2.1 (R2): local work after the last read (e.g. git in current_view) that
    passes the deadline cannot return OPEN."""
    f = fake(resp(200))

    @rl.bounded_check
    def late():
        rl.github_issue_api("issues/1")
        f.now += rl.GITHUB_READ_CHECK_DEADLINE_SECONDS   # local git, no HTTP
        return rl.OPEN
    with pytest.raises(rl.RequestStateError) as info:
        late()
    assert info.value.cause == rl.GITHUB_TIMEOUT
    assert rl.describe(info.value) == "REQUEST_STATE_UNRESOLVED:GITHUB_TIMEOUT"
    assert rl._GitHubIO.deadline is None

    @rl.bounded_check
    def in_time():
        rl.github_issue_api("issues/1")
        f.now += rl.GITHUB_READ_CHECK_DEADLINE_SECONDS - 1
        return rl.OPEN
    assert in_time() == rl.OPEN


def test_request_state_has_its_own_deadline(fake, monkeypatch):
    f = fake(("slow", 60.0, resp(200)))
    monkeypatch.setattr(rl, "current_view", lambda api, root: (api("git/ref/heads/main"),
                                                              SimpleNamespace(revision="a" * 40))[1])
    monkeypatch.setattr(rl, "_issue", lambda request, api: api("issues/973") and {"state": "open"})
    monkeypatch.setattr(rl, "control_state", lambda request, api: api("contents/x") and rl.OPEN)
    monkeypatch.setattr(rl, "_terminal_classification", lambda *a, **k: rl.OPEN)
    with pytest.raises(rl.RequestStateError):
        rl.request_state("req-973", rl.github_issue_api)
    assert f.now - f.calls[0][2] <= rl.GITHUB_READ_CHECK_DEADLINE_SECONDS + 1e-9


def test_worst_case_check_fits_shortest_job():
    # worker-native-trigger runs the D22 gate in a 5-minute job.
    assert rl.GITHUB_READ_CHECK_DEADLINE_SECONDS <= 150
    assert rl.GITHUB_READ_TIMEOUT_SECONDS == 30 and rl.GITHUB_READ_MAX_RETRIES == 4
    assert rl.GITHUB_READ_CALL_WAIT_SECONDS == 75
    text = (ROOT / ".github/workflows/worker-native-trigger.yml").read_text("utf-8")
    assert "timeout-minutes: 5" in text


def test_active_limit_blocks_other_checks_until_reset(fake):
    """B2: a known active limit stops later reads in the same process from
    sending requests before it lifts."""
    f = fake(resp(403, json.dumps({"message": "secondary rate limit"}), {"Retry-After": "200"}))
    assert _fail().cause == rl.GITHUB_SECONDARY_LIMIT
    calls = len(f.calls)

    @rl.bounded_check
    def another_check():
        rl.github_issue_api("issues/2")
    with pytest.raises(rl.RequestStateError) as info:
        another_check()
    assert info.value.cause == rl.GITHUB_SECONDARY_LIMIT
    assert len(f.calls) == calls and f.sleeps == []  # no request, no truncated wait


def test_short_active_limit_is_waited_before_next_request(fake, monkeypatch):
    f = fake(resp(200))
    blocked = f.now + 20
    monkeypatch.setattr(rl._GitHubIO, "blocked_until", blocked)
    monkeypatch.setattr(rl._GitHubIO, "blocked_cause", rl.GITHUB_SECONDARY_LIMIT)
    rl.github_issue_api("issues/1")
    assert f.sleeps == [20.0] and f.calls[0][2] >= blocked
    assert rl._GitHubIO.blocked_until is None


def test_http_failures_keep_previous_exception_shape_for_absence_checks(fake):
    """A 404 still reads as 'file absent' for request_finalize._missing, as with the
    previous reader (CalledProcessError with HTTP 404); other statuses do not."""
    from pilot.orchestrator.request_finalize import _missing
    fake(resp(404, '{"message":"Not Found"}'))
    error = _fail("contents/x?ref=main")
    assert error.cause == rl.GITHUB_NOT_FOUND and _missing(error)
    assert "Not Found" not in str(error.__cause__.stderr)  # status only, no body
    fake(resp(503, "unavailable"))
    assert not _missing(_fail("contents/x?ref=main"))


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


# M3: cause resolution rules --------------------------------------------------------------
def _raise_from(inner, *, suppress=False):
    try:
        raise inner
    except Exception as exc:
        try:
            if suppress:
                raise rl.RequestStateError(rl.CODE) from None
            raise rl.RequestStateError(rl.CODE) from exc
        except rl.RequestStateError as outer:
            return outer


def test_explicit_cause_chain_wins_over_context():
    try:
        try:
            raise rl.RequestStateError(rl.CODE, cause=rl.GITHUB_5XX)   # being handled
        except rl.RequestStateError:
            explicit = rl.RequestStateError(rl.CODE, cause=rl.GITHUB_TIMEOUT)
            raise rl.RequestStateError(rl.CODE) from explicit
    except rl.RequestStateError as error:
        assert error.cause == rl.GITHUB_TIMEOUT


def test_deep_explicit_chain_is_followed():
    level1 = _raise_from(rl.RequestStateError(rl.CODE, cause=rl.GITHUB_AUTH))
    level2 = _raise_from(level1)
    assert level2.cause == rl.GITHUB_AUTH


def test_suppressed_context_is_not_inherited():
    error = _raise_from(rl.RequestStateError(rl.CODE, cause=rl.GITHUB_5XX), suppress=True)
    assert error.__suppress_context__ and error.cause == rl.OTHER


def test_untyped_explicit_link_is_other():
    assert _raise_from(KeyError("x")).cause == rl.OTHER
    assert rl.RequestStateError(rl.CODE, cause="NOT_A_CAUSE").cause == rl.OTHER


def test_implicit_context_only_the_handled_typed_error_one_level():
    try:
        try:
            raise rl.RequestStateError(rl.CODE, cause=rl.GITHUB_RATE_LIMIT)
        except rl.RequestStateError:
            rl.unresolved()            # raised while handling it: related
    except rl.RequestStateError as error:
        assert error.cause == rl.GITHUB_RATE_LIMIT


def test_unrelated_deeper_context_is_not_inherited():
    try:
        try:
            try:
                raise rl.RequestStateError(rl.CODE, cause=rl.GITHUB_5XX)
            except rl.RequestStateError:
                raise KeyError("unrelated handling")   # context: typed 5xx
        except KeyError:
            rl.unresolved()            # context is the KeyError, not the 5xx
    except rl.RequestStateError as error:
        assert error.cause == rl.OTHER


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
    assert re.fullmatch(r"(?:R1_[A-Z0-9_]+|REQUEST_STATE_UNRESOLVED)", str(error))
    from pilot import request_failure_notify as notify
    api = SimpleNamespace(api=lambda method, path: (_ for _ in ()).throw(error))
    assert notify.notification_lifecycle(api, 973) == "REQUEST_STATE_UNRESOLVED"


def test_examiner_procedure_accepts_suffix():
    text = (ROOT / "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md").read_text("utf-8")
    assert "con o sin sufijo `:<CAUSA>`" in text


# T22 (B3, M2): lists accepted, positive end-to-end publication ---------------------------
TASK22, SHA22 = "synthetic1", "a" * 40


def _t22_root(tmp_path):
    record = tmp_path / "pilot/worker_v08/native_tasks" / (TASK22 + ".json")
    record.parent.mkdir(parents=True)
    record.write_text("{}")
    requests = tmp_path / "pilot/runs/req-901"
    (requests / "proposal_requests").mkdir(parents=True)
    (requests / "request_meta.json").write_text('{"issue":901,"author":"test"}')
    (requests / "proposal_requests" / (TASK22 + ".proposal-request.json")).write_text(
        json.dumps({"branch": "lf/native-proposal/" + TASK22}))
    # CHG-0972: req-619's state as on main at 7e5c611 (LOTS_PLANNED), not the live one.
    (requests / "state.json").write_text(
        pinned_repo.show("pilot/runs/req-619/state.json", pinned_repo.MAIN_7E5C611)
        .decode("utf-8").replace("req-619", "req-901"))
    return tmp_path


def _t22_github(root, *, broken=None, seen=None):
    """Offline GitHub for D22 with paginated issue events (100 + 3 rows)."""
    from pilot.orchestrator.lifecycle_test_support import fake_api
    base = fake_api({}, root=root)

    def route(path):
        if seen is not None:
            seen.append(path)
        if broken and broken in path:
            return resp(502, "bad")
        if path.startswith("issues/901/events?per_page=100&page="):
            page = int(path.rsplit("=", 1)[1])
            rows = ([{"id": i, "event": "labeled", "label": {"name": "lf-request"}}
                     for i in range(1, 101)] if page == 1
                    else [{"id": 1000 + i, "event": "commented"} for i in range(3)] if page == 2
                    else [])
            return resp(200, json.dumps(rows), {"X-RateLimit-Remaining": "900"})
        try:
            value = base(path)
        except Exception:
            return resp(404, '{"message":"Not Found"}')
        if path == "issues/901":
            value = {"number": 901, "state": "open", "labels": [{"name": "lf-request"}]}
        return resp(200, json.dumps(value), {"X-RateLimit-Remaining": "900"})
    return route


def test_t22_lifecycle_api_returns_lists(fake):
    fake(resp(200, json.dumps([{"id": 1}])))
    import native_feedback_delivery as nfd
    assert nfd._lifecycle_api("issues/901/events?per_page=100&page=1") == [{"id": 1}]


def test_t22_positive_end_to_end_publishes_exactly_once(fake, tmp_path, monkeypatch):
    _t22_publish_twice(fake, tmp_path, monkeypatch)


def _git_reaped_after_its_pipes_close(monkeypatch):
    """P2 (CHG-0737): under load a local `git` (MainView, timeout=15) closes
    its pipes before it can be reaped, so the stdlib's Popen.wait(timeout)
    polls with time.sleep. Force that path once per process."""
    import weakref
    original, missed, polled = subprocess.Popen._try_wait, weakref.WeakSet(), []

    def try_wait(self, flags):
        if flags == os.WNOHANG and self not in missed:
            missed.add(self)
            polled.append(list(self.args))
            return (0, 0)
        return original(self, flags)
    monkeypatch.setattr(subprocess.Popen, "_try_wait", try_wait)
    return polled


def test_p2_t22_stdlib_wait_poll_of_local_git_is_not_a_reader_sleep(fake, tmp_path, monkeypatch):
    polled = _git_reaped_after_its_pipes_close(monkeypatch)
    _t22_publish_twice(fake, tmp_path, monkeypatch)
    assert polled and all(argv[0] == "git" for argv in polled)


def test_p2_fixture_still_rejects_a_real_sleep_of_the_reader(fake):
    f = fake(resp(502, "<html>bad gateway</html>"), resp(200))
    rl._GitHubIO.sleep = None          # the reader falls back to time.sleep
    with pytest.raises(AssertionError, match="real sleep"):
        rl.github_issue_api("issues/1")
    assert len(f.calls) == 1


def _t22_publish_twice(fake, tmp_path, monkeypatch):
    import native_feedback_delivery as nfd
    root = _t22_root(tmp_path)
    seen = []
    fake(router=_t22_github(root, seen=seen))
    monkeypatch.setattr(nfd, "parse_feedback", lambda payload, attempt: json.loads(payload))
    comments, writes = [], []

    def run(*args):
        if args[:2] == ("gh", "api"):
            return json.dumps(comments)
        if args[:3] == ("gh", "issue", "comment"):
            writes.append(args)
            comments.append({"user": {"login": "github-actions[bot]"}, "body": args[-1]})
            return ""
        raise AssertionError(args)
    feedback = {"schema_version": "x", "commands": []}
    for _ in range(2):
        result = nfd.publish(run, nfd._lifecycle_api, nfd.REPO, root, TASK22, SHA22, 1,
                             feedback, "BLOCKED_OR_FAILED")
    assert result == "FEEDBACK_ALREADY_PUBLISHED" and len(writes) == 1
    assert nfd.marker(TASK22, SHA22, 1) in comments[0]["body"]
    assert any("events?per_page=100&page=2" in p for p in seen)      # paginated events
    assert seen.count("git/ref/heads/main") >= 4                         # D22 revalidation brackets


@pytest.mark.parametrize("broken", ["git/ref/heads/main", "events?per_page=100&page=2",
                                    "contents/pilot/orchestrator/request_lifecycle_control.json",
                                    "issues/901"])
def test_t22_no_write_if_any_read_fails(fake, tmp_path, monkeypatch, broken):
    import native_feedback_delivery as nfd
    root = _t22_root(tmp_path)
    fake(router=_t22_github(root, broken=broken))
    monkeypatch.setattr(nfd, "parse_feedback", lambda payload, attempt: json.loads(payload))
    writes = []

    def run(*args):
        writes.append(args)
        return "[]"
    with pytest.raises(nfd.FeedbackBlocked) as info:
        nfd.publish(run, nfd._lifecycle_api, nfd.REPO, root, TASK22, SHA22, 1,
                    {"schema_version": "x", "commands": []}, "BLOCKED_OR_FAILED")
    assert str(info.value) == "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"
    assert not any(a[:3] == ("gh", "issue", "comment") for a in writes)


def test_t22_direct_issue_read_failure_is_typed(fake, tmp_path, monkeypatch):
    """M2: the issue read after D22 exits typed, never as a traceback."""
    import native_feedback_delivery as nfd
    monkeypatch.setattr(nfd, "parse_feedback", lambda payload, attempt: {})
    monkeypatch.setattr(nfd, "issue_for_task", lambda root, task: 901)
    monkeypatch.setattr(nfd, "request_state", lambda *a, **k: rl.OPEN)
    fake(resp(504, "gateway"))
    with pytest.raises(nfd.FeedbackBlocked) as info:
        nfd.publish(lambda *a: pytest.fail("write"), nfd._lifecycle_api, nfd.REPO, tmp_path,
                    TASK22, SHA22, 1, {}, "FAIL")
    assert str(info.value) == "REQUEST_STATE_UNRESOLVED:GITHUB_5XX"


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
    assert all("rate_limit" not in " ".join(argv) for argv, _, _ in f.calls)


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
