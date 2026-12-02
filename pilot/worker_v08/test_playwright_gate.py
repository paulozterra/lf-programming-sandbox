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
    assert [sorted(m) for m in found] == [["color"], ["font-size"],
                                          ["max-width", "min-width", "width"],
                                          ["height", "max-height", "min-height"]]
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
        if js == gate.MUTATION_JS:
            self.page.mutated = self.spec.get("mutable", True)
            return self.spec.get("mutable_ok", True)
        if self.page.mutated:
            return "mutated"
        return self.spec.get("css", {}).get(arg, "")

    def bounding_box(self):
        if self.page.mutated:
            return {"width": 9999, "height": 9999}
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

    def set_viewport_size(self, size):
        pass

    def goto(self, url, **kw):
        self.visits.append(url)
        self.mutated = False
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
            case[key] = before
            del case["derived_from"]
        else:
            assert "derived_from" not in case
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
    """req1005frontend2 (3 attempts): the login page answered 500, every case
    was 'not visible' and the old feedback only said BROWSER_ASSERTION_FAILED."""
    page = _FakePage({"__status__": 500})
    failures, _ = gate.run_suite(page, SUITE[:2], 1000, mutate=False)
    assert [(f["property"], f["observed"]) for f in failures] == [
        ("visible", "no visible en 1000 ms (HTTP 500)"), ("count", "0 (HTTP 500)")]
