"""T5 browser gate: no hidden oracle, keys, or external networking."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch
import pytest

from pilot.worker_v08 import playwright_gate as gate


def test_only_local_application_ports_allowed():
    for url in ("http://127.0.0.1:3000/", "http://localhost:8080/v3/api-docs",
                "ws://127.0.0.1:3000/_next/webpack-hmr", "http://[::1]:3000/"):
        assert gate.local_url(url)
    for url in ("https://example.org", "http://127.0.0.1:4444",
                "https://localhost:3000@evil.invalid/",
                "file:///etc/passwd", "http://10.0.0.1:3000/",
                "http://127.0.0.1.evil.invalid:3000/"):
        assert not gate.local_url(url)


def test_unsafe_browser_paths_block():
    for path in ("//example.org", "http://remote.test/", "/bad\\escape", "/line\nnext"):
        with pytest.raises(gate.BrowserBlocked, match="BROWSER_PATH_INVALID"):
            gate.check_path(path)


def test_missing_browser_is_explicit_no_approval(tmp_path):
    (tmp_path / "apps/time-service").mkdir(parents=True)
    (tmp_path / "apps/time-service/pom.xml").write_text("<project/>")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/package.json").write_text("{}")
    with patch.object(gate, "available", side_effect=gate.BrowserBlocked(
            "NAVEGADOR_NO_DISPONIBLE")), patch.object(gate, "_spawn") as launch:
        with pytest.raises(gate.BrowserBlocked, match="NAVEGADOR_NO_DISPONIBLE"):
            gate.verify(tmp_path, path="/", selector="main", text=None, title=None)
        launch.assert_not_called()


def test_application_start_failure_is_explicit(tmp_path):
    (tmp_path / "apps/time-service").mkdir(parents=True)
    (tmp_path / "apps/time-service/pom.xml").write_text("<project/>")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/package.json").write_text("{}")
    with patch.object(gate, "available"), patch.object(
            gate, "_spawn", side_effect=gate.BrowserBlocked("APP_NO_ARRANCA")):
        with pytest.raises(gate.BrowserBlocked, match="APP_NO_ARRANCA"):
            gate.verify(tmp_path, path="/", selector="main", text=None, title=None)


def test_backend_start_turns_maven_prefixes_filter_off(tmp_path, monkeypatch):
    # CHG-0787: the gate's own mvn never fetches .meta/prefixes-* (it slept on
    # 429 retries: BACKEND TIMEOUT_90S), whatever settings.xml the host has.
    (tmp_path / "apps/time-service").mkdir(parents=True)
    (tmp_path / "apps/time-service/pom.xml").write_text("<project/>")
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/package.json").write_text("{}")
    monkeypatch.setattr(gate, "APP_START_ATTEMPTS", 1)
    with patch.object(gate, "available"), patch.object(
            gate, "_spawn", side_effect=gate.BrowserBlocked("APP_NO_ARRANCA")) as launch:
        with pytest.raises(gate.BrowserBlocked, match="APP_NO_ARRANCA"):
            gate.verify(tmp_path, path="/", selector="main", text=None, title=None)
    argv = launch.call_args_list[0].args[0]
    assert argv[:2] == ["mvn", "-B"] and "spring-boot:run" in argv
    assert "-Daether.remoteRepositoryFilter.prefixes=false" in argv


def test_no_app_files_is_failure_not_success(tmp_path):
    with pytest.raises(gate.BrowserBlocked, match="APP_NO_ARRANCA"):
        gate.verify(tmp_path, path="/", selector="main", text=None, title=None)


def test_frontend_generic_acceptance_and_exam_command_format():
    import sys
    orchestrator = str(Path(__file__).resolve().parents[1] / "orchestrator")
    if orchestrator not in sys.path:
        sys.path.insert(0, orchestrator)
    from pilot.orchestrator.generate_chain import acceptance
    commands = acceptance("FRONTEND", ["frontend/src/app/page.tsx"])
    browser = [entry for entry in commands if entry["name"] == "frontend-browser-visible"]
    assert len(browser) == 1
    assert browser[0]["argv"] == ["lf-python", "pilot/worker_v08/playwright_gate.py",
                                  "--path", "/", "--selector", "body"]
    assert browser[0]["timeout_seconds"] >= 200
    # Examiner can supply distinct flags inside the encrypted oracle's normal
    # AcceptanceCommand, but its content is never created or read here.
    import sys
    vendor = str(Path(__file__).resolve().parents[2] / "vendor/programming-agent/src")
    if vendor not in sys.path:
        sys.path.insert(0, vendor)
    from programming_agent_runner.worker_spec import _acceptance_commands
    examiner = _acceptance_commands([{
        "name": "browser-exam", "argv": ["python3",
        "pilot/worker_v08/playwright_gate.py", "--path", "/different",
        "--selector", "main", "--text", "visible result"],
        "timeout_seconds": 240, "max_output_bytes": 32000}])
    assert len(examiner) == 1




# --- Declarative visible suite (data-only cases) -------------------------
import json as _json

import pytest as _pytest

from pilot.worker_v08 import playwright_gate as _gate


def _write(tmp, name, data):
    folder = tmp / "suite"
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(_json.dumps(data))
    return "suite"


def test_suite_accepts_declarative_cases(tmp_path):
    rel = _write(tmp_path, "a.json", {"covers": ["R1"], "cases": [
        {"id": "c1", "path": "/x", "selector": "main", "text": "Hola",
         "css": {"font-size": "16px"}, "box": {"width": 320, "tolerance_px": 2},
         "viewport": {"width": 1440, "height": 900}},
        {"id": "c2", "selector": ".err", "count": 0}]})
    assert [c["id"] for c in _gate.load_suite(tmp_path, rel)] == ["c1", "c2"]


def test_empty_or_missing_suite_has_no_cases(tmp_path):
    assert _gate.load_suite(tmp_path, "absent") == []


@_pytest.mark.parametrize("case", [
    {"id": "x", "selector": "main", "script": "alert(1)"},
    {"id": "x", "selector": "main", "path": "http://evil/"},
    {"id": "x", "selector": "main", "css": {"Font Size": "1"}},
    {"id": "x", "selector": "main", "box": {"width": -1}},
    {"id": "x", "selector": ""},
    {"id": "bad id!", "selector": "main"},
])
def test_case_with_code_or_unsafe_values_is_denied(tmp_path, case):
    rel = _write(tmp_path, "a.json", {"cases": [case]})
    with _pytest.raises(_gate.BrowserBlocked):
        _gate.load_suite(tmp_path, rel)


def test_duplicate_case_ids_and_parent_paths_are_denied(tmp_path):
    rel = _write(tmp_path, "a.json", {"cases": [{"id": "c", "selector": "a"}]})
    _write(tmp_path, "b.json", {"cases": [{"id": "c", "selector": "b"}]})
    with _pytest.raises(_gate.BrowserBlocked):
        _gate.load_suite(tmp_path, rel)
    with _pytest.raises(_gate.BrowserBlocked):
        _gate.load_suite(tmp_path, "../etc")


def test_repository_suite_is_valid():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    assert _gate.load_suite(root, "frontend/visible-tests")


def test_visibility_only_case_is_not_a_characterization(tmp_path):
    rel = _write(tmp_path, "a.json", {"cases": [{"id": "v", "selector": "main"}]})
    with _pytest.raises(_gate.BrowserBlocked, match="BROWSER_CASE_WITHOUT_ASSERTION"):
        _gate.load_suite(tmp_path, rel)


def test_every_css_and_box_assertion_gets_a_mutation():
    case = {"id": "c", "selector": "#x", "css": {"color": "rgb(0, 0, 0)", "font-size": "16px"},
            "box": {"width": 400, "height": 300, "tolerance_px": 2}}
    found = _gate.mutations(case)
    # CHG-1000: flex-shrink is fixed first, so a shrinking flex item takes the size
    assert [sorted(m) for m in found] == [["color"], ["font-size"],
                                          ["flex-shrink", "max-width", "min-width", "width"],
                                          ["flex-shrink", "height", "max-height", "min-height"]]
    assert list(found[2])[0] == "flex-shrink"
    # the forced size is always outside the tolerance
    assert int(found[2]["width"][0][:-2]) - 400 > 2
    assert _gate.mutations({"id": "t", "selector": "a", "text": "x"}) == []


def test_app_start_flake_is_retried_once_but_assertions_never(monkeypatch):
    calls = []
    monkeypatch.setattr(_gate.time, "sleep", lambda s: None)
    def flaky(root, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise _gate.BrowserBlocked("APP_NO_ARRANCA")
    monkeypatch.setattr(_gate, "_verify_once", flaky)
    _gate.verify(".", path="/", selector="main", text=None, title=None)
    assert len(calls) == 2
    calls.clear()
    monkeypatch.setattr(_gate, "_verify_once",
                        lambda root, **kw: (calls.append(1), (_ for _ in ()).throw(
                            _gate.BrowserBlocked("APP_NO_ARRANCA")))[1])
    with _pytest.raises(_gate.BrowserBlocked, match="APP_NO_ARRANCA"):
        _gate.verify(".", path="/", selector="main", text=None, title=None)
    assert len(calls) == _gate.APP_START_ATTEMPTS
    calls.clear()
    def wrong(root, **kw):
        calls.append(1)
        raise _gate.BrowserBlocked("BROWSER_ASSERTION_FAILED:c1")
    monkeypatch.setattr(_gate, "_verify_once", wrong)
    with _pytest.raises(_gate.BrowserBlocked, match="ASSERTION"):
        _gate.verify(".", path="/", selector="main", text=None, title=None)
    assert len(calls) == 1


def test_failed_start_says_component_cause_and_redacted_tail(tmp_path, capsys, monkeypatch):
    import sys as _sys
    from pilot.worker_v08 import playwright_gate as gate
    monkeypatch.setenv("DB_PASSWORD", "pw-not-echoed")
    script = ("import sys; print('Downloading spring-boot-maven-plugin'); "
              "print('url pw-not-echoed'); print('password=abcdefghijklmnopqrstu'); sys.exit(3)")
    proc = gate._spawn([_sys.executable, "-c", script], tmp_path)
    proc.wait(timeout=10)
    import pytest as _pytest
    with _pytest.raises(gate.BrowserBlocked, match="APP_NO_ARRANCA"):
        gate.wait_local(1, proc, seconds=2, name="BACKEND")
    err = capsys.readouterr().err
    assert "APP_NO_ARRANCA_DETALLE: BACKEND EXIT_3" in err
    assert "APP_NO_ARRANCA_INDICIO: BACKEND MAVEN_DEPENDENCY_TRANSFER" in err
    assert "Downloading spring-boot-maven-plugin" not in err
    gate._stop(proc)
    assert proc._lf_log.closed
    assert "pw-not-echoed" not in err and "abcdefghijklmnopqrstu" not in err


def test_diagnosis_never_echoes_arbitrary_child_output(tmp_path, capsys):
    import sys
    proc = gate._spawn([sys.executable, "-c", "print('unclassified-sensitive-value'); print('Address already in use')"], tmp_path)
    try:
        proc.wait(timeout=10)
        with pytest.raises(gate.BrowserBlocked, match="APP_NO_ARRANCA"):
            gate.wait_local(1, proc, seconds=2, name="FRONTEND")
        err = capsys.readouterr().err
        assert "FRONTEND EXIT_0" in err
        assert "FRONTEND PORT_IN_USE" in err
        assert "unclassified-sensitive-value" not in err
    finally:
        gate._stop(proc)


def test_diagnosis_bounded_tail_and_preserves_write_offset(tmp_path, capsys):
    import sys
    proc = gate._spawn([sys.executable, "-c", "print('Address already in use'); print('x' * 70000); print('Connection refused')"], tmp_path)
    try:
        proc.wait(timeout=10)
        pos = proc._lf_log.tell()
        gate._start_diagnosis("BACKEND", proc, 90)
        err = capsys.readouterr().err
        assert "DATABASE_CONNECTION" in err and "PORT_IN_USE" not in err
        assert proc._lf_log.tell() == pos
    finally:
        gate._stop(proc)


# --- CHG-0782: thread dump of the Maven JVM on BACKEND TIMEOUT (CI only) -----
class _HungProc:
    pid = 424242

    def poll(self):
        return None


def _fake_maven_watch(monkeypatch, fake):
    import importlib
    import sys
    monkeypatch.setitem(sys.modules, "pilot.tools.maven_watch", fake)
    # `from pilot.tools import maven_watch` reads the package attribute first.
    monkeypatch.setattr(importlib.import_module("pilot.tools"), "maven_watch", fake, raising=False)


def test_without_watch_dir_maven_watch_is_never_imported():
    """The Worker's path: no LF_MAVEN_WATCH_DIR, so the timeout diagnosis is
    exactly as before and pilot.tools.maven_watch is not even imported."""
    import os
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[2]
    code = ("import sys\n"
            "from pilot.worker_v08 import playwright_gate as gate\n"
            "class P:\n pid = 424242\n def poll(self): return None\n"
            "try:\n gate.wait_local(1, P(), seconds=0, name='BACKEND')\n"
            "except gate.BrowserBlocked as exc:\n print('BLOCKED', exc)\n"
            "print('IMPORTED', 'pilot.tools.maven_watch' in sys.modules)\n")
    env = {k: v for k, v in os.environ.items() if k != "LF_MAVEN_WATCH_DIR"}
    result = subprocess.run([sys.executable, "-c", code], cwd=root, env=env,
                            capture_output=True, text=True, timeout=60)
    assert "BLOCKED APP_NO_ARRANCA" in result.stdout, result.stderr
    assert "IMPORTED False" in result.stdout
    assert result.stderr.strip().splitlines() == ["APP_NO_ARRANCA_DETALLE: BACKEND TIMEOUT_0S"]


def test_backend_timeout_with_watch_dir_attaches_dump(tmp_path, capsys, monkeypatch):
    import sys
    import types
    calls = []
    fake = types.ModuleType("pilot.tools.maven_watch")
    fake.gate_dump = lambda pid, out, budget: (calls.append((pid, out, budget)) or (
        "gate-backend-424242-1.txt",
        ["ESPERA: main RUNNABLE sun.nio.ch.NioSocketImpl.read",
         "CONEXION: ESTAB 10.1.2.3:443 (repo.example.test)"]))
    _fake_maven_watch(monkeypatch, fake)
    monkeypatch.setenv("LF_MAVEN_WATCH_DIR", str(tmp_path))
    with pytest.raises(gate.BrowserBlocked, match="^APP_NO_ARRANCA$"):
        gate.wait_local(1, _HungProc(), seconds=0, name="BACKEND")
    err = capsys.readouterr().err.splitlines()
    assert calls == [(424242, str(tmp_path), gate.MAVEN_WATCH_BUDGET)]
    assert err == ["APP_NO_ARRANCA_DETALLE: BACKEND TIMEOUT_0S",
                   "APP_NO_ARRANCA_VOLCADO: BACKEND gate-backend-424242-1.txt",
                   "APP_NO_ARRANCA_ESPERA: main RUNNABLE sun.nio.ch.NioSocketImpl.read",
                   "APP_NO_ARRANCA_CONEXION: ESTAB 10.1.2.3:443 (repo.example.test)"]
    # Only the backend's Maven, and only on a timeout (never on a dead process).
    with pytest.raises(gate.BrowserBlocked, match="^APP_NO_ARRANCA$"):
        gate.wait_local(1, _HungProc(), seconds=0, name="FRONTEND")
    assert len(calls) == 1


def test_failing_dump_never_changes_the_verdict(tmp_path, capsys, monkeypatch):
    import sys
    import types
    fake = types.ModuleType("pilot.tools.maven_watch")

    def broken(*_args, **_kwargs):
        raise RuntimeError("no jcmd")
    fake.gate_dump = broken
    _fake_maven_watch(monkeypatch, fake)
    monkeypatch.setenv("LF_MAVEN_WATCH_DIR", str(tmp_path))
    with pytest.raises(gate.BrowserBlocked, match="^APP_NO_ARRANCA$"):
        gate.wait_local(1, _HungProc(), seconds=0, name="BACKEND")
    err = capsys.readouterr().err.splitlines()
    assert err == ["APP_NO_ARRANCA_DETALLE: BACKEND TIMEOUT_0S",
                   "APP_NO_ARRANCA_VOLCADO: BACKEND NO_DISPONIBLE RuntimeError"]


# --- CHG-0761: run every case and report expected vs observed ---------------
class _TimeoutError(Exception):
    pass


class _FakeElement:
    def __init__(self, page, spec):
        self.page, self.spec = page, spec

    def wait_for(self, state, timeout):
        if self.spec is None or (state == "visible" and not self.spec.get("visible", True)):
            raise _TimeoutError("timeout")

    def inner_text(self, timeout):
        return self.spec.get("text", "")

    def evaluate(self, js, arg):
        if js == gate.IN_PAGE_JS:
            # CHG-1080: this fake cannot run the in-page check; it says so as
            # the page does when it cannot decide without touching anything,
            # so these tests keep exercising the CHG-1076 path.
            self.page.in_page += 1
            return self.page.dom.get("__in_page__", {"doubt": "anchor-missing"})
        if js == gate.MUTATION_JS:
            self.page.mutations += 1
            # "fresh_only": the mutation shows only on a freshly loaded page
            # (a page that the in-page check cannot judge, CHG-1076).
            fresh = self.page.loads_since_case > 0
            self.page.mutated = self.spec.get("mutable", True) and (fresh or not self.spec.get("fresh_only"))
            return self.spec.get("mutable_ok", True)
        if js == gate.SNAPSHOT_JS:
            return {"attr": None, "mutated": self.page.mutated, "sticky": self.page.dirty}
        if js == gate.RESTORE_JS:
            self.page.mutated = False
            self.page.dirty = bool(self.spec.get("sticky"))   # the page does not come back
            return None
        if self.page.mutated:
            return "mutated"
        return self.spec.get("css", {}).get(arg, "")

    def bounding_box(self):
        if self.page.mutated:
            return {"width": 9999, "height": 9999, "x": 9999, "y": 9999}
        return self.spec.get("box")


class _FakeLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    def count(self):
        return self.page.dom.get(self.selector, {}).get("count", 1 if self.selector in self.page.dom else 0)

    @property
    def first(self):
        return _FakeElement(self.page, self.page.dom.get(self.selector))


class _FakePage:
    def __init__(self, dom):
        self.dom, self.visits, self.mutated = dom, [], False
        self.mutations, self.dirty, self.loads_since_case = 0, False, 0
        self.in_page = 0

    def set_viewport_size(self, size):
        pass

    def goto(self, url, **kw):
        self.visits.append(url)
        self.mutated = self.dirty = False
        self.loads_since_case += 1
        return type("Response", (), {"status": self.dom.get("__status__", 200)})()

    def locator(self, selector):
        return _FakeLocator(self, selector)

    def title(self):
        return "LF"


SUITE = [
    {"id": "c-width", "path": "/sbx-b2b-login", "selector": ".form", "css": {"max-width": "560px"},
     "viewport": {"width": 1440, "height": 900}},
    {"id": "c-missing", "path": "/sbx-b2b-login", "selector": "#absent", "count": 1},
    {"id": "c-ok", "path": "/sbx-b2b-login", "selector": "h1", "text": "Iniciar sesión"},
    {"id": "c-field", "path": "/sbx-b2b-login", "selector": "#sbx-email", "box": {"width": 560, "tolerance_px": 2}},
]
DOM = {".form": {"css": {"max-width": "512px"}}, "h1": {"text": "Iniciar sesión"},
       "#sbx-email": {"box": {"width": 512.0, "height": 64.0}}}


def test_suite_runs_every_case_and_names_expected_and_observed():
    page = _FakePage(DOM)
    failures, pending = gate.run_suite(page, SUITE, 1000, mutate=False)
    assert pending == 0 and len(page.visits) == 4                 # it did not stop at the first
    assert [(f["id"], f["property"], f["expected"], f["observed"]) for f in failures] == [
        ("c-width", "css:max-width", "560px", "512px"),
        ("c-missing", "count", "1", "0"),
        ("c-field", "box:width", "560 ± 2", "512.0")]
    assert failures[0]["viewport"] == "1440x900" and failures[1]["viewport"] == "default"
    assert {f["code"] for f in failures} == {"BROWSER_ASSERTION_FAILED:c-width",
                                            "BROWSER_ASSERTION_FAILED:c-missing",
                                            "BROWSER_ASSERTION_FAILED:c-field"}


def test_suite_exit_code_and_first_failure_code_are_kept(monkeypatch, capsys):
    """main() still prints the first failing case's code last and returns 1."""
    def fake_verify(root, **kw):
        failures, pending = gate.run_suite(_FakePage(DOM), kw["cases"], 1000, kw["mutate"])
        gate.report(failures, pending, len(kw["cases"]))
        raise gate.BrowserBlocked(failures[0]["code"])
    monkeypatch.setattr(gate, "verify", fake_verify)
    monkeypatch.setattr(gate, "load_suite", lambda root, suite: SUITE)
    monkeypatch.setattr("sys.argv", ["gate", "--suite", "frontend/visible-tests", "--mutation-check"])
    assert gate.main() == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert err[0] == "BROWSER_SUITE_FAILED: 3 de 4 casos fallan"
    assert err[-1] == "BROWSER_ASSERTION_FAILED:c-width"
    lines = [json.loads(line.split(" ", 1)[1]) for line in err if line.startswith("BROWSER_CASE_FAILED ")]
    assert lines[0] == {"id": "c-width", "path": "/sbx-b2b-login", "viewport": "1440x900",
                        "selector": ".form", "property": "css:max-width",
                        "expected": "560px", "observed": "512px"}


