"""CHG-1245: the visible suite has its own cap, says when it is full, T7 warns
before the exam, and a text that comes late is waited for. No network."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for extra in (HERE, ROOT / "pilot/worker_v08", ROOT / "vendor/programming-agent/src", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
from pilot.orchestrator import context_fit_notice as notice  # noqa: E402
from pilot.orchestrator import exam_rounds as er  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402
from pilot.orchestrator import t7_entry  # noqa: E402
from pilot.orchestrator import visible_suite_room as room  # noqa: E402
from pilot.worker_v08 import playwright_gate as gate  # noqa: E402

SUITE = "frontend/visible-tests"


def _suite(root: Path, **files: int) -> Path:
    folder = root / SUITE
    folder.mkdir(parents=True, exist_ok=True)
    for name, n in files.items():
        (folder / f"{name}.json").write_text(json.dumps({"cases": [
            {"id": f"{name}-{i}", "path": "/x", "selector": "h1", "text": "a"} for i in range(n)]}), "utf-8")
    return root


# --- the caps -----------------------------------------------------------------

def test_the_folder_has_its_own_cap_and_each_file_keeps_300(tmp_path):
    assert (gate.MAX_CASES, gate.MAX_SUITE_CASES, gate.SUITE_BUDGET_SECONDS) == (300, 450, 300)
    assert len(gate.load_suite(_suite(tmp_path / "a", a=300, b=150), SUITE)) == 450
    with pytest.raises(gate.BrowserBlocked, match="^BROWSER_SUITE_TOO_MANY_CASES:451:450$"):
        gate.load_suite(_suite(tmp_path / "b", a=300, b=151), SUITE)
    with pytest.raises(gate.BrowserBlocked, match="^BROWSER_SUITE_TOO_MANY_CASES:301:300$"):
        gate.load_suite(_suite(tmp_path / "c", a=301), SUITE)


def test_todays_suite_fits():
    assert 0 < len(gate.load_suite(ROOT, SUITE)) <= gate.MAX_SUITE_CASES


# --- the cause ----------------------------------------------------------------

def test_the_exam_says_that_the_suite_is_full(tmp_path):
    out = tmp_path / "out"
    out.write_bytes(b"algo\nBROWSER_SUITE_TOO_MANY_CASES:451:450\n")
    with out.open("rb") as handle:
        cause = pe._start_cause(handle)
    code = "EXAM_REFERENCE_FAILS_VISIBLE:frontend-visible-suite:" + cause
    assert er.public_code(code) == code
    assert er.kind(code, er.EXECUTION) == er.EXECUTION      # not the machine's
    assert "451" in er.explain(code) and "450" in er.explain(code)


@pytest.mark.parametrize("last", ["BROWSER_SUITE_TOO_MANY_CASES", "BROWSER_SUITE_TOO_MANY_CASES:1:2:secreto",
                                  "BROWSER_ASSERTION_FAILED:c-1", "xBROWSER_SUITE_TOO_MANY_CASES:1:2"])
def test_any_other_last_word_stays_private(tmp_path, last):
    out = tmp_path / "out"
    out.write_text(last + "\n", "utf-8")
    with out.open("rb") as handle:
        assert pe._start_cause(handle) is None


# --- the notice at planning ---------------------------------------------------

def _lots(*sizes, area="FRONTEND"):
    return {"lots": [{"id": f"SOL-K{i}", "area": area, "lot_kind": "CHARACTERIZATION",
                      "characterized_requirement_ids": [f"R{n}" for n in range(size)]}
                     for i, size in enumerate(sizes)] + [{"id": "SOL-001", "area": "FRONTEND"}]}


def test_rows_add_up_the_lots_of_the_plan(tmp_path):
    root = _suite(tmp_path, a=300, b=130)
    rows = room.rows(root, _lots(13, 8))
    assert [(r["cases"], r["fits"]) for r in rows] == [(443, True), (451, False)]
    assert room.line(rows[0]) == "T7_VISIBLE_SUITE:SOL-K0:443/450:CABE"
    assert room.line(rows[1]) == "T7_VISIBLE_SUITE:SOL-K1:451/450:SUITE_VISIBLE_SIN_LUGAR"
    assert [r["lot_id"] for r in room.notice_rows(rows)] == ["SOL-K1"]


def test_a_plan_without_a_frontend_characterization_reads_nothing(tmp_path):
    assert room.rows(tmp_path / "absent", _lots()) == []
    assert room.rows(tmp_path / "absent", _lots(5, area="BACKEND")) == []


def _t7(tmp_path, monkeypatch, root, lots):
    from pilot.orchestrator import context_fit
    monkeypatch.setenv(notice.REPORT_DIR_ENV, str(tmp_path / "reports"))
    monkeypatch.setattr(context_fit, "effective_mode", lambda *a: context_fit.SHADOW)
    monkeypatch.setattr(context_fit, "t7_rows", lambda *a: {})
    chain = {"bindings": [{"lot_id": "SOL-K0", "task_name": "req77frontend1"}]}
    assert t7_entry._context_fit(root, "req-77", lots, chain, halt={"base_sha": "a" * 40}) == (lots, chain)
    return tmp_path / "reports/req-77.json"


def test_t7_reports_the_lot_by_its_task_and_goes_on(tmp_path, monkeypatch, capsys):
    report = _t7(tmp_path, monkeypatch, _suite(tmp_path / "r", a=300, b=145), _lots(13))
    text = notice.body(json.loads(report.read_text("utf-8")))
    assert "- `req77frontend1` (FRONTEND): `SUITE_VISIBLE_SIN_LUGAR:458_de_450`" in text
    assert "No detiene el pedido" in text
    assert "T7_VISIBLE_SUITE:SOL-K0:458/450:SUITE_VISIBLE_SIN_LUGAR" in capsys.readouterr().err


def test_t7_writes_no_notice_when_it_fits(tmp_path, monkeypatch, capsys):
    assert not _t7(tmp_path, monkeypatch, _suite(tmp_path / "r", a=291), _lots(13)).exists()
    assert "T7_VISIBLE_SUITE:SOL-K0:304/450:CABE" in capsys.readouterr().err


def test_an_unreadable_suite_is_one_line_and_t7_goes_on(tmp_path, monkeypatch, capsys):
    root = _suite(tmp_path / "r", a=1)
    (root / SUITE / "bad.json").write_text("{", "utf-8")
    assert not _t7(tmp_path, monkeypatch, root, _lots(1)).exists()
    assert "T7_VISIBLE_SUITE:UNAVAILABLE:" in capsys.readouterr().err


# --- the text that comes late ---------------------------------------------------

class _Item:
    """Says "Validando" for ``late`` reads, then the case's text."""
    def __init__(self, late, final="Listo"):
        self.reads, self.late, self.final = 0, late, final

    def inner_text(self, timeout=None):
        self.reads += 1
        return "Validando" if self.reads <= self.late else self.final


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(gate, "TEXT_WAIT_SECONDS", 0.3)
    monkeypatch.setitem(gate._TEXT_WAIT, "left", 30.0)


def test_a_late_text_is_waited_for(quick):
    assert gate._wait_text({"text": "Listo"}, _Item(3)) is True


def test_a_text_already_there_costs_one_read(quick):
    item = _Item(0)
    assert gate._wait_text({"text": "Listo"}, item) is False and item.reads == 1
    assert gate._TEXT_WAIT["left"] == 30.0


def test_a_text_that_never_comes_ends_and_is_charged_to_the_suite(quick):
    assert gate._wait_text({"text": "Listo"}, _Item(0, "Otro")) is False
    assert 29.0 < gate._TEXT_WAIT["left"] < 29.8


def test_a_spent_suite_wait_reads_once(quick, monkeypatch):
    monkeypatch.setitem(gate._TEXT_WAIT, "left", 0.0)
    item = _Item(5)
    assert gate._wait_text({"text": "Listo"}, item) is False and item.reads == 1


def test_mutations_never_wait(monkeypatch):
    """The wait lives only in a case's first measurement."""
    import inspect
    assert "_wait_text(" in inspect.getsource(gate.case_mismatches)
    for name in ("_loaded_mismatches", "_assert_loaded", "_mutation_verdict"):
        assert "_wait_text(" not in inspect.getsource(getattr(gate, name))
