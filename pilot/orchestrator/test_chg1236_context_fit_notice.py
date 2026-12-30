"""CHG-1236: T7 says on the request issue which lots it could not register in
its dry run. No network, no exams: GitHub is a list of recorded calls."""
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
from pilot.orchestrator import context_fit as cf  # noqa: E402
from pilot.orchestrator import context_fit_notice as notice  # noqa: E402

SHA = "a" * 40
REPO = "owner/repo"


def _row(task, area, verdict, reason=None, exactness=cf.EXACT):
    row = {"task": task, "lot_id": "SOL-1", "area": area, "verdict": verdict,
           "exactness": exactness, "bytes": None, "max_context_bytes": 200000}
    return {**row, "reason": reason} if reason else row


@pytest.fixture
def reports(tmp_path, monkeypatch):
    folder = tmp_path / "reports"
    monkeypatch.setenv(notice.REPORT_DIR_ENV, str(folder))
    return folder


@pytest.fixture
def root(tmp_path):
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=tmp_path) / "req-77"
    folder.mkdir(parents=True)
    (folder / "request_meta.json").write_text(json.dumps({"issue": 77}), "utf-8")
    return tmp_path


class GitHub:
    def __init__(self, state="open", labels=("lf-request",), comments=()):
        self.issue = {"state": state, "labels": [{"name": n} for n in labels]}
        self.comments, self.posted, self.calls = list(comments), [], 0

    def __call__(self, args, payload=None):
        self.calls += 1
        if payload is not None:
            self.posted.append(payload["body"])
            return {}
        return [self.comments] if "comments" in args[-1] else self.issue


@pytest.mark.parametrize("area", ["BACKEND", "FRONTEND", "DATA", "CONTRATO", "INFRA"])
def test_an_unregistrable_lot_of_any_area_is_posted_with_its_cause(area, reports, root):
    notice.write("req-77", SHA, [_row("req77a1", area, cf.UNMEASURED, "ORDEN_RUTAS_INCOMPATIBLE:a.json"),
                                 _row("req77b2", "BACKEND", cf.FITS)])
    hub = GitHub()
    assert notice.notify(root, reports / "req-77.json", REPO, hub) == "CONTEXT_FIT_NOTICE_POSTED"
    [text] = hub.posted
    assert f"- `req77a1` ({area}): `ORDEN_RUTAS_INCOMPATIBLE:a.json`" in text
    assert "req77b2" not in text and "No detiene el pedido" in text


def test_nothing_to_say_writes_nothing_and_makes_no_call(reports, monkeypatch, capsys):
    # A lot that does not fit has its own way out (split or decision packet).
    notice.write("req-77", SHA, [_row("t", "DATA", cf.FITS), _row("u", "FRONTEND", cf.EXCEEDS)])
    assert not reports.exists()
    monkeypatch.setattr(notice, "notify", lambda *a: pytest.fail("no report, no call"))
    assert notice.main(["--reports", str(reports)]) == 0
    assert "CONTEXT_FIT_NOTICE_NONE" in capsys.readouterr().out


