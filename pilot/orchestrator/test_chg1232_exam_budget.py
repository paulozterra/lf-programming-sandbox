"""CHG-1232: a blocked exam says why, and a failure before the exam runs or of
the environment does not spend one of its executions. Offline: no exam, no gh,
no Next.js (a two-process service stands for npm -> next)."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from pilot.orchestrator import exam_convention_v2 as v2
from pilot.orchestrator import exam_rounds as er
from pilot.orchestrator import examiner_claim as ec
from pilot.orchestrator import publish_exam as pe

HERE = Path(__file__).resolve().parent
TASK = "req9frontend1"
HELPER = v2.SCREEN_HELPER
SCREEN = '''import urllib.request
base = lf_start_screen(seconds=25)
if base is None:
    fail("ENV_SCREEN not started")
urllib.request.urlopen(base, timeout=5).read()
'''


# --- common start -----------------------------------------------------------

def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _busy(port):
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


SERVER = "import http.server as h,sys;h.HTTPServer(('127.0.0.1',int(sys.argv[1])),h.SimpleHTTPRequestHandler).serve_forever()"
# Like npm: the parent only waits for the child that holds the port.
PARENT = "import subprocess,sys;subprocess.run([sys.executable,'-c',sys.argv[1],sys.argv[2]])"


def _plan(monkeypatch, port, run=None, wait=8):
    run = run or [sys.executable, "-c", PARENT, SERVER, str(port)]
    monkeypatch.setattr(v2, "screen_plan", lambda: {"backend": None, "screen": {
        "run": run, "port": port, "install": None, "installed": None,
        "readiness": {"kind": "tcp", "path": None, "timeout_seconds": wait}}})
    # The same helper with a shorter pause before the retry.
    assert HELPER.count("_lf_time.sleep(5)") == 1
    monkeypatch.setattr(v2, "SCREEN_HELPER", HELPER.replace("_lf_time.sleep(5)", "_lf_time.sleep(0.2)"))


def _exam(tmp_path, script, timeout=60):
    raw = pe.build_oracle(v2.wrap(script), name="holdout", family="frontend", version="v1",
                          timeout=timeout, max_output=8000)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    return pe.run_oracle_v2(raw, work, sys.executable)[0]     # also EXAM_CLEANUP_LEAK


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "VENDOR_PATH", str(tmp_path / "none"))
    for name in ("DB_URL", "DB_USERNAME", "DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)


def test_the_screen_starts_twice_because_the_whole_tree_is_closed(tmp_path, monkeypatch):
    port = _free_port()
    _plan(monkeypatch, port)
    result = _exam(tmp_path, SCREEN + "if not lf_stop_screen():\n    fail('ENV_SCREEN not closed')\n" + SCREEN)
    assert (result.status, result.returncode) == ("PASS", 0), result.stderr
    assert not _busy(port)


def test_a_child_without_the_mark_is_closed_by_ancestry(tmp_path, monkeypatch):
    port = _free_port()
    bare = PARENT.replace("sys.argv[2]]", "sys.argv[2]],env={}")
    assert bare != PARENT
    _plan(monkeypatch, port, run=[sys.executable, "-c", bare, SERVER, str(port)])
    result = _exam(tmp_path, SCREEN + "if not lf_stop_screen():\n    fail('ENV_SCREEN not closed')\n")
    assert result.status == "PASS" and not _busy(port), result.stderr


def test_killing_only_the_parent_leaves_the_port_taken(tmp_path, monkeypatch):
    """The trap the common start removes: lf_popen kills npm, not its child."""
    port = _free_port()
    argv = [sys.executable, "-c", PARENT, SERVER, str(port)]
    script = f'''import socket, time
def busy():
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", {port})) == 0
process = lf_popen({argv!r})
while not busy():
    time.sleep(0.1)
process.kill()
process.wait()
time.sleep(0.5)
if busy():
    fail("STILL_BUSY")
'''
    work = tmp_path / "work"
    work.mkdir()
    done = subprocess.Popen([sys.executable, "-c", v2.wrap(script)], cwd=work, start_new_session=True)
    try:
        assert done.wait(timeout=30) == v2.exit_map(script)["STILL_BUSY"]
    finally:
        os.killpg(done.pid, 9)


@pytest.mark.parametrize("run,cause", [
    ([sys.executable, "-c", "raise SystemExit(3)"], "PROCESO_TERMINADO"),
    ([sys.executable, "-c", "raise SystemExit('Error: listen EADDRINUSE')"], "PUERTO_OCUPADO"),
    (["/nonexistent/npm"], "NO_SE_PUDO_LANZAR"),
    ([sys.executable, "-c", "import time;time.sleep(60)"], "TIEMPO_AGOTADO"),
])
def test_a_failed_start_gives_one_closed_cause(tmp_path, monkeypatch, run, cause):
    _plan(monkeypatch, _free_port(), run=run, wait=1)
    result = _exam(tmp_path, SCREEN)
    assert result.returncode == v2.exit_map(SCREEN)["ENV_SCREEN"]
    assert v2.env_cause(result.stderr) == cause


def test_a_port_taken_by_someone_else_is_named_and_never_killed(tmp_path, monkeypatch):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen(50)
        _plan(monkeypatch, other.getsockname()[1])
        result = _exam(tmp_path, SCREEN)
        assert v2.env_cause(result.stderr) == "PUERTO_OCUPADO"
        assert _busy(other.getsockname()[1])


def test_the_start_is_retried_once(tmp_path, monkeypatch):
    port, flag = _free_port(), tmp_path / "first"
    flaky = ("import os,sys\nif not os.path.exists(sys.argv[1]):\n open(sys.argv[1],'w').close();sys.exit(1)\n"
             "sys.argv[1:]=sys.argv[2:]\n" + SERVER)
    _plan(monkeypatch, port, run=[sys.executable, "-c", flaky, str(flag), str(port)])
    result = _exam(tmp_path, SCREEN)
    assert result.status == "PASS" and flag.exists()


# Like Next.js with a rejected node_modules: the port opens, then it dies on
# the first request, without a complete answer.
CRASHES = ("import os,socket,sys\ns=socket.socket();s.setsockopt(1,2,1);s.bind(('127.0.0.1',int(sys.argv[1])));"
           "s.listen()\nwhile True:\n c,_=s.accept()\n if c.recv(1):\n  os._exit(1)\n")
ERROR_PAGE = ("import http.server as h,sys\nclass H(h.BaseHTTPRequestHandler):\n def do_GET(s):\n"
              "  s.send_response(500);s.end_headers()\nh.HTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()")
MUTE = "import socket,sys,time;s=socket.socket();s.bind(('127.0.0.1',int(sys.argv[1])));s.listen();time.sleep(60)"


@pytest.mark.parametrize("server,cause", [(CRASHES, "PROCESO_TERMINADO"), (MUTE, "TIEMPO_AGOTADO")])
def test_an_open_port_is_not_a_started_screen(tmp_path, monkeypatch, server, cause):
    port = _free_port()
    _plan(monkeypatch, port, run=[sys.executable, "-c", server, str(port)], wait=3)
    result = _exam(tmp_path, SCREEN)
    assert result.returncode == v2.exit_map(SCREEN)["ENV_SCREEN"]
    assert v2.env_cause(result.stderr) == cause and not _busy(port)


def test_an_error_page_is_left_to_the_exam(tmp_path, monkeypatch):
    """What the screen answers is content: never turned into environment."""
    port = _free_port()
    _plan(monkeypatch, port, run=[sys.executable, "-c", ERROR_PAGE, str(port)])
    script = 'if lf_start_screen(seconds=25) is None:\n    fail("ENV_SCREEN")\nfail("RULE_ONE")\n'
    result = _exam(tmp_path, script)
    assert result.returncode == v2.exit_map(script)["RULE_ONE"]
    assert v2.env_cause(result.stderr) is None


# Answers the first request (the start) and dies on the next one (a case).
DIES_LATER = ("import http.server as h,os,sys\nclass H(h.BaseHTTPRequestHandler):\n n=0\n def do_GET(s):\n"
              "  H.n+=1\n  if H.n>1: os._exit(1)\n  s.send_response(200);s.end_headers()\n"
              "h.HTTPServer(('127.0.0.1',int(sys.argv[1])),H).serve_forever()")


def test_a_screen_that_dies_after_the_start_leaves_its_cause(tmp_path, monkeypatch):
    port = _free_port()
    _plan(monkeypatch, port, run=[sys.executable, "-c", DIES_LATER, str(port)])
    result = _exam(tmp_path, SCREEN + 'fail("RULE_ONE")\n')
    assert result.returncode == 1                       # the request of the case raised
    said = pe._exam_outcome(result, {"64": None, "65": "REQ-SBX-R-ONE"}, {})
    assert said == "EXIT_NONZERO:1:PANTALLA_CAIDA"
    code = "EXAM_REFERENCE_DOES_NOT_PASS:" + said
    assert er.kind(code, er.EXECUTION) == er.EXECUTION   # visible, never cheaper
    out = er.decide(TASK, er.result_line(code, er.EXECUTION), 2, 0, 0)
    assert out["next"] == "BLOCK" and v2.ENV_CAUSES["PANTALLA_CAIDA"] in out["comment"]
    # With cases, the verdict is still the last line.
    cased = SCREEN.replace("urllib.request.urlopen(base", "@lf_case\ndef one():\n    fail('RULE_ONE')\ntry:\n    urllib.request.urlopen(base"
                           ) + "except OSError:\n    pass\n"
    _plan(monkeypatch, port, run=[sys.executable, "-c", DIES_LATER, str(port)])
    result = _exam(tmp_path, cased)
    assert result.stderr.strip().splitlines()[-1].startswith("LF_S2_FAILS:"), result.stderr
    assert "LF_ENV_CAUSE:PANTALLA_CAIDA" in result.stderr


def _installed_plan(monkeypatch, port, needs):
    """A project whose service needs node_modules/<needs>, which only its own install writes."""
    install = ("import os;os.makedirs('app/node_modules',exist_ok=True);open('app/node_modules/ok','w').close();"
               "open('app/node_modules/.package-lock.json','w').close();open('installs','a').write('x')")
    run = (f"import os,sys\nif os.path.islink('app/node_modules') or not os.path.exists('app/node_modules/{needs}'):\n"
           " sys.exit('Error: Cannot find module')\n" + SERVER)
    _plan(monkeypatch, port)
    plan = v2.screen_plan()
    plan["screen"].update(run=[sys.executable, "-c", run, str(port)], installed="app/node_modules",
                          install=[sys.executable, "-c", install])
    monkeypatch.setattr(v2, "screen_plan", lambda: plan)


def test_linked_dependencies_are_installed_again_and_the_other_folder_is_untouched(tmp_path, monkeypatch):
    _installed_plan(monkeypatch, _free_port(), "ok")
    other = tmp_path / "other"
    other.mkdir()
    (other / "mine").write_text("x")
    (tmp_path / "work/app").mkdir(parents=True)
    link = tmp_path / "work/app/node_modules"
    link.symlink_to(other)
    result = _exam(tmp_path, SCREEN)
    assert result.status == "PASS", result.stderr
    assert not link.is_symlink() and [p.name for p in other.iterdir()] == ["mine"]


@pytest.mark.parametrize("before,installs", [("empty", 1), ("ready", 0), ("incomplete", 1)])
def test_dependencies_are_installed_unless_this_copy_has_them(tmp_path, monkeypatch, before, installs):
    modules = tmp_path / "work/app/node_modules"
    modules.mkdir(parents=True)
    if before != "empty":                      # incomplete: a finished install without what the app needs
        (modules / ".package-lock.json").write_text("own")
    if before == "ready":
        (modules / "ok").write_text("")
    _installed_plan(monkeypatch, _free_port(), "ok")
    assert _exam(tmp_path, SCREEN).status == "PASS"
    done = tmp_path / "work/installs"
    assert (len(done.read_text()) if done.exists() else 0) == installs


def test_dependencies_that_never_work_are_named(tmp_path, monkeypatch):
    _installed_plan(monkeypatch, _free_port(), "never")
    assert v2.env_cause(_exam(tmp_path, SCREEN).stderr) == "DEPENDENCIAS_NO_INSTALADAS"


def test_a_timeout_leaves_nothing_alive(tmp_path, monkeypatch):
    port = _free_port()
    _plan(monkeypatch, port)
    result = _exam(tmp_path, SCREEN + "import time\ntime.sleep(60)\n", timeout=4)
    assert result.reason == "TIMEOUT" and not _busy(port)


def test_only_an_exam_that_names_the_start_changes_its_bytes(monkeypatch):
    monkeypatch.setattr(v2, "screen_plan", lambda: pytest.fail("not for this exam"))
    script = 'def lf():\n    pass\nfail("A lf_start_screen in a text")\n'
    assert v2.wrap(script) == v2.PREAMBLE.format(
        exit_map=json.dumps(v2.exit_map(script), sort_keys=True), body=repr(script), signal_sha256="0" * 64)


def test_the_plan_is_the_projects_own_and_works_with_the_other_helpers():
    from pilot.config import project_config as pc
    plan = v2.screen_plan()
    npm = pc.component_commands(pc.area_component("FRONTEND", "npm"))
    assert plan["screen"]["run"] == npm["service"]["run"] and plan["screen"]["port"] == npm["service"]["port"]
    assert plan["screen"]["install"] == npm["install"] and plan["backend"]["port"] == 8080
    script = ('LF_API_RESPONSES = {"x": {"operation": "GET /a", "status": 200, "body": {}}}\n'
              + SCREEN + '@lf_case\ndef caso():\n    fail("CASE_ONE")\n')
    wrapped = v2.wrap(script)
    compile(wrapped, "exam", "exec")
    for name in ("lf_start_screen", "lf_stop_screen", "lf_api_route", "lf_case"):
        assert f"def {name}(" in wrapped
    raw = pe.build_oracle(wrapped, name="h", family="frontend", version="v1", timeout=300, max_output=8000)
    pe.worker_load(raw, pe.ROOT)
    assert v2.oracle_uses_cases(raw)


def test_the_start_cannot_be_redefined():
    with pytest.raises(v2.ConventionBlocked, match="EXAM_V2_LINT_FAIL_REDEFINED"):
        v2.lint("def lf_start_screen():\n    pass\n")


def test_note_for_a_new_frontend_exam_with_its_own_start(tmp_path, monkeypatch):
    area = {"value": "FRONTEND"}
    monkeypatch.setattr(pe, "lot_area", lambda folder, task: area["value"])
    a = SimpleNamespace(request="req-9", task=TASK)
    own = 'lf_popen(["npm"])\n'
    for skipped in ('import subprocess\nsubprocess.Popen(["npm"])\n',
                    'import subprocess as s\ns.run("npm run dev &", shell=True)\n',
                    'import subprocess\nsubprocess.run(["bash", "-c", "npm run dev &"])\n',
                    'from subprocess import Popen as P\nP(["npm"])\n',
                    'import os\nos.system("npm run dev &")\n',
                    own + 'lf_stop_screen()\n',
                    own + 'subject = "pilot/worker_v08/playwright_gate.py"\n'):
        assert pe.screen_note(tmp_path, a, skipped, True) == "EXAM_NOTE:SIN_ARRANQUE_COMUN", skipped
    gate = 'import subprocess\nsubprocess.run(["lf-python", "pilot/worker_v08/playwright_gate.py"])\n'
    for fine in (gate, 'import json\nfail("A")\n', own + SCREEN):
        assert pe.screen_note(tmp_path, a, fine, True) is None, fine
    assert pe.screen_note(tmp_path, a, own, True) == "EXAM_NOTE:SIN_ARRANQUE_COMUN"
    assert pe.screen_note(tmp_path, a, own + SCREEN, True) is None
    area["value"] = "BACKEND"
    assert pe.screen_note(tmp_path, a, own, True) is None


# --- the cause of a rejection ------------------------------------------------

def _result(code, stderr="", reason="EXIT_NONZERO", status="FAIL"):
    return SimpleNamespace(status=status, reason=reason, returncode=code, stderr=stderr)


def test_environment_failure_says_its_cause_and_content_keeps_its_code():
    signal = {"64": None, "65": "REQ-SBX-R-ONE"}
    marker = "LF_ENV_CAUSE:PUERTO_OCUPADO\nFAIL X"
    assert pe._exam_outcome(_result(64, marker), signal, {}) == "ENV:PUERTO_OCUPADO"
    assert pe._exam_outcome(_result(64), signal, {"64": "COMPILACION_FALLIDA"}) == "ENV:COMPILACION_FALLIDA"
    assert pe._exam_outcome(_result(64, "LF_ENV_CAUSE:secreto"), signal, {}) == "ENV:CAUSA_NO_DECLARADA"
    # A start that failed earlier never turns a content failure into environment.
    assert pe._exam_outcome(_result(65, marker), signal, {}) == "EXIT_NONZERO:65"
    assert pe._exam_outcome(_result(1, marker), signal, {}) == "EXIT_NONZERO:1"
    assert pe._exam_outcome(_result(None, marker, "TIMEOUT"), signal, {}) == "TIMEOUT:none"
    assert pe._exam_outcome(_result(None, status="BLOCKED"), signal, {}) == "ENV:NO_SE_PUDO_LANZAR"


def test_trace_declares_the_cause_with_a_closed_word():
    script = 'fail("A_ENV")\nfail("B_ENV")\nfail("C_RULE")\n'
    trace = {"A_ENV": "env:NAVEGADOR_NO_DISPONIBLE chromium", "B_ENV": "env:algo privado",
             "C_RULE": "rule:TIEMPO_AGOTADO"}
    assert v2.declared_env_causes(script, trace) == {"64": "NAVEGADOR_NO_DISPONIBLE"}


@pytest.mark.parametrize("last,code", [
    ("APP_NO_ARRANCA", "EXAM_REFERENCE_FAILS_VISIBLE:suite:APP_NO_ARRANCA"),
    ("BROWSER_CASE_FAILED", "EXAM_REFERENCE_FAILS_VISIBLE:suite"),
])
def test_visible_browser_gate_that_did_not_start_is_environment(tmp_path, monkeypatch, last, code):
    gate = tmp_path / "wt" / pe.BROWSER_GATE
    gate.parent.mkdir(parents=True)
    gate.write_text(f"import sys\nprint('APP_NO_ARRANCA: reintento de arranque 2', file=sys.stderr)\n"
                    f"print({last!r}, file=sys.stderr)\nsys.exit(1)\n")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path / "wt", check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path / "wt", check=True)
    template = tmp_path / "root/pilot/runs/req-9/templates" / f"{TASK}.task.json"
    template.parent.mkdir(parents=True)
    template.write_text(json.dumps({"task_spec": {"acceptance_commands": [
        {"name": "suite", "argv": ["lf-python", pe.BROWSER_GATE], "timeout_seconds": 30}]}}))
    monkeypatch.setattr(pe, "public_task", lambda root, request, task: task)
    monkeypatch.setattr(pe, "storage_path", lambda name, root: root / "pilot/runs")
    (tmp_path / "ref").mkdir()
    with pytest.raises(pe.ExamBlocked) as blocked:
        pe.visible_preflight(tmp_path / "root", "req-9", TASK, tmp_path / "wt", tmp_path / "ref",
                             sys.executable)
    assert str(blocked.value) == code
    assert er.kind(code, er.EXECUTION) == (er.ENVIRONMENT if last == "APP_NO_ARRANCA" else er.EXECUTION)


# --- kinds and public codes ---------------------------------------------------

@pytest.mark.parametrize("code,phase,kind", [
    ("EXAM_V2_LINT_DYNAMIC_CODE", "PREFLIGHT", "PREFLIGHT"),          # #1698, vuelta 1
    ("EXAM_CASE_UNDERIVABLE:MI_CASO:SOLO_REGLA", "PREFLIGHT", "PREFLIGHT"),   # #1698, vuelta 2
    ("EXAM_REFERENCE_DOES_NOT_PASS:ENV:TIEMPO_AGOTADO", "EXECUTION", "ENVIRONMENT"),
    ("EXAM_REFERENCE_DOES_NOT_PASS:EXIT_NONZERO:70", "EXECUTION", "EXECUTION"),
    ("EXAM_MUTANTS_NOT_FUNCTIONAL:m=EXIT_NONZERO:1", "EXECUTION", "EXECUTION"),
    ("EXAM_REFERENCE_FAILS_VISIBLE:frontend-build", "EXECUTION", "EXECUTION"),
    ("EXAM_ENV_NOT_READY:node", "ENVIRONMENT", "ENVIRONMENT"),
    ("EXAM_DB_RESET_FAILED", "EXECUTION", "ENVIRONMENT"),
    ("EXAM_DEPENDENCY_NOT_INTEGRATED:L-1", "PREFLIGHT", "WAIT"),
    ("REQUEST_CLOSED", "PREFLIGHT", "WAIT"),
    ("EXAM_REFERENCE_GATE:SPEC_UNRESOLVED:BASE", "PREFLIGHT", "WAIT"),
    ("EXAM_REFERENCE_GATE:REFERENCE_T8:STD-FE-01:X", "PREFLIGHT", "PREFLIGHT"),
    ("EXAM_TIME_BUDGET_EXCEEDED", "algo", "EXECUTION"),
])
def test_kind(code, phase, kind):
    assert er.kind(code, phase) == kind


@pytest.mark.parametrize("code,public", [
    ("EXAM_CASE_UNDERIVABLE:BOTON_REDIRIGE_MAL:SOLO_REGLA", "EXAM_CASE_UNDERIVABLE:SOLO_REGLA"),
    ("EXAM_MUTANTS_NOT_FUNCTIONAL:sin-boton=EXIT_NONZERO:71", "EXAM_MUTANTS_NOT_FUNCTIONAL:EXIT_NONZERO"),
    ("EXAM_RULE_WITHOUT_CASE:REQ-SBX-R-ONE", "EXAM_RULE_WITHOUT_CASE"),
    ("EXAM_CASE_CONTRADICTS_CONTRACT:GET:/a/{id}:401:CUERPO_FUERA_DE_ESQUEMA",
     "EXAM_CASE_CONTRADICTS_CONTRACT:CUERPO_FUERA_DE_ESQUEMA"),
    ("EXAM_REFERENCE_DOES_NOT_PASS:EXIT_NONZERO:70", "EXAM_REFERENCE_DOES_NOT_PASS:EXIT_NONZERO"),
    ("EXAM_REFERENCE_DOES_NOT_PASS:ENV:PUERTO_OCUPADO", "EXAM_REFERENCE_DOES_NOT_PASS:ENV:PUERTO_OCUPADO"),
    ("EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite", "EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite"),
    ("EXAM_ENV_NOT_READY:node,database", "EXAM_ENV_NOT_READY:node,database"),
    ("EXAM_REFERENCE_FAILS_VISIBLE:texto con espacios", "EXAM_REFERENCE_FAILS_VISIBLE"),
    ("texto libre del examen", "EXAM_CODE_UNREADABLE"),
])
def test_public_code_never_carries_the_exam(code, public):
    assert er.public_code(code) == public
    assert er.public_code(public) == public


# --- limits --------------------------------------------------------------------

def _spend(kinds, codes=None):
    spent, out = [0, 0, 0], None
    for kind in kinds:
        out = er.decide(TASK, f"EXAM_ROUND:{kind}:{(codes or {}).get(kind, 'EXAM_LINT_ASSERT')}", *spent)
        spent = [out["execution"], out["preflight"], out["environment"]]
    return out


def test_1698_would_still_have_its_three_executions():
    """Two text controls and a failed start: before, blocked with one run."""
    out = _spend(["PREFLIGHT", "PREFLIGHT", "ENVIRONMENT"])
    assert (out["next"], out["execution"], out["preflight"], out["environment"]) == ("RETRY", 0, 2, 1)
    assert out["comment"] == ec.alive_body(TASK, 1, 2, 1)


@pytest.mark.parametrize("kind,limit", [("EXECUTION", 3), ("PREFLIGHT", 6), ("ENVIRONMENT", 3)])
def test_each_kind_blocks_at_its_own_limit(kind, limit):
    assert _spend([kind] * (limit - 1))["next"] == ("LATER" if kind == "ENVIRONMENT" else "RETRY")
    out = _spend([kind] * limit)
    assert out["next"] == "BLOCK" and out["comment"].startswith(ec.TERMINAL[0])


def test_a_short_outage_does_not_block_in_minutes():
    """The second environment failure ends the session with its claim: it
    expires, the route offers the task again and the count goes on."""
    assert _spend(["ENVIRONMENT"])["next"] == "RETRY"
    out = _spend(["ENVIRONMENT", "ENVIRONMENT"])
    assert out["next"] == "LATER" and str(ec.EXPIRY_MINUTES) in out["comment"]
    rows = [_comment(1, ec.CLAIM + "\n" + ec.LIVENESS_MARKER, 0), _comment(2, out["comment"], 5)]
    at = lambda minute: datetime(2026, 12, 30, 10, tzinfo=timezone.utc) + timedelta(minutes=minute)
    assert ec.claim_status(rows, TASK, at(90))["status"] == "LIVE"
    late = ec.claim_status(rows, TASK, at(96))
    assert late["status"] == "EXPIRED" and late["environment_spent"] == 2 and late["rounds_spent"] == 0
    assert _spend(["ENVIRONMENT"] * 3)["next"] == "BLOCK"
    assert _spend(["PREFLIGHT"] * 2)["next"] == "RETRY"      # only the environment waits


def test_start_of_a_session():
    assert er.start(TASK, 1, 2, 1) == {
        "task": TASK, "kind": None, "code": None, "execution": 1, "preflight": 2, "environment": 1,
        "next": "RETRY", "comment": ec.alive_body(TASK, 2, 2, 1)}
    out = er.start(TASK, 3, 1, 0)
    assert out["next"] == "BLOCK" and "EXAM_REHEARSAL_FAILED" in out["comment"]
    assert out["comment"].startswith(ec.TERMINAL[0]) and "ejecuciones del examen 3 de 3" in out["comment"]
    for kind in ("EXECUTION", "PREFLIGHT", "ENVIRONMENT"):   # nothing left: never a fourth
        assert er.decide(TASK, f"EXAM_ROUND:{kind}:EXAM_LINT_ASSERT", 3, 1, 0)["next"] == "BLOCK"


def test_wait_costs_nothing():
    out = er.decide(TASK, "EXAM_ROUND:WAIT:REQUEST_CLOSED", 2, 5, 2)
    assert (out["next"], out["execution"], out["preflight"], out["environment"], out["comment"]) == (
        "WAIT", 2, 5, 2, None)


def test_block_notice_says_the_cause_and_no_exam_content():
    out = er.decide(TASK, "EXAM_ROUND:ENVIRONMENT:EXAM_REFERENCE_DOES_NOT_PASS:ENV:PUERTO_OCUPADO", 0, 2, 2)
    assert v2.ENV_CAUSES["PUERTO_OCUPADO"] in out["comment"]
    assert "fallos de entorno (3)" in out["comment"] and "Ninguna vuelta" in out["comment"]
    # A hand-written line is cleaned again.
    out = er.decide(TASK, "EXAM_ROUND:EXECUTION:EXAM_MUTANTS_NOT_FUNCTIONAL:sin-boton=TIMEOUT:none", 2, 0, 0)
    assert "sin-boton" not in json.dumps(out)


def test_cli(capsys):
    args = ["--task", TASK, "--execution", "0", "--preflight", "0", "--environment", "0", "--result"]
    assert er.main([*args, "EXAM_ROUND:PREFLIGHT:EXAM_LINT_ASSERT"]) == 0
    assert json.loads(capsys.readouterr().out)["preflight"] == 1
    assert er.main([*args, "EXAM_LINT_ASSERT"]) == 2
    capsys.readouterr()
    assert er.main(args[:-1]) == 0
    assert json.loads(capsys.readouterr().out)["comment"] == ec.alive_body(TASK, 1)


# --- a session that takes the task again ------------------------------------------

def _comment(cid, body, minute, assoc="OWNER"):
    return {"id": cid, "created_at": f"2026-12-30T10:{minute:02d}:00Z", "body": body,
            "user": {"login": "x"}, "author_association": assoc}


def test_what_was_spent_survives_the_session_and_ends_with_the_round(monkeypatch, capsys):
    claim = ec.CLAIM + "\n" + ec.LIVENESS_MARKER
    rows = [_comment(1, claim, 0), _comment(2, ec.alive_body(TASK, 1, 2, 1), 5),
            _comment(3, f"<!-- LF_EXAMINER_SPENT:{TASK}:6:3 -->", 6, assoc="NONE")]
    assert ec.spent(rows, TASK) == {"execution": 0, "preflight": 2, "environment": 1}
    monkeypatch.setattr(ec, "_comments", lambda repo, issue: (rows, 1))
    assert ec.main(["--issue", "5", "--comment-id", "1", "--settle", "0", "--task", TASK]) == 0
    assert json.loads(capsys.readouterr().out)["spent"]["preflight"] == 2
    rows.append(_comment(4, ec.TERMINAL[0] + ": `X`.", 7))
    assert ec.spent(rows, TASK) == {"execution": 0, "preflight": 0, "environment": 0}


def _t40(cid, minute, mark, head):
    return {**_comment(cid, f"<!-- {mark}:{TASK}:{head * 12}:X -->\nEnsayo T40", minute, assoc="NONE"),
            "user": {"login": ec.BOT}}


def _published(cid, minute):
    return _comment(cid, ec.PUBLISHED + " en el PR #9.", minute)


def test_publishing_does_not_erase_what_was_spent():
    """Two vueltas spent, the third published, its T40 failed: before, 0/0/0."""
    claim = ec.CLAIM + "\n" + ec.LIVENESS_MARKER
    rows = [_comment(1, claim, 0), _comment(2, ec.alive_body(TASK, 1, 2, 1), 2),
            _comment(3, ec.alive_body(TASK, 3, 2, 1), 5), _published(4, 8),
            _comment(5, ec.alive_body(TASK, 3, 2, 1), 9),              # waiting for the T40
            _t40(6, 10, "LF_EXAM_T40_FAILED", "a"), _comment(7, claim, 12)]
    assert ec.spent(rows, TASK) == {"execution": 3, "preflight": 2, "environment": 1}
    assert ec.decide(rows, 7) == "CLAIM_WON" and ec.still_holds(rows, 7, TASK) == "HOLD"
    assert er.start(TASK, **ec.spent(rows, TASK))["next"] == "BLOCK"
    blocked = rows + [_comment(8, ec.TERMINAL[0] + ": `X`.", 13)]
    by_route = rows + [_t40(8, 13, "LF_EXAM_T40_BLOCKED", "b")]
    withdrawn = rows + [_comment(8, ec.TERMINAL[2] + ": X", 13)]
    for ended in (blocked, by_route, withdrawn):                       # the owner's or the route's decision
        assert ec.spent(ended, TASK) == {"execution": 0, "preflight": 0, "environment": 0}


def test_each_failed_t40_costs_one_vuelta():
    claim = ec.CLAIM + "\n" + ec.LIVENESS_MARKER
    rows = [_comment(1, claim, 0), _comment(2, ec.alive_body(TASK, 1), 1)]
    assert ec.spent(rows, TASK)["execution"] == 0
    rows += [_published(3, 2), _comment(4, claim, 5)]                  # the route's notice may come later
    assert ec.spent(rows, TASK)["execution"] == 1
    rows += [_comment(5, ec.alive_body(TASK, 2), 6), _t40(6, 7, "LF_EXAM_T40_FAILED", "a")]
    assert ec.spent(rows, TASK)["execution"] == 1
    # Corrected on the same branch without another "examen publicado": the
    # route's own notices still count.
    rows.append(_t40(7, 9, "LF_EXAM_T40_FAILED", "b"))
    assert ec.spent(rows, TASK)["execution"] == 2
    forged = {**_t40(8, 10, "LF_EXAM_T40_BLOCKED", "c"), "user": {"login": "y"}}
    assert ec.spent(rows + [forged], TASK)["execution"] == 2


def test_alive_body_without_spending_is_the_one_of_before():
    assert ec.alive_body(TASK, 1, 0, 0) == ec.alive_body(TASK, 1)
    assert "SPENT" not in ec.alive_body(TASK, 1)
    with pytest.raises(ValueError):
        ec.alive_body(TASK, 1, 7, 0)


# --- publish_exam and the manual -----------------------------------------------

def test_publish_exam_prints_the_kind_next_to_the_unchanged_code(tmp_path, monkeypatch, capsys):
    from pilot.orchestrator import request_lifecycle as rl
    monkeypatch.setattr(rl, "request_for_task", lambda *a, **k: "req-9")
    monkeypatch.setattr(rl, "require_open", lambda *a, **k: None)
    script = tmp_path / "exam.py"
    script.write_text('getattr(object, "x")\nfail("A")\n')
    monkeypatch.setattr(sys, "argv", [
        "publish_exam.py", "--task", TASK, "--request", "req-9", "--script", str(script), "--family", "f",
        "--version", "v1", "--worktree", str(tmp_path), "--reference", str(tmp_path), "--mutants",
        str(tmp_path), "--derived-from", "x", "--trace", str(tmp_path / "t.json")])
    assert pe.main() == 1
    out = capsys.readouterr()
    assert out.out.strip() == "EXAM_V2_LINT_DYNAMIC_CODE"
    assert "EXAM_ROUND:PREFLIGHT:EXAM_V2_LINT_DYNAMIC_CODE" in out.err.splitlines()


@pytest.mark.parametrize("where,phase", [
    ("lint_overlay_scope", "PREFLIGHT"), ("environment_doctor", "ENVIRONMENT"),
    ("visible_preflight", "EXECUTION"), ("exercise_v2", "EXECUTION"), ("time_budget", "EXECUTION")])
def test_phase_of_a_rejection_is_how_far_it_went(tmp_path, monkeypatch, where, phase):
    """A run of the exam counted as a previous control would get 6 tries, not 3."""
    def refuse(*args, **kwargs):
        raise pe.ExamBlocked("EXAM_TEST")
    for name in ("worker_load", "check_trace", "check_trace_lot", "check_derivation", "check_api_contract",
                 "check_rule_coverage", "lint_overlay_scope", "environment_doctor", "prepare_lot_cache",
                 "lint_api_simulation", "screen_note", "time_budget"):
        monkeypatch.setattr(pe, name, lambda *a, **k: None)
    monkeypatch.setattr(pe, "exam_signal", lambda *a, **k: {"64": "REQ-SBX-R-ONE"})
    monkeypatch.setattr(pe, "_new_exam", lambda *a: False)
    monkeypatch.setattr(pe, "visible_preflight", lambda *a, **k: 1.0)
    monkeypatch.setattr(pe, "exercise_v2", lambda *a, **k: {"results": {}, "reference_seconds": 1.0})
    monkeypatch.setattr(pe, where, refuse)
    (tmp_path / "exam.py").write_text('fail("A")\n')
    (tmp_path / "trace.json").write_text('{"A": "rule:SBX-R-ONE"}')
    (tmp_path / "mutants").mkdir()
    a = SimpleNamespace(script=tmp_path / "exam.py", trace=tmp_path / "trace.json", mutants=tmp_path / "mutants",
                        timeout=300, max_output=8000, name="holdout", family="f", version="v1", request="req-9",
                        task=TASK, worktree=tmp_path, reference=tmp_path, python=sys.executable)
    with pytest.raises(pe.ExamBlocked, match="EXAM_TEST"):
        pe.rehearse(tmp_path, a, True)
    assert a.phase == phase


def test_manual_carries_the_limits_and_the_common_start():
    text = (HERE / "EXAMINADOR_AUTOMATICO.md").read_text("utf-8")
    for kind, limit in er.LIMITS.items():
        row = next(line for line in text.splitlines() if line.startswith(f"| `{kind}` |"))
        assert row.rstrip("| ").endswith(str(limit))
    for word in ("lf_start_screen()", "exam_rounds.py", "EXAM_NOTE:SIN_ARRANQUE_COMUN", "--task <task>",
                 "`LATER`", "copia limpia, sin dependencias", "publicar un examen no la borra"):
        assert word in text
