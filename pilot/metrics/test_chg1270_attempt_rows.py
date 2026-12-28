"""CHG-1270 (P6 del Harness): filas M1 por intento, sin red ni token."""
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_SPEC = importlib.util.spec_from_file_location("lf_attempt_rows_test", HERE / "attempt_rows.py")
ar = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ar)

T0 = datetime(2026, 12, 22, 7, 0, tzinfo=timezone.utc)
NOW = T0 + timedelta(hours=30)
SANDBOX = {"id": "sandbox", "repo": "paulozterra/lf-programming-sandbox", "mode": "in_repo"}


def ev(task, stage, pr, start_min, end_min=None, outcome="integrado"):
    return {"task": task, "stage": stage, "pr": pr, "start": T0 + timedelta(minutes=start_min),
            "end": None if end_min is None else T0 + timedelta(minutes=end_min), "outcome": outcome}


EVENTS = [
    ev("(pedido)", "Evidencia", 1590, 0, 8, "cerrado"),
    ev("(pedido)", "Evidencia", 1591, 8, 60, "cerrado"),
    ev("(pedido)", "Evidencia", 1613, 120, 131),
    ev("req1571data1", "Pedido de examen", 1579, 1, None, "issue"),
    ev("req1571data1", "Examinador reserva", 1579, 2, None, "comentario"),
    ev("req1571data1", "Examinador reserva", 1579, 3, None, "comentario"),
    ev("req1571data1", "Examinador publica", 1579, 9, None, "comentario"),
    ev("req1571data1", "Registro CP3.6", 1584, 30, None, "abierto"),
]


def rows():
    return ar.project("req-999999", EVENTS, SANDBOX, NOW)


def test_one_row_per_attempt_only():
    r = rows()
    # PRs and examiner reservations; the exam issue and the publish comment are not attempts.
    assert [x["source"]["number"] for x in r] == [1590, 1579, 1579, 1591, 1584, 1613]
    assert {x["step_id"] for x in r} == {"Evidencia", "Examinador reserva", "Registro CP3.6"}


def test_attempt_numbers_and_repeats():
    ev_rows = [x for x in rows() if x["step_id"] == "Evidencia"]
    assert [x["attempt_no"] for x in ev_rows] == [1, 2, 3]
    assert ev_rows[0]["effect_repeat_of_attempt_id"] is None
    assert ev_rows[1]["effect_repeat_of_attempt_id"] == ev_rows[0]["attempt_id"]
    assert ev_rows[2]["effect_repeat_of_attempt_id"] == ev_rows[1]["attempt_id"]
    assert ev_rows[1]["wall_ms_since_previous_attempt"] == 8 * 60000
    assert ev_rows[0]["wall_ms_since_previous_attempt"] is None
    assert len({x["attempt_id"] for x in rows()}) == len(rows())


def test_outcomes_and_wall_time():
    by = {(x["source"]["number"], x["attempt_no"]): x for x in rows()}
    assert by[(1590, 1)]["outcome"] == "CLOSED_UNMERGED" and by[(1590, 1)]["wall_ms"] == 8 * 60000
    assert by[(1613, 3)]["outcome"] == "MERGED" and by[(1613, 3)]["ended_at"] == "2026-12-22T09:11:00Z"
    open_row = by[(1584, 1)]
    assert open_row["outcome"] == "OPEN" and open_row["ended_at"] is None
    assert open_row["wall_ms"] == (30 * 60 - 30) * 60000  # measured until "now"
    reservation = by[(1579, 2)]
    assert reservation["outcome"] == "RESERVED" and reservation["wall_ms"] is None
    assert reservation["source"]["kind"] == "issue_comment"


def test_tokens_never_estimated():
    for x in rows():
        for column in ar.UNREPORTED:
            assert x[column] is None
        for column in ar.UNMEASURED:
            assert x[column] is None
        assert x["tokens_source"] == "NOT_REPORTED"
        assert x["tokens_reason"] == "NATIVE_COST_RECEIPT_TOKENS_NOT_REPORTED"
        assert x["unmeasured_source"] == "NOT_MEASURED"
        assert x["telemetry_source"] == "GITHUB_OBSERVED"


def test_rows_carry_destination_and_no_free_text():
    allowed = {"attempt_id", "execution_id", "destination", "task", "step_id", "attempt_no", "source",
               "outcome", "step_observed_at", "ended_at", "wall_ms", "wall_ms_since_previous_attempt",
               "effect_repeat_of_attempt_id", "tokens_source", "tokens_reason", "unmeasured_source",
               "telemetry_source", *ar.UNREPORTED, *ar.UNMEASURED}
    for x in rows():
        assert set(x) == allowed
        assert x["destination"] == SANDBOX and x["execution_id"] == "req-999999"


def test_summary_counts():
    s = ar.summarize(rows())
    assert s["attempts"] == 6 and s["repeats"] == 3 and s["rows_with_tokens"] == 0
    assert s["steps"]["Evidencia"] == {"attempts": 3, "repeats": 2, "closed_unmerged": 2,
                                       "open": 0, "wall_ms": (8 + 52 + 11) * 60000}
    assert s["steps"]["Examinador reserva"]["repeats"] == 1


def test_build_uses_real_destination_and_markdown():
    doc = ar.build("req-999999", now=NOW, collect=lambda request: (None, EVENTS))
    assert doc["schema_version"] == "LF_ROUTE_M1_ATTEMPT_ROWS_V1"
    assert doc["destination"]["id"] == "sandbox" and doc["destination"]["mode"] == "in_repo"
    assert doc["measured_at"] == "2026-12-23T13:00:00Z"
    json.dumps(doc)  # serializable
    md = ar.markdown(doc)
    assert "| Evidencia | 3 | 2 | 2 | 0 | 1h11 |" in md
    assert "filas con tokens: 0 (tokens: NOT_REPORTED)" in md


def test_incoherent_destination_fails_closed(tmp_path):
    for rel in ("pilot/config/destinations.py", "pilot/config/destinations.json",
                "pilot/config/route_identity.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes((ROOT / rel).read_bytes())
    run = tmp_path / "pilot/runs/req-999999"
    run.mkdir(parents=True)
    (run / "destination.json").write_text('{"schema_version": "x"}', encoding="utf-8")
    with pytest.raises(Exception, match="REGISTRO_DESTINO_INCOHERENTE"):
        ar.build("req-999999", now=NOW, root=tmp_path, collect=lambda request: (None, EVENTS))