def test_mutation_check_still_rejects_a_non_discriminating_case():
    case = {"id": "c-weak", "selector": ".form", "css": {"max-width": "560px"}}
    page = _FakePage({".form": {"css": {"max-width": "560px"}, "mutable": False}})
    failures, _ = gate.run_suite(page, [case], 1000, mutate=True)
    assert [(f["id"], f["property"], f["code"]) for f in failures] == [
        ("c-weak", "mutation-check", "BROWSER_CASE_NOT_DISCRIMINATING:c-weak")]
    page = _FakePage({".form": {"css": {"max-width": "560px"}}})
    assert gate.run_suite(page, [case], 1000, mutate=True) == ([], 0)    # discriminating: passes
    # a failing case is never mutated (as before: mutation only after it passes)
    page = _FakePage({".form": {"css": {"max-width": "512px"}, "mutable": False}})
    failures, _ = gate.run_suite(page, [case], 1000, mutate=True)
    assert [f["property"] for f in failures] == ["css:max-width"]


def _counting(page):
    """Reset the fake's load counter when run_suite starts a case (case_mismatches)."""
    real = gate.case_mismatches

    def wrapped(p, case, timeout_ms):
        result = real(p, case, timeout_ms)
        p.loads_since_case = 0
        return result
    return wrapped