def test_outside_the_workflow_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.delenv(notice.REPORT_DIR_ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    before = sorted(tmp_path.rglob("*"))
    notice.write("req-77", SHA, [_row("t", "DATA", cf.UNMEASURED, "X_CODE")])
    assert sorted(tmp_path.rglob("*")) == before


@pytest.mark.parametrize("reason,expected", [
    ("LOTE_CONTEXTO_FALTANTE:db/V4.sql", "LOTE_CONTEXTO_FALTANTE:db/V4.sql"),
    ("LOTE_CONTEXTO_FALTANTE", "LOTE_CONTEXTO_FALTANTE"),
    ("CODE_A:pilot/holdouts/x.age", "CODE_A"),
    ("CODE_A:free text `with` marks", "CODE_A"),
    ("CODE_A:<!-- x -->", "CODE_A"),
    ("some free text", notice.UNKNOWN), ("", notice.UNKNOWN), (None, notice.UNKNOWN)])
def test_only_a_code_and_a_plain_detail_are_repeated(reason, expected):
    assert notice.cause(reason) == expected


def test_a_dependent_lot_says_that_its_cause_may_go_away(reports, root):
    notice.write("req-77", SHA, [_row("t", "FRONTEND", cf.UNMEASURED, "CODE_A", cf.LOWER_BOUND)])
    text = notice.body(json.loads((reports / "req-77.json").read_text("utf-8")))
    assert "(depende de otros lotes)" in text and "puede desaparecer" in text


def test_posted_once_and_only_on_the_open_request(reports, root):
    notice.write("req-77", SHA, [_row("t", "DATA", cf.UNMEASURED, "CODE_A")])
    file = reports / "req-77.json"
    sign = notice.marker({"request": "req-77", "base_sha": SHA})
    bot = {"login": notice.notices.route_identity.ACTIONS_BOT}
    done = GitHub(comments=[{"body": sign, "user": bot}])
    assert notice.notify(root, file, REPO, done) == "CONTEXT_FIT_NOTICE_ALREADY_POSTED"
    other = GitHub(comments=[{"body": sign, "user": {"login": "someone"}}])
    assert notice.notify(root, file, REPO, other) == "CONTEXT_FIT_NOTICE_POSTED"
    for hub in (GitHub(state="closed"), GitHub(labels=())):
        assert notice.notify(root, file, REPO, hub) == "CONTEXT_FIT_NOTICE_ISSUE_NOT_OPEN"
        assert hub.posted == []
    assert done.posted == []


def test_t7_hands_over_the_report_and_goes_on(reports, monkeypatch):
    import t7_entry
    monkeypatch.setattr(cf, "effective_mode", lambda root, run: cf.ENFORCED)
    monkeypatch.setattr(t7_entry, "_summary", lambda lines: None)
    monkeypatch.setattr(cf, "t7_rows", lambda *a, **k: {
        "SOL-1": _row("t", "DATA", cf.UNMEASURED, "CODE_A:x"), "SOL-2": _row("u", "BACKEND", cf.FITS)})
    plan = ({"lots": []}, {"bindings": []})
    assert t7_entry._context_fit(ROOT, "req-77", *plan, halt={"base_sha": SHA}) == plan
    report = json.loads((reports / "req-77.json").read_text("utf-8"))
    assert report["base_sha"] == SHA and [r["cause"] for r in report["lots"]] == ["CODE_A:x"]


def test_a_dry_run_that_fails_whole_is_said_too(reports, root, monkeypatch):
    import t7_entry
    monkeypatch.setattr(cf, "effective_mode", lambda root, run: cf.ENFORCED)
    monkeypatch.setattr(t7_entry, "_summary", lambda lines: None)
    monkeypatch.setattr(cf, "t7_rows", lambda *a, **k: (_ for _ in ()).throw(OSError("private text")))
    with pytest.raises(t7_entry.EntryBlocked, match="CONTEXTO_LOTE_INDETERMINADO"):
        t7_entry._context_fit(ROOT, "req-77", {"lots": []}, {"bindings": []}, halt={"base_sha": SHA})
    hub = GitHub()
    assert notice.notify(root, reports / "req-77.json", REPO, hub) == "CONTEXT_FIT_NOTICE_POSTED"
    assert "`OSError`" in hub.posted[0] and "private text" not in hub.posted[0]
    assert "El pedido se detuvo" in hub.posted[0]


def _split(monkeypatch, insufficient):
    """T7 with SOL-1 over its budget and SOL-2 unregistrable (task t2)."""
    import t7_entry
    monkeypatch.setattr(cf, "effective_mode", lambda root, run: cf.ENFORCED)
    monkeypatch.setattr(t7_entry, "_summary", lambda lines: None)
    monkeypatch.setattr(cf, "t7_rows", lambda *a, **k: {
        "SOL-1": _row("t1", "FRONTEND", cf.EXCEEDS),
        "SOL-2": {**_row("t2", "BACKEND", cf.UNMEASURED, "CODE_A"), "lot_id": "SOL-2"}})
    plan = {"bindings": [{"lot_id": "SOL-1-A", "task_name": "t1"}, {"lot_id": "SOL-1-B", "task_name": "t2"},
                         {"lot_id": "SOL-2", "task_name": "t3"}]}
    monkeypatch.setattr(cf, "split_request", lambda *a: {
        "lines": [], "insufficient": insufficient, "lots": {"lots": []}, "plan": plan})

    def halt(*a, **k):
        raise t7_entry.EntryBlocked(t7_entry.DECISION_BLOCKED)
    monkeypatch.setattr(t7_entry, "_halt", halt)
    from pilot.orchestrator import write_scope
    monkeypatch.setattr(write_scope, "split_decisions", lambda *a: [])
    return t7_entry, dict.fromkeys(("folder", "screen", "package", "source", "entries_before"),
                                   None) | {"base_sha": SHA}


def _text(reports):
    return notice.body(json.loads((reports / "req-77.json").read_text("utf-8")))


def test_after_a_split_the_lot_has_its_final_task_name(reports, monkeypatch):
    t7_entry, halt = _split(monkeypatch, [])
    t7_entry._context_fit(ROOT, "req-77", {"lots": []}, {"bindings": []}, halt=halt)
    text = _text(reports)
    assert "`t3` (BACKEND)" in text and "`t2`" not in text and "No detiene el pedido" in text


def test_a_request_stopped_by_another_lot_is_not_said_to_go_on(reports, monkeypatch):
    t7_entry, halt = _split(monkeypatch, [{"lot_id": "SOL-1"}])
    with pytest.raises(t7_entry.EntryBlocked):
        t7_entry._context_fit(ROOT, "req-77", {"lots": []}, {"bindings": []}, halt=halt)
    text = _text(reports)
    assert "`t2` (BACKEND)" in text and "El pedido se detuvo" in text and "No detiene" not in text


def test_a_report_that_cannot_be_written_never_stops_t7(tmp_path, monkeypatch, capsys):
    (tmp_path / "file").write_text("x", "utf-8")
    monkeypatch.setenv(notice.REPORT_DIR_ENV, str(tmp_path / "file"))
    notice.write("req-77", SHA, [_row("t", "DATA", cf.UNMEASURED, "CODE_A")])
    assert "REPORT_NOT_WRITTEN" in capsys.readouterr().err


def test_the_workflow_publishes_it_without_changing_the_outcome():
    yaml = pytest.importorskip("yaml")
    job = yaml.safe_load((ROOT / ".github/workflows/t7-request.yml").read_text("utf-8"))["jobs"]["admit"]
    [step] = [s for s in job["steps"] if "context_fit_notice.py" in s.get("run", "")]
    assert step["if"] == "always()" and step["continue-on-error"] is True
    resolve = next(s for s in job["steps"] if s.get("id") == "resolve")
    assert resolve["env"][notice.REPORT_DIR_ENV] == "${{ runner.temp }}/context-fit"
