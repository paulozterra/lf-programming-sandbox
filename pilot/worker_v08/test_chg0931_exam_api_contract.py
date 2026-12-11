"""CHG-0931: an exam must keep the contract of its request.

Synthetic only (rule 4): a synthetic contract written here, toy exams, a
synthetic request. No exam, reference, oracle or holdout of the repository is
read or decrypted.
"""
from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import exam_api_contract as api  # noqa: E402
import exam_derivation as ed  # noqa: E402
import exam_rehearsal  # noqa: E402
import native_exam_control as c  # noqa: E402
from pilot.orchestrator import exam_convention_v2 as v2  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402

CONTRACT_REF = "contracts/sbx-syn.openapi.yaml"
CONTRACT = """openapi: 3.0.3
info:
  title: SBX-SYN
  version: "1"
paths:
  /api/syn/items/{id}:
    get:
      responses:
        "200":
          description: ok
          content:
            application/json:
              schema:
                $ref: "#/components/schemas/Item"
        "404":
          description: missing
          content:
            application/json:
              schema:
                $ref: "#/components/schemas/Error"
  /api/syn/items:
    delete:
      responses:
        "204":
          description: gone
components:
  schemas:
    Item:
      type: object
      additionalProperties: false
      required: [id, code]
      properties:
        id:
          type: integer
        code:
          type: string
          pattern: "^SYN-[0-9]{4}$"
        label:
          type: string
          maxLength: 20
    Error:
      type: object
      additionalProperties: false
      required: [error_code]
      properties:
        error_code:
          type: string
          enum: [SYN-E-NOT-FOUND]
"""
GOOD = {"id": 7, "code": "SYN-0007"}
OP = "GET /api/syn/items/{id}"


def _contract(root: Path) -> Path:
    path = root / CONTRACT_REF
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CONTRACT, "utf-8")
    return path


def _spec(tmp_path):
    return api.load_contract(_contract(tmp_path))


def _exam(entries: dict, rest: str = 'fail("SYN_CASE_ONE")\n') -> str:
    return "LF_API_RESPONSES = " + repr(entries) + "\n" + rest


# ------------------------------------------------------ declared responses

def test_the_declaration_is_one_module_level_literal():
    assert api.declared_responses('fail("A")\n') is None
    entries = {"item_ok": {"operation": OP, "status": 200, "body": GOOD}}
    assert api.declared_responses(_exam(entries)) == entries
    for script in (
            "LF_API_RESPONSES = dict(a=1)\n",                                    # not a literal
            _exam(entries) + "LF_API_RESPONSES['item_ok']['status'] = 404\n",   # touched again
            _exam(entries) + "LF_API_RESPONSES = {}\n",                          # assigned twice
            "def f():\n    LF_API_RESPONSES = {}\n",                             # not module level
            _exam({"item_ok": {"operation": "FETCH /x", "status": 200}}),        # bad operation
            _exam({"item_ok": {"operation": OP, "status": 99}}),                 # bad status
            _exam({"item_ok": {"operation": OP, "status": 200, "extra": 1}}),    # unknown key
            _exam({"item_ok": {"operation": OP, "status": 200, "body": (1, 2)}})):  # not JSON
        with pytest.raises(api.ApiContractError, match=api.NOT_LITERAL):
            api.declared_responses(script)


@pytest.mark.parametrize("script", [
    'page.route("**/api/syn/items/*", lambda route: route.fulfill(status=200, json={}))\n',
    "import http.server\n",
    "from http import server\n",
    "import socketserver\n",
    'context.route_from_har("x.har")\n',
    'lf_popen(["python3", "-m", "http.server"])\n',
    'lf_api_route(page, "item_ok")\n',                     # helper without a declaration
    "def lf_api_route(target, name):\n    pass\n",          # helper redefined
])
def test_v3_lint_rejects_any_other_way_to_simulate_a_response(script):
    with pytest.raises(api.ApiContractError, match=api.UNDECLARED):
        api.lint_api(script)