BOX_CASE = {"id": "c-box", "selector": "#f", "css": {"max-width": "560px"},
            "box": {"width": 512, "height": 64, "x": 10, "y": 20, "tolerance_px": 2}}
BOX_DOM = {"#f": {"css": {"max-width": "560px"}, "box": {"width": 512, "height": 64, "x": 10, "y": 20}}}


def test_chg1076_mutations_run_in_the_loaded_page(monkeypatch):
    """CHG-1076: one navigation per case; every mutation still runs and still fails the case."""
    monkeypatch.setattr(gate, "case_mismatches", _counting(None))
    page = _FakePage(BOX_DOM)
    assert gate.run_suite(page, [BOX_CASE], 1000, mutate=True) == ([], 0)
    assert len(page.visits) == 1 and page.mutations == len(gate.mutations(BOX_CASE)) == 5


def test_chg1076_a_page_that_does_not_come_back_is_loaded_again(monkeypatch):
    monkeypatch.setattr(gate, "case_mismatches", _counting(None))
    page = _FakePage({"#f": {**BOX_DOM["#f"], "sticky": True}})
    assert gate.run_suite(page, [BOX_CASE], 1000, mutate=True) == ([], 0)
    # the case's load, then one fresh load before each of the 4 later mutations
    assert len(page.visits) == 5 and page.mutations == 5


