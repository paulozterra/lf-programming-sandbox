"""CHG-1034 (owner, 18/12/2026): the S2 verdict names every failed rule.

An exam that runs independent cases with ``lf_case`` reports, as the last
stderr line, every failure of the run; S2 names all of them, each under the
conditions of the first one, and withholds everything on any doubt. An exam
without cases, a published verdict and the attempt ledger stay as they were.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))

import native_s2_signal as s2  # noqa: E402
import test_s2_signal as base  # noqa: E402
from pilot.orchestrator import exam_convention_v2 as v2  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402
from test_s2_signal import no_real_gh  # noqa: E402,F401  (network isolation, as in S2)

TASK, RUN, ATTEMPT, SHA40 = base.TASK, base.RUN, base.ATTEMPT, base.SHA40

# A synthetic exam with cases. The candidate file "mode" picks what fails.
CASES_EXAM = '''
import pathlib, sys
mode = pathlib.Path("mode").read_text().strip() if pathlib.Path("mode").exists() else "pass"
with open("runs.log", "a") as handle:
    handle.write("run\\n")
if mode == "forge":
    sys.stderr.write("LF_S2_FAILS:64,65,66\\n")   # what a candidate process could print
@lf_case
def case_standard():
    if mode in ("multi", "multi_env", "forge"):
        fail("STD_CHECK")
@lf_case
def case_rule():
    if mode in ("multi", "rule", "multi_env"):
        fail("LOGIN_RULE detalle privado del caso")
@lf_case
def case_environment():
    if mode == "multi_env":
        fail("BUILD_START")
@lf_case
def case_contract():
    if mode == "multi":
        fail("CONTRACT_SHAPE")
@lf_case
def case_exception():
    if mode == "exception":
        raise RuntimeError("boom")
if mode == "after":
    fail("CONTRACT_SHAPE outside any case")
'''
CASES_TRACE = {"LOGIN_RULE": "rule:SBX-R-ONE", "STD_CHECK": "rule:STD-BE-05",
               "CONTRACT_SHAPE": "contract:contracts/sbx.yaml", "BUILD_START": "env:build"}


@pytest.fixture
def cases_exam(monkeypatch):
    """test_s2_signal's helpers (real vendor runner, real native_run.execute)
    with the exam above instead of its sequential one."""
    monkeypatch.setattr(base, "EXAM", CASES_EXAM)
    monkeypatch.setattr(base, "TRACE", CASES_TRACE)


def _run(script, workspace, mode):
    Path(workspace).mkdir(parents=True, exist_ok=True)
    (Path(workspace) / "mode").write_text(mode)
    done = subprocess.run([sys.executable, "-I", "-c", v2.wrap(script)], cwd=workspace,
                          capture_output=True, text=True, timeout=60)
    return done.returncode, done.stderr


# --- the exam convention: lf_case ----------------------------------------------

def test_an_exam_without_cases_keeps_its_oracle_byte_for_byte():
    script = 'import json\nfail("ONLY_RULE")\n'
    assert not v2.uses_cases(script)
    assert v2.wrap(script) == v2.PREAMBLE.format(exit_map='{"ONLY_RULE": 64}', body=repr(script),
                                                 signal_sha256="0" * 64)
    assert v2.wrap(base.EXAM, "1" * 64) == v2.PREAMBLE.format(
        exit_map=json.dumps(v2.exit_map(base.EXAM), sort_keys=True), body=repr(base.EXAM),
        signal_sha256="1" * 64)


@pytest.mark.parametrize("mode,returncode,listed", [
    ("pass", 0, None),
    ("rule", "LOGIN_RULE", ("LOGIN_RULE",)),
    ("multi", "STD_CHECK", ("STD_CHECK", "LOGIN_RULE", "CONTRACT_SHAPE")),
    ("multi_env", "STD_CHECK", ("STD_CHECK", "LOGIN_RULE", "BUILD_START")),
    ("after", "CONTRACT_SHAPE", ("CONTRACT_SHAPE",)),
    ("exception", 1, None),
])
def test_cases_exit_with_the_first_failure_and_list_every_failure_last(tmp_path, mode, returncode,
                                                                       listed):
    codes = v2.exit_map(CASES_EXAM)
    rc, stderr = _run(CASES_EXAM, tmp_path / mode, mode)
    assert rc == (codes[returncode] if isinstance(returncode, str) else returncode)
    expected = None if listed is None else tuple(codes[name] for name in listed)
    assert v2.parse_fails(stderr) == expected
    if expected is not None:
        assert stderr.rstrip("\n").split("\n")[-1] == "LF_S2_FAILS:" + ",".join(map(str, expected))


def test_an_unknown_code_inside_a_case_is_not_determined_for_the_whole_exam(tmp_path):
    script = '@lf_case\ndef first():\n    fail("lower case")\nfail("KNOWN_RULE")\n'
    rc, stderr = _run(script, tmp_path, "x")
    assert rc == 1 and v2.parse_fails(stderr) is None


def test_lf_case_is_reserved_and_only_the_preamble_line_marks_a_cases_oracle():
    with pytest.raises(v2.ConventionBlocked, match="EXAM_V2_LINT_FAIL_REDEFINED"):
        v2.lint("def lf_case(f):\n    return f\nfail('X_RULE')\n")
    cases = pe.build_oracle(v2.wrap(CASES_EXAM), name="h", family="backend", version="v1",
                            timeout=20, max_output=8000)
    text = '_lf_namespace["lf_case"] = lf_case'
    imitation = f'NOTE = {text!r}\nfail("X_RULE")\n'
    plain = pe.build_oracle(v2.wrap(imitation), name="h", family="backend", version="v1",
                            timeout=20, max_output=8000)
    assert v2.oracle_uses_cases(cases) is True
    assert v2.oracle_uses_cases(plain) is False
    assert v2.oracle_uses_cases(b"not json") is False


@pytest.mark.parametrize("text,expected", [
    ("", None), ("FAIL X\n", None),
    ("x\nLF_S2_FAILS:64\n", (64,)), ("LF_S2_FAILS:65,64", (65, 64)),
    ("LF_S2_FAILS:64\nafter\n", v2.FAILS_INVALID),
    ("LF_S2_FAILS:64\nLF_S2_FAILS:64\n", v2.FAILS_INVALID),
    ("FAIL X LF_S2_FAILS:64\nLF_S2_FAILS:64\n", v2.FAILS_INVALID),
    ("LF_S2_FAILS:64,64\n", v2.FAILS_INVALID), ("LF_S2_FAILS:63\n", v2.FAILS_INVALID),
    ("LF_S2_FAILS:126\n", v2.FAILS_INVALID), ("LF_S2_FAILS:064\n", v2.FAILS_INVALID),
    ("LF_S2_FAILS:\n", v2.FAILS_INVALID), ("LF_S2_FAILS:64 \n", v2.FAILS_INVALID),
])
def test_only_one_last_well_formed_list_is_read(text, expected):
    assert v2.parse_fails(text) == expected


def test_publication_checks_each_mutant_list_and_notes_a_new_exam_without_cases():
    raw = pe.build_oracle(v2.wrap(CASES_EXAM), name="h", family="backend", version="v1",
                          timeout=20, max_output=8000)

    def result(rc, stderr):
        return types.SimpleNamespace(status="FAIL" if rc else "PASS", reason="EXIT_NONZERO",
                                     returncode=rc, stderr=stderr)
    good = {"reference": result(0, ""), "m1": result(65, "FAIL X\nLF_S2_FAILS:65,64\n")}
    pe.check_cases_signal(raw, good)
    for broken in ({"m1": result(65, "FAIL X\n")}, {"m1": result(65, "LF_S2_FAILS:64,65\n")},
                   {"reference": result(0, "LF_S2_FAILS:64\n")}):
        with pytest.raises(pe.ExamBlocked, match="EXAM_CASES_SIGNAL_INVALID"):
            pe.check_cases_signal(raw, {**good, **broken})
    sequential = pe.build_oracle(v2.wrap(base.EXAM), name="h", family="backend", version="v1",
                                 timeout=20, max_output=8000)
    pe.check_cases_signal(sequential, {"m1": result(64, "anything")})   # nothing to check
    signal = {"64": "REQ-A", "65": "REQ-B", "66": None}
    assert pe.cases_note(base.EXAM, signal, True) == "EXAM_NOTE:SIN_CASOS"
    assert pe.cases_note(base.EXAM, signal, False) is None              # --add-reference
    assert pe.cases_note(CASES_EXAM, signal, True) is None
    assert pe.cases_note(base.EXAM, {"64": "REQ-A", "65": "REQ-A", "66": None}, True) is None


def test_the_data_canary_runs_its_sections_as_cases():
    script = (ROOT / "pilot/orchestrator/fixtures/exam_canary/data/exam.py").read_text("utf-8")
    v2.lint(script)
    assert v2.uses_cases(script) and script.count("@lf_case") == 6
    preparation = script.index("CANARY_ENV_DB_NOT_WORKER_STATE")
    assert preparation < script.index("@lf_case")


# --- S2.A: the private decision ------------------------------------------------

SIGNAL = {"64": None, "65": "CONTRACT:contracts/sbx.yaml", "66": "REQ-SBX-R-ONE", "67": "STD-BE-05"}


def _others(marker, *, primary="STD-BE-05", returncode=67, cases=True, delivered=None):
    return s2.additional_obligations(
        primary=primary, cases=cases, calls=[(("FAIL", "EXIT_NONZERO", returncode),)],
        fails=None if marker == "absent" else [(marker,)], signal=SIGNAL,
        delivered=delivered or (lambda o: o in base.DELIVERED))


@pytest.mark.parametrize("marker,kwargs,expected", [
    ((67, 66, 65), {}, ("CONTRACT:contracts/sbx.yaml", "REQ-SBX-R-ONE")),
    ((67, 64, 66), {}, ("REQ-SBX-R-ONE",)),                       # env: is skipped
    ((67,), {}, ()),
    (None, {}, ()),                                                # marker lost: first only
    ("absent", {}, ()),
    ((67, 66), {"cases": False}, ()),                              # not an lf_case oracle
    ((67, 66), {"primary": s2.NO_DETERMINADA}, ()),
    (v2.FAILS_INVALID, {}, None),
    ((66, 67), {}, None),                                          # must start with the exit code
    ((67, 99), {}, None),                                          # not in the pinned map
    ((67, 66), {"delivered": lambda o: o != "REQ-SBX-R-ONE"}, None),
])
def test_other_obligations_only_under_the_conditions_of_the_first(marker, kwargs, expected):
    assert _others(marker, **kwargs) == expected


def test_capture_keeps_only_the_parsed_codes_and_the_result_unchanged():
    sentinel = (types.SimpleNamespace(status="FAIL", reason="EXIT_NONZERO", returncode=64,
                                      stdout="secret", stderr="caso privado\nLF_S2_FAILS:64,70\n"),)
    capture = s2.HiddenCapture(lambda workspace, commands: sentinel)
    assert capture(Path("."), ()) is sentinel
    assert capture.calls == [(("FAIL", "EXIT_NONZERO", 64),)]
    assert capture.fails == [((64, 70),)]


@pytest.mark.parametrize("mode,obligation,others", [
    ("multi", "STD-BE-05", ["CONTRACT:contracts/sbx.yaml", "REQ-SBX-R-ONE"]),
    ("multi_env", "STD-BE-05", ["REQ-SBX-R-ONE"]),
    ("rule", "REQ-SBX-R-ONE", None),
    ("forge", s2.NO_DETERMINADA, None),
    ("exception", s2.NO_DETERMINADA, None),
])
def test_worker_writes_every_failed_obligation_and_the_projection_publishes_them(
        tmp_path, monkeypatch, cases_exam, mode, obligation, others):
    passed, private, calls, _ = base._execute(tmp_path, monkeypatch, mode=mode, reference=base._v2)
    assert passed is False and calls["proposal"] == 1
    hidden = s2.read_hidden(private)
    assert hidden["integrity"] == "CLEAN" and hidden["obligation"] == obligation
    assert hidden.get(s2.OTHERS_FIELD) == others
    assert not any(isinstance(v, int) and 64 <= v <= 125 for v in hidden.values())
    value = s2.project(private / "public", private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                       proposal_sha=SHA40, delivered=lambda o: o in base.DELIVERED)
    assert value["obligation"] == obligation and value.get(s2.OTHERS_FIELD) == others
    body = s2.render_verdict(value)
    if others:
        listed = ", ".join(f"`{o}`" for o in [obligation, *others])
        assert f"Obligaciones incumplidas detectadas por el examen oculto: {listed}." in body
        assert "detalle privado" not in body and "LF_S2_FAILS" not in body
    comment = {"id": 7, "user": {"login": s2.TRUSTED}, "body": body}
    assert s2.parse_verdict(comment) == value
    if others:
        # Re-validation: one other obligation no longer delivered withholds all.
        withheld = s2.project(private / "public", private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                              proposal_sha=SHA40,
                              delivered=lambda o: o in base.DELIVERED and o != others[-1])
        assert withheld["obligation"] == s2.NO_DETERMINADA and s2.OTHERS_FIELD not in withheld


def test_a_sequential_exam_verdict_keeps_its_bytes(tmp_path, monkeypatch):
    """Regla 8: without cases nothing changes (same projection, same body)."""
    passed, private, _, _ = base._execute(tmp_path, monkeypatch, mode="rule", reference=base._v2)
    value = s2.project(private / "public", private, task=TASK, run_id=RUN, attempt=ATTEMPT,
                       proposal_sha=SHA40, delivered=lambda o: o in base.DELIVERED)
    assert set(value) == s2.FIELDS and value["obligation"] == "REQ-SBX-R-ONE"
    assert s2.read_hidden(private).keys() == s2.HIDDEN_FIELDS
    assert "Obligación incumplida detectada por el examen oculto: `REQ-SBX-R-ONE`." in \
        s2.render_verdict(value)


# --- S2.B: closed schema of the projection --------------------------------------

def _value(**extra):
    value = {"schema_version": s2.SCHEMA, "task": TASK, "run_id": RUN, "proposal_sha": SHA40,
             "attempt": ATTEMPT, "charged": True, "defect_type": "DEFECTO_PROPUESTA",
             "route_phase": "OCULTO", "control_scope": "WORKER", "control_status": "PASS",
             "obligation": "REQ-SBX-R-ONE", "receipt_sha256": "e" * 64}
    value.update(extra)
    return value


@pytest.mark.parametrize("extra,ok", [
    ({}, True),
    ({"other_obligations": ["REQ-SBX-R-TWO", "STD-BE-05"]}, True),
    ({"other_obligations": ["REQ-SBX-R-TWO"], "author": "CLAUDE_NATIVE"}, True),
    ({"other_obligations": []}, False),
    ({"other_obligations": ["STD-BE-05", "REQ-SBX-R-TWO"]}, False),         # not sorted
    ({"other_obligations": ["REQ-SBX-R-TWO", "REQ-SBX-R-TWO"]}, False),
    ({"other_obligations": ["REQ-SBX-R-ONE"]}, False),                      # the first again
    ({"other_obligations": ["caso 3"]}, False),
    ({"other_obligations": "REQ-SBX-R-TWO"}, False),
    ({"other_obligations": ["REQ-SBX-R-TWO"], "obligation": s2.NO_DETERMINADA}, False),
    ({"other_obligations": ["REQ-SBX-R-TWO"], "obligation": None, "route_phase": "VISIBLE"}, False),
    ({"returncode": 64}, False),
])
def test_projection_schema_admits_the_other_obligations_only_with_an_accredited_first(extra, ok):
    assert (not s2.validate_projection(_value(**extra))) is ok


def test_lot_verdicts_and_published_verdicts_read_the_same():
    """B6: the lot summary reads verdicts through parse_verdict; one with
    other obligations and one without both round-trip."""
    for value in (_value(), _value(other_obligations=["STD-BE-05"])):
        comment = {"id": 3, "user": {"login": s2.TRUSTED}, "body": s2.render_verdict(value)}
        assert s2.parse_verdict(comment) == value
    old = _value()
    assert s2.render_verdict(old).endswith(
        "\nObligación incumplida detectada por el examen oculto: `REQ-SBX-R-ONE`.")


# --- request memory: what a successor's programmer reads ------------------------

def test_request_memory_presents_the_other_obligations_whose_rule_is_unchanged(tmp_path):
    sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
    import test_f43_request_memory as f43
    from pilot.orchestrator import request_memory as rm
    fx = f43.Fixture(tmp_path)

    def two_rules(one, two):
        rows = [{"requirement_id": rid, "rule_code": rid[4:], "outcome": text,
                 "acceptance_checks": [text], "evidence_refs": [],
                 "rules": [{"rule_code": rid[4:], "titulo": "t"}]}
                for rid, text in (("REQ-SBX-ONE", one), ("REQ-SBX-TWO", two))]
        return json.dumps({"schema_version": "LF_LOT_BUSINESS_RULES_V1", "area": "BACKEND",
                           "run": "req-11", "note": "fixture", "requirements": rows},
                          sort_keys=True).encode()
    context = tmp_path / ".lf/worker-context/req11backend1/reglas_negocio.json"
    context.write_bytes(two_rules("uno", "dos"))
    value = {"schema_version": s2.SCHEMA, "task": "req11backend1", "run_id": 9100000001,
             "proposal_sha": f43.SHA1, "attempt": 1, "charged": True,
             "defect_type": "DEFECTO_PROPUESTA", "route_phase": "OCULTO",
             "control_scope": "WORKER", "control_status": "PASS", "obligation": "REQ-SBX-ONE",
             "other_obligations": ["REQ-SBX-TWO"],
             "receipt_sha256": hashlib.sha256(b"x").hexdigest()}
    assert not s2.validate_projection(value)
    comments = [{"id": 102, "user": {"login": "github-actions[bot]"}, "body": s2.render_verdict(value)}]

    def render(rules_raw):
        document = rm.build(tmp_path, "req-11", comments)
        return document, rm.render(document, target_task="req11backend12", original="req11backend1",
                                   target_rules_raw=rules_raw, target_spec=fx.spec(fx.b),
                                   changed=rm.git_changed_since(tmp_path, fx.b))
    document, md = render(two_rules("uno", "dos"))
    entry = document["attempts"][0]
    assert [o["obligation"] for o in entry["other_obligations"]] == ["REQ-SBX-TWO"]
    assert b"- Otras obligaciones publicadas por S2 en el mismo intento: `REQ-SBX-TWO`" in md
    _, md = render(two_rules("uno", "dos cambiada"))
    assert b"- Obligaci\xc3\xb3n publicada por S2: `REQ-SBX-ONE`" in md
    assert b"REQ-SBX-TWO" not in md                        # its rule changed: not presented
    # A verdict without them: the entry keeps exactly the fields it had.
    old = dict(value)
    del old["other_obligations"]
    comments[0]["body"] = s2.render_verdict(old)
    document, _ = render(two_rules("uno", "dos"))
    assert "other_obligations" not in document["attempts"][0]