def test_v3_lint_accepts_the_declared_helper_and_plain_exams():
    api.lint_api(_exam({"item_ok": {"operation": OP, "status": 200, "body": GOOD}},
                       'lf_api_route(page, "item_ok")\nfail("SYN_CASE_ONE")\n'))
    api.lint_api('import urllib.request\nfail("SYN_CASE_ONE")\n')


# An exam that writes a test file simulating the API inside a text and runs it
# apart: the simulation is text, not a call, and is rejected too.
WRITES_A_SIMULATION = '''import subprocess
from pathlib import Path
Path("syn_case.py").write_text("""
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    page = p.chromium.launch().new_page()
    page.route("**/api/syn/items/*", lambda route: route.fulfill(status=200, json={"id": 7}))
    page.goto("http://127.0.0.1:3000/")
""")
if subprocess.run(["lf-python", "syn_case.py"]).returncode != 0:
    fail("SYN_CASE_ONE the page does not show the item")
'''


@pytest.mark.parametrize("script", [
    WRITES_A_SIMULATION,
    'TEXT = "page.route(\'**/x\', handle)"\n',                            # .route( in a text
    'Path("t.py").write_bytes(b"r.fulfill(status=200)")\n',                 # bytes
    'Path("t.py").write_text(f"ctx.route_from_har({name!r})")\n',           # f-string part
    "TEXT = 'context.route_from_har'\n",
])
def test_v3_lint_rejects_a_simulation_written_as_text(script):
    with pytest.raises(api.ApiContractError, match=api.UNDECLARED):
        api.lint_api(script)


def test_v3_lint_text_rule_leaves_the_helper_call_alone():
    entries = {"item_ok": {"operation": OP, "status": 200, "body": GOOD}}
    api.lint_api(_exam(entries, 'lf_api_route(page, "item_ok")\n'
                                'fail("SYN_CASE_ONE lf_api_route(page, item_ok) served nothing")\n'))
    api.lint_api('fail("SYN_CASE_ONE the route /api/syn/items is not fulfilled")\n')


def test_publish_lints_new_exams_only(tmp_path):
    """publish_exam: the v3 lint (code and text) for a new v2 exam; an exam
    already published (--add-reference) and a legacy one are not linted."""
    with pytest.raises(pe.ExamBlocked, match=api.UNDECLARED):
        pe.lint_api_simulation(_publish_args(tmp_path, WRITES_A_SIMULATION),
                               WRITES_A_SIMULATION, True)
    pe.lint_api_simulation(_publish_args(tmp_path, WRITES_A_SIMULATION, add_reference=True),
                           WRITES_A_SIMULATION, True)
    pe.lint_api_simulation(_publish_args(tmp_path, WRITES_A_SIMULATION), WRITES_A_SIMULATION, False)


# -------------------------------------------------------- the validator

def test_a_conforming_response_passes(tmp_path):
    spec = _spec(tmp_path)
    entries = {"item_ok": {"operation": OP, "status": 200, "body": dict(GOOD, label="uno")},
               "missing": {"operation": OP, "status": 404, "body": {"error_code": "SYN-E-NOT-FOUND"}},
               "gone": {"operation": "DELETE /api/syn/items", "status": 204}}
    assert api.check_declared(spec, entries) == []


@pytest.mark.parametrize("body", [
    {"id": 7},                                      # a required field is missing
    dict(GOOD, unexpected=True),                    # additionalProperties: false
    {"id": 7, "code": "SYN-7"},                     # outside the pattern
    {"id": "7", "code": "SYN-0007"},                # wrong type
    dict(GOOD, label="x" * 21),                     # maxLength
])
def test_a_response_outside_the_schema_fails(tmp_path, body):
    found = api.check_declared(_spec(tmp_path), {"r": {"operation": OP, "status": 200, "body": body}})
    assert found == [{"method": "GET", "path": "/api/syn/items/{id}", "status": 200,
                      "motive": api.CUERPO_FUERA_DE_ESQUEMA}]