def test_chg1076_an_in_page_rejection_is_judged_on_fresh_pages(monkeypatch):
    """A case the in-page check would reject is checked again as before: the
    fresh verdict counts (here it discriminates, so it passes)."""
    monkeypatch.setattr(gate, "case_mismatches", _counting(None))
    page = _FakePage({"#f": {**BOX_DOM["#f"], "fresh_only": True}})
    assert gate.run_suite(page, [BOX_CASE], 1000, mutate=True) == ([], 0)
    assert len(page.visits) == 1 + 5 and page.mutations == 1 + 5
    # and a case that does not discriminate is still rejected, with the same code
    page = _FakePage({"#f": {**BOX_DOM["#f"], "mutable": False}})
    failures, _ = gate.run_suite(page, [BOX_CASE], 1000, mutate=True)
    assert [f["code"] for f in failures] == ["BROWSER_CASE_NOT_DISCRIMINATING:c-box"]
    page = _FakePage({"#f": {**BOX_DOM["#f"], "mutable_ok": False}})
    failures, _ = gate.run_suite(page, [BOX_CASE], 1000, mutate=True)
    assert [f["code"] for f in failures] == ["BROWSER_CASE_NOT_MUTABLE:c-box"]


def test_chg1076_discriminates_without_an_element_loads_the_page_first():
    page = _FakePage(BOX_DOM)
    gate.discriminates(page, BOX_CASE, 1000)
    assert len(page.visits) == 1 and page.mutations == 5


def test_report_fits_the_worker_excerpt_and_is_not_redacted(capsys):
    from programming_agent_runner.worker_secrets import secret_text_reason
    suite = json.loads((Path(__file__).resolve().parents[2]
                        / "frontend/visible-tests/sol-k91c33077cc68.json").read_text())["cases"]
    failures = [{"id": c["id"], "path": c.get("path", "/"), "selector": gate._short(c["selector"], 160),
                 "viewport": "1440x900", "property": "css:max-width",
                 "expected": "560px", "observed": "512px",
                 "code": "BROWSER_ASSERTION_FAILED:" + c["id"]} for c in suite * 3]
    gate.report(failures, 2, len(suite))
    err = capsys.readouterr().err
    assert len(err) <= gate.REPORT_MAX_CHARS + 200 < 4000          # Worker keeps the last 4000 chars
    assert err.splitlines()[0] == f"BROWSER_SUITE_FAILED: {len(suite)} de {len(suite)} casos fallan; 2 sin ejecutar por tiempo"
    assert err.splitlines()[-1].startswith("BROWSER_CASE_FAILED_MORE: ")
    assert secret_text_reason(err) is None                          # never "[REDACTED_PROBABLE_SECRET]"


def test_suite_budget_reports_pending_cases(monkeypatch):
    monkeypatch.setattr(gate, "SUITE_BUDGET_SECONDS", -1)
    failures, pending = gate.run_suite(_FakePage(DOM), SUITE, 1000, mutate=False)
    assert (failures, pending) == ([], len(SUITE))