def test_unknown_operation_status_and_missing_body(tmp_path):
    spec = _spec(tmp_path)
    assert api.check_declared(spec, {"r": {"operation": "POST /api/syn/items/{id}", "status": 200,
                                           "body": GOOD}})[0]["motive"] == api.OPERACION_INEXISTENTE
    assert api.check_declared(spec, {"r": {"operation": OP, "status": 500, "body": GOOD}})[0][
        "motive"] == api.STATUS_INEXISTENTE
    assert api.check_declared(spec, {"r": {"operation": OP, "status": 200}})[0][
        "motive"] == api.CUERPO_FUERA_DE_ESQUEMA
    assert api.check_declared(spec, {"r": {"operation": "DELETE /api/syn/items", "status": 204,
                                           "body": GOOD}})[0]["motive"] == api.CUERPO_FUERA_DE_ESQUEMA


def test_the_tool_runs_isolated_and_reports_the_detail_for_publish(tmp_path):
    contract = _contract(tmp_path)
    script = tmp_path / "exam.py"
    script.write_text(_exam({"r": {"operation": OP, "status": 200, "body": {"id": 7}}}), "utf-8")
    result = api.run_tool(sys.executable, ["responses", "--script", str(script), "--contract",
                                           str(contract), "--mode", "new"])
    assert result["outcome"] == api.CONTRADICE
    assert result["findings"][0]["motive"] == api.CUERPO_FUERA_DE_ESQUEMA


# ---------------------------------------------------- published exams (T40)

def test_static_reading_of_a_published_exam(tmp_path):
    spec = _spec(tmp_path)
    literal = ('BODY = {"id": 7}\n'
               'def handle(route):\n'
               '    if route.request.method == "GET":\n'
               '        route.fulfill(status=200, json=BODY)\n'
               'page.route("**/api/syn/items/*", handle)\n')
    state, rows = api.extract_published(literal)
    assert state == "EXTRAIDA" and api.check_extracted(spec, rows)[0]["motive"] == api.CUERPO_FUERA_DE_ESQUEMA
    fixed = literal.replace('BODY = {"id": 7}', 'BODY = {"id": 7, "code": "SYN-0007"}')
    assert api.check_extracted(spec, api.extract_published(fixed)[1]) == []
    dumped = ('import json\npage.route("**/api/syn/items/*", lambda route: route.fulfill('
              'status=404, body=json.dumps({"error_code": "OTHER"})))\n')
    assert api.check_extracted(spec, api.extract_published(dumped)[1])[0]["motive"] == \
        api.CUERPO_FUERA_DE_ESQUEMA
    dynamic = 'page.route("**/x", lambda route: route.fulfill(status=200, json=make()))\n'
    assert api.extract_published(dynamic) == (api.NO_EXTRAIBLE, [])
    assert api.extract_published('fail("A")\n') == (api.SIN_SIMULACION, [])
    assert api.extract_published("import http.server\n")[0] == api.NO_EXTRAIBLE


def test_a_published_exam_simulating_as_text_is_not_extractable():
    """A v3 exam already published that writes its simulation as text in a
    file run apart does simulate: the T40 notes NO_EXTRAIBLE, never
    SIN_SIMULACION. It is only read, never linted (--add-reference)."""
    assert api.extract_published(WRITES_A_SIMULATION) == (api.NO_EXTRAIBLE, [])
    assert api.extract_published('TEXT = "ctx.route_from_har(\'x.har\')"\nfail("A")\n') == \
        (api.NO_EXTRAIBLE, [])
    assert api.extract_published('fail("A the route /api/syn/items is not fulfilled")\n') == \
        (api.SIN_SIMULACION, [])


# ------------------------------------------------- preamble (convention v3)

def test_wrap_is_unchanged_for_an_exam_without_declaration():
    script = 'fail("SYN_CASE_ONE")\n'
    expected = v2.PREAMBLE.format(exit_map=json.dumps(v2.exit_map(script), sort_keys=True),
                                  body=repr(script), signal_sha256="0" * 64)
    assert v2.wrap(script) == expected
    assert "lf_api_route" not in v2.wrap(script)