def test_derived_from_is_a_bounded_string_note(tmp_path):
    rel = "suite"
    (tmp_path / rel).mkdir()
    ok = {"id": "c", "selector": "main", "count": 1, "derived_from": "pantalla.json token x"}
    (tmp_path / rel / "a.json").write_text(json.dumps({"cases": [ok]}))
    assert gate.load_suite(tmp_path, rel)[0]["derived_from"] == "pantalla.json token x"
    for bad in (7, "", "x" * 513):
        (tmp_path / rel / "a.json").write_text(json.dumps({"cases": [dict(ok, derived_from=bad)]}))
        with pytest.raises(gate.BrowserBlocked, match="BROWSER_CASE_INVALID"):
            gate.load_suite(tmp_path, rel)


def test_req1005_corrections_follow_the_contract_and_keep_every_other_case():
    """CHG-0761: only the cases that contradicted pantalla.json changed. Undoing
    exactly those three corrections gives back, byte for byte, the req-652
    characterization (sha256 pinned in the registry and in the old plan)."""
    import hashlib
    root = Path(__file__).resolve().parents[2]
    rel = "frontend/visible-tests/sol-k91c33077cc68.json"
    data = json.loads((root / rel).read_text())
    tokens = {t["token"]: t for t in json.loads((root / ".lf/worker-context/req1005frontend2/pantalla.json")
                                                .read_text())["sections"]["visual"]["layout_tokens"]}
    width = tokens["sbx_auth_form_max_width"]["px"]
    assert tokens["sbx_auth_form_width_tablet_ratio"]["max_token"] == "sbx_auth_form_max_width"
    changed = {"req652-characterization-desktop": ("css", {"max-width": f"{width}px"}, {"max-width": "512px"}),
               "req652-characterization-desktop-field-width": (
                   "box", {"width": width, "tolerance_px": 2}, {"width": 512, "tolerance_px": 2}),
               "req652-characterization-tablet": ("css", {"max-width": f"{width}px"}, {"max-width": "512px"})}
    for case in data["cases"]:
        if case["id"] in changed:
            key, now, before = changed.pop(case["id"])
            assert case[key] == now and "pantalla.json req1005frontend2" in case["derived_from"]
            assert case["pending_lot"] == "req1005frontend22"
            case[key] = before
            del case["derived_from"], case["pending_lot"]
        else:
            assert "derived_from" not in case and "pending_lot" not in case
    assert changed == {}
    original = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    assert hashlib.sha256(original).hexdigest() == \
        "5d05244c4883a90008db3d3565f1516949581b85cab0ffc4a970cd7f0de5e077"


def test_req1005_plan_pins_the_current_characterization_suite():
    """CP3.6 regenerates the pending lot only if the pin matches the suite."""
    import hashlib
    root = Path(__file__).resolve().parents[2]
    rel = "frontend/visible-tests/sol-k91c33077cc68.json"
    lots = json.loads((root / "pilot/runs/req-1005/lots.json").read_text())
    refs = [lot["characterization_ref"] for lot in lots["lots"] if "characterization_ref" in lot]
    assert [r["suite_path"] for r in refs] == [rel]
    assert refs[0]["suite_sha256"] == hashlib.sha256((root / rel).read_bytes()).hexdigest()


def test_a_page_that_does_not_render_says_its_http_status():
    """A page that fails to render must not look like a missing element."""
    page = _FakePage({"__status__": 503})
    failures, _ = gate.run_suite(page, SUITE[:2], 1000, mutate=False)
    assert [(f["property"], f["observed"]) for f in failures] == [
        ("visible", "no visible en 1000 ms (HTTP 503)"), ("count", "0 (HTTP 503)")]


# --- CHG-0761 (2): cases pending for a lot -----------------------------------
def _ctx(monkeypatch, *, task=None, job=None):
    for key in ("LF_WORKER_TASK", "GITHUB_ACTIONS", "GITHUB_JOB"):
        monkeypatch.delenv(key, raising=False)
    if task is not None:
        monkeypatch.setenv("LF_WORKER_TASK", task)
    if job is not None:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        monkeypatch.setenv("GITHUB_JOB", job)
    return gate.suite_context()


def _root(tmp_path, *, successor="req7frontend12", registry=(), recovery=True):
    (tmp_path / "pilot/orchestrator").mkdir(parents=True)
    (tmp_path / "pilot/registry").mkdir(parents=True)
    (tmp_path / "pilot/runs/req-7").mkdir(parents=True)
    if recovery:
        (tmp_path / gate.RECOVERY_POLICY).write_text(json.dumps({"schema_version": "LF_LOT_RECOVERY_V1",
            "recoveries": [{"request_id": "req-7", "lot_id": "SOL-001", "original_task": "req7frontend1",
                            "successor_task": successor}]}))
    (tmp_path / "pilot/runs/req-7/chain_plan.json").write_text(json.dumps({"request_id": "req-7",
        "bindings": [{"lot_id": "SOL-001", "task_name": "req7frontend1"}]}))
    (tmp_path / gate.REGISTRY).write_text(json.dumps({"entries": [
        {"request": r, "lot": l} for r, l in registry]}))
    return tmp_path


PENDING = {"id": "c560", "selector": ".form", "css": {"max-width": "560px"}, "pending_lot": "req7frontend12"}


def test_suite_context_comes_only_from_trusted_sources(monkeypatch):
    assert _ctx(monkeypatch, task="req7frontend12") == ("task", "req7frontend12")
    assert _ctx(monkeypatch, job="t5-browser-visible") == ("main", None)
    assert _ctx(monkeypatch) == ("unknown", None)                       # identity absent
    assert _ctx(monkeypatch, task="") == ("unknown", None)              # present but empty
    assert _ctx(monkeypatch, task="a,b") == ("unknown", None)           # ambiguous
    assert _ctx(monkeypatch, task="REQ") == ("unknown", None)
    assert _ctx(monkeypatch, job="other-job") == ("unknown", None)
    # a task identity always wins over the job (the Worker strips GITHUB_*)
    assert _ctx(monkeypatch, task="req7frontend1", job="t5-browser-visible") == ("task", "req7frontend1")


def test_pending_case_is_required_for_its_task_and_postponed_elsewhere(tmp_path, monkeypatch):
    root = _root(tmp_path)
    assert gate.pending_reason(PENDING, ("task", "req7frontend12"), root) is None
    assert gate.pending_reason(PENDING, ("task", "req7frontend1"), root) == "OTRA_TAREA:req7frontend1"
    assert gate.pending_reason(PENDING, ("main", None), root) == "MAIN_ANTES_DEL_LOTE"
    assert gate.pending_reason(PENDING, ("unknown", None), root) is None          # fail closed
    assert gate.pending_reason({k: v for k, v in PENDING.items() if k != "pending_lot"},
                               ("main", None), root) is None


def test_pending_case_is_required_once_its_lot_is_integrated(tmp_path):
    root = _root(tmp_path, registry=[("req-7", "SOL-001")])
    assert gate.pending_reason(PENDING, ("main", None), root) is None
    assert gate.pending_reason(PENDING, ("task", "req9backend1"), root) is None


@pytest.mark.parametrize("mark", [7, "", "REQ7", "req7 frontend12", ["req7frontend12"]])
def test_malformed_pending_mark_is_required(tmp_path, mark):
    assert gate.pending_reason(dict(PENDING, pending_lot=mark), ("main", None), _root(tmp_path)) is None


def test_unverifiable_or_ambiguous_lot_is_required(tmp_path):
    root = _root(tmp_path)
    (root / gate.REGISTRY).write_text("{not json")
    assert gate.pending_reason(PENDING, ("main", None), root) is None              # unreadable registry
    (root / gate.REGISTRY).unlink()
    assert gate.pending_reason(PENDING, ("main", None), root) is None              # registry missing
    root2 = _root(tmp_path / "two", successor="req7frontend12")
    (root2 / "pilot/runs/req-8").mkdir()
    (root2 / "pilot/runs/req-8/chain_plan.json").write_text(json.dumps({"request_id": "req-8",
        "bindings": [{"lot_id": "SOL-009", "task_name": "req7frontend12"}]}))
    assert gate.pending_reason(PENDING, ("main", None), root2) is None             # two lots claim it


def test_unknown_task_without_any_binding_is_not_integrated(tmp_path):
    """Before the recovery is enrolled, no trusted file binds the successor:
    its lot cannot be integrated, so main postpones (and reports) the case."""
    root = _root(tmp_path, recovery=False)
    assert gate.pending_reason(PENDING, ("main", None), root) == "MAIN_ANTES_DEL_LOTE"


def test_main_reports_postponed_cases_and_never_runs_or_mutates_them(tmp_path, monkeypatch, capsys):
    root = _root(tmp_path)
    ran = {}
    def fake_verify(root_, **kw):
        ran.update(ids=[c["id"] for c in kw["cases"]], mutate=kw["mutate"], pending=kw["pending_lot"])
    monkeypatch.setattr(gate, "verify", fake_verify)
    monkeypatch.setattr(gate, "load_suite", lambda r, s: [PENDING, SUITE[2]])
    _ctx(monkeypatch, job="t5-browser-visible")
    monkeypatch.setattr("sys.argv", ["gate", "--root", str(root), "--suite", "x", "--mutation-check"])
    assert gate.main() == 0
    assert ran == {"ids": ["c-ok"], "mutate": True, "pending": 1}
    out = capsys.readouterr().out.splitlines()
    assert json.loads(out[0].split(" ", 1)[1]) == {"id": "c560", "pending_lot": "req7frontend12",
                                                    "motivo": "MAIN_ANTES_DEL_LOTE"}
    assert out[-2:] == ["BROWSER_SUITE: 1 PASS, 1 PENDING_LOT", "BROWSER_SUITE_PASS:1"]
    # its own task: required and mutated like any other case
    _ctx(monkeypatch, task="req7frontend12")
    assert gate.main() == 0 and ran["ids"] == ["c560", "c-ok"] and ran["pending"] == 0


def test_failure_report_counts_postponed_cases(capsys):
    gate.report([{"id": "x", "path": "/", "viewport": "default", "selector": "a", "property": "count",
                  "expected": "1", "observed": "0", "code": "BROWSER_ASSERTION_FAILED:x"}], 0, 19, 3)
    assert capsys.readouterr().err.splitlines()[0] == "BROWSER_SUITE_FAILED: 1 de 19 casos fallan; 3 PENDING_LOT"