def test_the_helper_serves_exactly_the_declared_response(tmp_path):
    entries = {"item_ok": {"operation": OP, "status": 200, "body": GOOD},
               "gone": {"operation": "DELETE /api/syn/items", "status": 204}}
    body = _exam(entries, '''
class Route:
    def __init__(self, url, method):
        self.request = type("R", (), {"url": url, "method": method})()
        self.done = None
    def fulfill(self, **kw):
        self.done = ("fulfill", kw)
    def fallback(self):
        self.done = ("fallback", None)
class Target:
    def __init__(self):
        self.routes = []
    def route(self, match, handler):
        self.routes.append((match, handler))
import json
page = Target()
lf_api_route(page, "item_ok")
lf_api_route(page, "gone")
(match, handler), (match2, handler2) = page.routes
if not match("http://127.0.0.1:8080/api/syn/items/42?x=1") or match("http://127.0.0.1:8080/api/syn/items"):
    fail("SYN_MATCH")
if not match2("http://127.0.0.1:3000/base/api/syn/items"):
    fail("SYN_MATCH")
get = Route("http://127.0.0.1:8080/api/syn/items/42", "GET")
handler(get)
if get.done[0] != "fulfill" or get.done[1]["status"] != 200 or json.loads(get.done[1]["body"]) != {"id": 7, "code": "SYN-0007"}:
    fail("SYN_BODY")
post = Route("http://127.0.0.1:8080/api/syn/items/42", "POST")
handler(post)
if post.done[0] != "fallback":
    fail("SYN_METHOD")
gone = Route("http://127.0.0.1:8080/api/syn/items", "DELETE")
handler2(gone)
if gone.done[1] != {"status": 204, "body": ""}:
    fail("SYN_EMPTY")
''')
    wrapped = v2.wrap(body)
    assert '"lf_api_route": lf_api_route' in wrapped and wrapped.count("_LF_API = ") == 1
    exam = tmp_path / "wrapped.py"
    exam.write_text(wrapped, "utf-8")
    done = subprocess.run([sys.executable, str(exam)], cwd=tmp_path, capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr
    assert v2.oracle_signal_digest({"commands": [{"argv": ["lf-python", "-I", "-c", wrapped]}]}) is None
    assert api.wrapped_body({"commands": [{"argv": ["lf-python", "-I", "-c", wrapped]}]}) == body


# ---------------------------------------------- derivation: citations, SOLO_REGLA

def _validate(tmp_path, case: dict, *, frontend: bool, kind: str = "rule") -> list[str]:
    _contract(tmp_path)
    context = api.contract_resolvers(sys.executable, [tmp_path], {"SYN_CASE_ONE": case}, tmp_path)
    return ed.validate({"SYN_CASE_ONE": case}, {"SYN_CASE_ONE": kind}, contract=None,
                       resolve=lambda contract, path: None, rule_codes={"SBX-SYN-R-ONE"},
                       lot_rules={"REQ-SBX-SYN-R-ONE"}, request="req-990031",
                       public_path=lambda value: (tmp_path / value).is_file(), gaps=[],
                       check_solo_regla=frontend, **context)


SCHEMA_PTR = "contract:" + CONTRACT_REF + "#/components/schemas/Item/properties/code"


def test_a_frontend_case_citing_only_the_rule_is_not_derivable(tmp_path):
    rule_only = {"derived_from": ["rule:SBX-SYN-R-ONE"], "expects": {}}
    assert _validate(tmp_path, rule_only, frontend=True) == [
        "EXAM_CASE_UNDERIVABLE:SYN_CASE_ONE:SOLO_REGLA"]
    assert _validate(tmp_path, rule_only, frontend=False) == []          # BACKEND/DATA unchanged
    env = {"derived_from": ["env:build"], "expects": {}}
    assert _validate(tmp_path, env, frontend=True, kind="env") == []


def test_a_case_citing_the_contract_passes(tmp_path):
    cited = {"derived_from": [SCHEMA_PTR, "rule:SBX-SYN-R-ONE"], "expects": {SCHEMA_PTR: "SYN-1234"}}
    assert _validate(tmp_path, cited, frontend=True) == []
    leaf = "contract:" + CONTRACT_REF + "#/components/schemas/Item/properties/label/maxLength"
    assert _validate(tmp_path, {"derived_from": [leaf], "expects": {leaf: 20}}, frontend=True) == []
    plain = {"derived_from": ["contract:" + CONTRACT_REF], "expects": {}}
    assert _validate(tmp_path, plain, frontend=True) == []                # file only: as before


def test_contract_parts_must_exist_be_exact_and_be_kept(tmp_path):
    section = "contract:" + CONTRACT_REF + "#/paths"
    assert _validate(tmp_path, {"derived_from": [section]}, frontend=True) == [
        "EXAM_CASE_UNDERIVABLE:SYN_CASE_ONE:CITA_NO_EXACTA"]
    missing = "contract:" + CONTRACT_REF + "#/components/schemas/Nope"
    assert _validate(tmp_path, {"derived_from": [missing]}, frontend=True) == [
        "EXAM_CASE_UNDERIVABLE:SYN_CASE_ONE:RUTA_INEXISTENTE"]
    wrong = {"derived_from": [SCHEMA_PTR], "expects": {SCHEMA_PTR: "SYN-12"}}
    assert _validate(tmp_path, wrong, frontend=True) == [
        "EXAM_CASE_CONTRADICTS_CONTRACT:SYN_CASE_ONE:" + SCHEMA_PTR]


# ---------------------------------------------------------- publish_exam

def _publish_args(tmp_path, script: str, **extra):
    _contract(tmp_path)
    exam = tmp_path / "exam.py"
    exam.write_text(script, "utf-8")
    return types.SimpleNamespace(request="req-990031", task="req990031frontend1", worktree=tmp_path,
                                 reference=tmp_path, python=sys.executable, script=exam, **extra)


def test_publish_blocks_a_contradiction_with_the_detail(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "lot_row", lambda root, request, task: {
        "area": "FRONTEND", "contract_context_ref": CONTRACT_REF})
    good = _exam({"item_ok": {"operation": OP, "status": 200, "body": GOOD}})
    pe.check_api_contract(tmp_path, _publish_args(tmp_path, good), good, True)
    bad = _exam({"item_ok": {"operation": OP, "status": 200, "body": {"id": 7, "code": "SYN-7"}}})
    with pytest.raises(pe.ExamBlocked) as blocked:
        pe.check_api_contract(tmp_path, _publish_args(tmp_path, bad), bad, True)
    assert str(blocked.value) == ("EXAM_CASE_CONTRADICTS_CONTRACT:GET:/api/syn/items/{id}:200:"
                                  "CUERPO_FUERA_DE_ESQUEMA")
    # An exam already published (--add-reference) keeps the rules it had.
    pe.check_api_contract(tmp_path, _publish_args(tmp_path, bad, add_reference=True), bad, True)
    pe.check_api_contract(tmp_path, _publish_args(tmp_path, 'fail("A")\n'), 'fail("A")\n', True)


def test_publish_blocks_a_declaration_without_contract(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "lot_row", lambda root, request, task: {"area": "FRONTEND"})
    good = _exam({"item_ok": {"operation": OP, "status": 200, "body": GOOD}})
    with pytest.raises(pe.ExamBlocked, match="EXAM_CONTRACT_UNRESOLVED"):
        pe.check_api_contract(tmp_path, _publish_args(tmp_path, good), good, True)


# ------------------------------------------------------------------- T40

TASK = "req990031frontend1"
SHA = "a" * 64
SECRETS = ("SYN_CASE_ONE", "exit=", "/api/syn", "GET", "DELETE", "200", "404", "item_ok",
           "SYN-0007", "SYN-7", CONTRACT_REF)


def _private(tmp_path, body: str, derivation: dict) -> Path:
    private = tmp_path / "private"
    private.mkdir()
    oracle = {"commands": [{"argv": ["lf-python", "-I", "-c", v2.wrap(body)]}]}
    (private / "holdout.oracle.json").write_text(json.dumps(oracle), "utf-8")
    signal = {key: None for key in derivation}
    (private / "reference.json").write_text(json.dumps({
        "schema_version": c.SCHEMA_V3, "task": TASK, "holdout_sha256": SHA,
        "patch": "--- a/x\n+++ b/x\n", "signal": signal, "derivation": derivation}), "utf-8")
    return private


def _t40(monkeypatch, tmp_path, area="FRONTEND"):
    import pilot.orchestrator.request_lifecycle as lifecycle
    monkeypatch.setattr(lifecycle, "request_for_task", lambda task, root=None, **k: "req-990031")
    monkeypatch.setattr(ed, "lot_for_task", lambda data, request, spec: {
        "area": area, "contract_context_ref": CONTRACT_REF})
    monkeypatch.setattr(exam_rehearsal, "API_PYTHON", sys.executable)
    source = tmp_path / "source"
    _contract(source)
    return source


ROW = {"64": {"kind": "contract", "derived_from": [SCHEMA_PTR], "expects": {}}}


@pytest.mark.parametrize("body, expected", [
    (_exam({"item_ok": {"operation": OP, "status": 200, "body": {"id": 7, "code": "SYN-7"}}}),
     " api=EXAM_CASE_CONTRADICTS_CONTRACT:CUERPO_FUERA_DE_ESQUEMA"),
    (_exam({"item_ok": {"operation": OP, "status": 200, "body": GOOD}}), " api=CONFORME"),
    ('page.route("**/api/syn/items/*", lambda route: route.fulfill(status=200, json={"id": 7}))\n'
     'fail("SYN_CASE_ONE")\n', " api=EXAM_CASE_CONTRADICTS_CONTRACT:CUERPO_FUERA_DE_ESQUEMA"),
    ('page.route("**/api/syn/items/*", lambda route: route.fulfill(status=200, json=make()))\n'
     'fail("SYN_CASE_ONE")\n', " api=NO_EXTRAIBLE"),
    (WRITES_A_SIMULATION, " api=NO_EXTRAIBLE"),                      # simulation written as text
    ('fail("SYN_CASE_ONE")\n', " api=SIN_SIMULACION"),
])
def test_t40_notes_carry_only_a_closed_code(tmp_path, monkeypatch, body, expected):
    source = _t40(monkeypatch, tmp_path)
    private = _private(tmp_path, body, ROW)
    note = exam_rehearsal.contract_notes(tmp_path, TASK, private, SHA, {}, source)
    assert note == expected
    assert not any(secret in note for secret in SECRETS)


def test_t40_notes_solo_regla_for_frontend_only_and_nothing_for_legacy(tmp_path, monkeypatch):
    rule_only = {"64": {"kind": "rule", "derived_from": ["rule:SBX-SYN-R-ONE"], "expects": {}}}
    source = _t40(monkeypatch, tmp_path)
    private = _private(tmp_path, 'fail("SYN_CASE_ONE")\n', rule_only)
    note = exam_rehearsal.contract_notes(tmp_path, TASK, private, SHA, {}, source)
    assert note == " api=SIN_SIMULACION cita=EXAM_CASE_UNDERIVABLE:SOLO_REGLA"
    monkeypatch.setattr(ed, "lot_for_task", lambda data, request, spec: {"area": "BACKEND"})
    assert exam_rehearsal.contract_notes(tmp_path, TASK, private, SHA, {}, source) == " api=SIN_SIMULACION"
    (private / "reference.json").write_text(json.dumps({
        "schema_version": c.SCHEMA_V2, "task": TASK, "holdout_sha256": SHA,
        "patch": "--- a/x\n+++ b/x\n", "signal": {"64": None}}), "utf-8")
    assert exam_rehearsal.contract_notes(tmp_path, TASK, private, SHA, {}, source) == ""


def test_t40_without_the_pinned_runtime_says_so(tmp_path, monkeypatch):
    source = _t40(monkeypatch, tmp_path)
    monkeypatch.setattr(exam_rehearsal, "API_PYTHON", str(tmp_path / "no-python"))
    private = _private(tmp_path, 'fail("SYN_CASE_ONE")\n', ROW)
    assert exam_rehearsal.contract_notes(tmp_path, TASK, private, SHA, {}, source) == \
        " api=EXAM_CONTRACT_VALIDATOR_UNAVAILABLE"


def test_t40_derivation_contradiction_prints_only_the_motive(tmp_path, monkeypatch):
    source = _t40(monkeypatch, tmp_path)
    monkeypatch.setattr(ed, "request_context", lambda *a, **k: {
        "contract": None, "resolve": lambda contract, path: None, "rule_codes": set(), "gaps": []})
    wrong = {"64": {"kind": "contract", "derived_from": [SCHEMA_PTR], "expects": {SCHEMA_PTR: "SYN-12"}}}
    private = _private(tmp_path, 'fail("SYN_CASE_ONE")\n', wrong)
    failure, legacy = exam_rehearsal.derivation_failure(tmp_path, tmp_path, TASK, private, SHA, {}, source, "")
    assert (failure, legacy) == ("EXAM_CASE_CONTRADICTS_CONTRACT:VALOR_DISTINTO", False)
    assert not any(secret in failure for secret in SECRETS)
    right = {"64": {"kind": "contract", "derived_from": [SCHEMA_PTR], "expects": {SCHEMA_PTR: "SYN-1234"}}}
    (private / "reference.json").unlink()
    (private / "holdout.oracle.json").unlink()
    private.rmdir()
    private = _private(tmp_path, 'fail("SYN_CASE_ONE")\n', right)
    assert exam_rehearsal.derivation_failure(tmp_path, tmp_path, TASK, private, SHA, {}, source, "") == \
        (None, False)


def test_t40_rehearsal_output_carries_no_case_route_method_or_status(tmp_path, monkeypatch):
    """The whole rehearse() line, with only the decryption and the Worker run
    replaced (as test_s1_control_receipt does)."""
    import dataclasses
    import holdout_age
    import native_run
    import programming_agent_runner.worker_spec as ws
    import programming_agent_runner.worker_oracle as wo
    from pilot.config.project_config import storage_path

    data = tmp_path / "data"
    data.mkdir()
    _contract(data)
    subprocess.run(["git", "init", "-q", str(data)], check=True)
    subprocess.run(["git", "-C", str(data), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(data), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-qm", "base"], check=True)
    base = subprocess.run(["git", "-C", str(data), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    reg = storage_path("registrations_root", root=data) / f"{TASK}.json"
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text(json.dumps({"holdout_ref": "x"}))

    @dataclasses.dataclass(frozen=True)
    class Spec:
        base_head_sha: str
        max_attempts: int = 1

    _t40(monkeypatch, tmp_path)
    body = _exam({"item_ok": {"operation": OP, "status": 200, "body": {"id": 7, "code": "SYN-7"}}})
    rule_only = {"64": {"kind": "rule", "derived_from": ["rule:SBX-SYN-R-ONE"], "expects": {}}}
    private = _private(tmp_path, body, rule_only)
    monkeypatch.setattr(native_run, "load_registration", lambda d, t: ({}, SHA))
    monkeypatch.setattr(exam_rehearsal, "replacement_registration", lambda *a: None)
    monkeypatch.setattr(ws, "parse_worker_task", lambda raw: Spec(base))
    monkeypatch.setattr(holdout_age, "decrypt_private", lambda *a: None)
    monkeypatch.setattr(holdout_age, "decrypt_reference", lambda *a: True)
    monkeypatch.setattr(c, "load_reference", lambda p, t, s: "patch")
    monkeypatch.setattr(exam_rehearsal, "reference_gate_failure", lambda *a: None)
    monkeypatch.setattr(exam_rehearsal, "derivation_failure", lambda *a: (None, False))
    monkeypatch.setattr(wo, "load_hidden_oracle", lambda path, sha: object())
    monkeypatch.setattr(c, "run_reference", lambda *a, **k: {"status": "FAIL", "reason": "HIDDEN_ORACLE_FAILED"})
    verdict = exam_rehearsal.rehearse(ROOT, data, TASK, private, "age", "k")
    assert verdict == ("REHEARSAL_FAIL:HIDDEN_ORACLE_FAILED"
                       " api=EXAM_CASE_CONTRADICTS_CONTRACT:CUERPO_FUERA_DE_ESQUEMA"
                       " cita=EXAM_CASE_UNDERIVABLE:SOLO_REGLA")
    assert not any(secret in verdict for secret in SECRETS)