def test_t5_is_the_only_main_suite_context():
    import yaml
    jobs = yaml.safe_load((Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text())["jobs"]
    runs = "\n".join(str(step.get("run", "")) for step in jobs[gate.MAIN_SUITE_JOB]["steps"])
    assert "playwright_gate.py --suite frontend/visible-tests --mutation-check" in runs
    others = [name for name, job in jobs.items() if name != gate.MAIN_SUITE_JOB and "--suite frontend/visible-tests"
              in "\n".join(str(step.get("run", "")) for step in job.get("steps", []))]
    assert others == []


def test_worker_bridge_carries_the_registered_task(monkeypatch, tmp_path):
    from programming_agent_runner import worker_commands
    from pilot.worker_v08 import worker_db_env
    for key in worker_db_env.DB_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("pilot.worker_v08.fixture_credentials.fixture_environment", lambda: {})
    assert worker_db_env.native_task_name("LF-WORKER-NATIVE-REQ1005FRONTEND22") == "req1005frontend22"
    assert worker_db_env.native_task_name("OTHER-REQ1") is None
    with worker_db_env.worker_database_environment("req1005frontend22"):
        assert worker_commands._command_environment(tmp_path)["LF_WORKER_TASK"] == "req1005frontend22"
    for bad in (None, "", "Bad Task"):
        with worker_db_env.worker_database_environment(bad):
            assert "LF_WORKER_TASK" not in worker_commands._command_environment(tmp_path)


def test_publish_preflight_sets_the_published_task_not_the_sessions(monkeypatch, tmp_path):
    import subprocess as sp
    from pilot.orchestrator import publish_exam as pe
    seen = {}
    class P:
        pid = 1
        def __init__(self, argv, env, **kw): seen.update(env)
        def wait(self, timeout): return 0
    monkeypatch.setattr(sp, "Popen", P)
    monkeypatch.setenv("LF_WORKER_TASK", "stale-session-task")
    assert pe._visible_command(["true"], tmp_path, 5, task="req1005frontend22") == 0
    assert seen["LF_WORKER_TASK"] == "req1005frontend22"
    seen.clear()
    pe._visible_command(["true"], tmp_path, 5, task=None)
    assert "LF_WORKER_TASK" not in seen


# --- CHG-1080: no wait without a limit ---------------------------------------------
def test_chg1080_stalled_suite_stops_with_a_clear_code(capsys):
    """A suite still running at its limit is stopped: what it measured, the
    case that did not end and BROWSER_SUITE_STALLED:<case>, exit code 1, and
    the apps it started are stopped."""
    import threading
    exits, stopped = [], []
    done = threading.Event()
    real_stop = gate._stop
    gate._stop = lambda proc: stopped.append(proc)
    try:
        gate.PROGRESS.update(case="c-slow", total=3, done=1,
                             failures=[{"id": "c-1", "path": "/", "viewport": "default", "selector": "h1",
                                        "property": "text", "expected": "A", "observed": "B",
                                        "code": "BROWSER_ASSERTION_FAILED:c-1"}])
        gate.watch_stall(["backend", "frontend"], budget=0.05,
                         exit_fn=lambda code: (exits.append(code), done.set()))
        assert done.wait(5)
    finally:
        gate._stop = real_stop
    err = capsys.readouterr().err.strip().splitlines()
    assert exits == [1] and stopped == ["frontend", "backend"]
    assert err[0] == "BROWSER_SUITE_FAILED: 1 de 3 casos fallan; 2 sin ejecutar por tiempo"
    assert err[-1] == "BROWSER_SUITE_STALLED:c-slow"
    assert err[-2].startswith("BROWSER_SUITE_STALLED: el caso c-slow no terminó")


def test_chg1080_a_suite_that_ends_never_sees_the_watchdog():
    import time as _time
    exits = []
    finished = gate.watch_stall([], budget=0.2, exit_fn=exits.append)
    finished.set()
    _time.sleep(0.4)
    assert exits == []
    assert gate.SUITE_BUDGET_SECONDS == 300 and gate.MAX_CASES == 300   # neither moved (CHG-1080)


def test_chg1080_outside_pattern_never_lets_a_non_local_url_through():
    """The browser lets through, without the gate's handler, only what the
    pattern calls local: always a subset of local_url."""
    urls = ["http://127.0.0.1:3000/", "http://127.0.0.1:3000", "http://localhost:8080/x?y",
            "http://[::1]:3000/a", "https://127.0.0.1:3000/a", "http://127.0.0.1:30001/",
            "http://127.0.0.1/", "http://u@127.0.0.1:3000/", "http://u:p@localhost:3000/",
            "http://example.com/", "https://fonts.gstatic.com/x", "http://127.0.0.1:3000.evil.com/",
            "http://127.0.0.1:3000@evil.com/", "ws://127.0.0.1:3000/x", "data:text/plain,x",
            "http://127.0.0.2:3000/", "http://LOCALHOST:3000/", "http://0x7f000001:3000/",
            "http://localhost:8080#x", "file:///etc/passwd", "blob:http://127.0.0.1:3000/u"]
    for url in urls:
        if not gate.OUTSIDE.match(url):
            assert gate.local_url(url), url
    assert not gate.OUTSIDE.match("http://127.0.0.1:3000/_next/static/chunk.js")
    assert gate.OUTSIDE.match("https://cdn.example.com/x.js")


def test_chg1080_answers_only_their_paths():
    pattern = gate._path_pattern("/api/demo/session")
    assert pattern.match("http://127.0.0.1:3000/api/demo/session")
    assert pattern.match("http://127.0.0.1:8080/api/demo/session?x=1")
    assert not pattern.match("http://127.0.0.1:3000/api/demo/session/x")
    assert not pattern.match("http://127.0.0.1:3000/x/api/demo/session")
    assert not pattern.match("http://127.0.0.1:3000/api/demo/sessionx")
    assert gate._path_pattern("/a.b(c)").match("http://h/a.b(c)")
    assert not gate._path_pattern("/a.b").match("http://h/axb")
