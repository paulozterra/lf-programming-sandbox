"""CHG-1246: the visible suite runs in groups, says when it is full, T7 warns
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
from pilot.orchestrator import generate_chain  # noqa: E402
from pilot.orchestrator import publish_exam as pe  # noqa: E402
from pilot.orchestrator import t7_entry  # noqa: E402
from pilot.orchestrator import visible_suite_room as room  # noqa: E402
from pilot.worker_v08 import playwright_gate as gate  # noqa: E402

SUITE = "frontend/visible-tests"
ALL = gate.GROUP_CASES * gate.MAX_SUITE_GROUPS


def _suite(root: Path, **files: int) -> Path:
    folder = root / SUITE
    folder.mkdir(parents=True, exist_ok=True)
    for name, n in files.items():
        (folder / f"{name}.json").write_text(json.dumps({"cases": [
            {"id": f"{name}-{i}", "path": "/x", "selector": "h1", "text": "a"} for i in range(n)]}), "utf-8")
    return root


# --- the groups ---------------------------------------------------------------

def _ids(root, group):
    return [[c["id"] for c in cases] for cases in gate.suite_groups(root, SUITE, group)]


@pytest.mark.parametrize("files", [{"a": 291}, {"a": 200, "b": 100}, {"a": 200, "b": 101},
                                   {"a": 300, "b": 299, "c": 300}, {"a": 300, "b": 300, "c": 300, "d": 300}])
def test_the_groups_together_are_the_whole_suite_once_and_in_order(tmp_path, files):
    root, total = _suite(tmp_path, **files), sum(files.values())
    whole = [c["id"] for c in gate.load_suite(root, SUITE, ALL)]
    n = -(-total // gate.GROUP_CASES)
    parts = [_ids(root, f"{k}/{n}")[0] for k in range(1, n + 1)]
    assert len(whole) == total and [i for part in parts for i in part] == whole
    assert all(0 < len(part) <= gate.GROUP_CASES for part in parts)
    assert _ids(root, "all") == parts


def test_a_spare_group_is_empty_and_a_missing_one_is_refused(tmp_path):
    root = _suite(tmp_path, a=300, b=1)
    assert _ids(root, "3/3") == [[]]
    with pytest.raises(gate.BrowserBlocked, match="^BROWSER_SUITE_TOO_MANY_CASES:301:300$"):
        gate.suite_groups(root, SUITE, "1/1")
    assert _ids(tmp_path / "absent", "all") == [[]]


@pytest.mark.parametrize("group", ["0/2", "3/2", "1/5", "1", "2/", "", "todo", "1/2 ", "1/2\n"])
def test_a_malformed_group_is_refused(tmp_path, group):
    with pytest.raises(gate.BrowserBlocked, match="^BROWSER_SUITE_GROUP_INVALID$"):
        gate.suite_groups(_suite(tmp_path, a=1), SUITE, group)


def test_a_case_repeated_in_another_group_is_still_refused(tmp_path):
    root = _suite(tmp_path, a=300, b=300)
    (root / SUITE / "z.json").write_text((root / SUITE / "a.json").read_text("utf-8"), "utf-8")
    with pytest.raises(gate.BrowserBlocked, match="^BROWSER_SUITE_INVALID$"):
        gate.suite_groups(root, SUITE, "1/2")


def _main(monkeypatch, root, *argv, fails=()):
    runs = []

    def verify(_root, *, cases, **kw):
        runs.append(len(cases))
        if len(runs) in fails:
            raise gate.BrowserBlocked(f"BROWSER_ASSERTION_FAILED:run-{len(runs)}")
    monkeypatch.setattr(gate, "verify", verify)
    monkeypatch.setattr(sys, "argv", ["gate", "--root", str(root), *argv])
    return gate.main(), runs


def test_the_command_of_a_group_runs_only_its_cases(tmp_path, monkeypatch, capsys):
    root = _suite(tmp_path, a=300, b=151)
    assert _main(monkeypatch, root, "--suite", SUITE, "--group", "2/3") == (0, [151])
    assert "BROWSER_SUITE_GROUP:2/3:1:151\n" in capsys.readouterr().out
    assert _main(monkeypatch, root, "--suite", SUITE, "--group", "3/3") == (0, [])   # no app is started
    assert "BROWSER_SUITE_NO_CASES" in capsys.readouterr().out
    assert _main(monkeypatch, root, "--suite", SUITE) == (1, [])                     # without groups: 450
    assert capsys.readouterr().err == "BROWSER_SUITE_TOO_MANY_CASES:451:450\n"
    assert _main(monkeypatch, root, "--suite-file", "x", "--group", "all") == (1, [])


def test_all_runs_every_group_and_one_failure_fails_it(tmp_path, monkeypatch, capsys):
    root = _suite(tmp_path, a=300, b=300, c=300)
    assert _main(monkeypatch, root, "--suite", SUITE, "--group", "all") == (0, [300, 300, 300])
    capsys.readouterr()
    assert _main(monkeypatch, root, "--suite", SUITE, "--group", "all", fails=(1,)) == (1, [300, 300, 300])
    assert capsys.readouterr().err.splitlines()[-1] == "BROWSER_ASSERTION_FAILED:run-1"


# --- the commands of a lot ------------------------------------------------------

def _commands(n):
    return [c for c in generate_chain.acceptance("FRONTEND", ["a.tsx"], visible_groups=n)
            if c["name"].startswith("frontend-visible-suite")]


def test_one_group_is_the_command_of_before():
    assert _commands(1) == [{"name": "frontend-visible-suite", "argv": [
        "lf-python", "pilot/worker_v08/playwright_gate.py", "--suite", SUITE, "--mutation-check"],
        "timeout_seconds": 420, "max_output_bytes": 32000}]


def test_each_group_is_one_command_the_worker_accepts(tmp_path):
    from programming_agent_runner.worker_spec import _acceptance_commands
    root = _suite(tmp_path, a=300, b=300)
    n = generate_chain.suite_group_count(root)
    commands = _commands(n)
    assert n == 4 and [c["name"] for c in commands] == [
        "frontend-visible-suite", "frontend-visible-suite-2", "frontend-visible-suite-3",
        "frontend-visible-suite-4"]
    assert [i for c in commands for i in _ids(root, c["argv"][-1])[0]] == [
        c["id"] for c in gate.load_suite(root, SUITE, ALL)]
    full = generate_chain.acceptance("FRONTEND", ["a.tsx"], visible_groups=gate.MAX_SUITE_GROUPS, has_contract=True)
    assert len(_acceptance_commands(full)) == len(full)


@pytest.mark.parametrize("files, groups", [({}, 1), ({"a": 150}, 1), ({"a": 151}, 4), ({"a": 291}, 4),
                                           ({"a": 300, "b": 300, "c": 300}, 4), ({c: 300 for c in "abcdef"}, 4)])
def test_the_largest_file_a_lot_may_add_fits_and_the_count_does_not_follow_the_suite(tmp_path, files, groups):
    root = _suite(tmp_path, **files)
    assert generate_chain.suite_group_count(root) == groups
    total = sum(files.values()) + 300
    if total <= ALL:
        root = _suite(tmp_path, zz=300)
        run = [gate.load_suite(root, SUITE)] if groups == 1 else [
            _ids(root, f"{k}/{groups}")[0] for k in range(1, groups + 1)]
        assert sum(map(len, run)) == total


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
    root = _suite(tmp_path, a=300, b=300, c=300, d=280)
    rows = room.rows(root, _lots(12, 8, 1))
    assert [(r["cases"], r["fits"]) for r in rows] == [(1192, False), (1200, False), (1201, False)]   # the exact cap fits
    assert room.line(rows[1]) == "T7_VISIBLE_SUITE:SOL-K1:1200/800:SUITE_VISIBLE_SIN_TIEMPO"
    assert room.line(rows[2]) == "T7_VISIBLE_SUITE:SOL-K2:1201/1200:SUITE_VISIBLE_SIN_LUGAR"
    assert [r["lot_id"] for r in room.notice_rows(rows)] == ["SOL-K0", "SOL-K1", "SOL-K2"]


def test_the_notice_comes_before_the_time_runs_out(tmp_path):
    rows = room.rows(_suite(tmp_path, a=300, b=300, c=192), _lots(8, 1))
    assert [room.line(r).split(":", 2)[2] for r in rows] == ["800/800:CABE", "801/800:SUITE_VISIBLE_SIN_TIEMPO"]
    assert [r["reason"] for r in room.notice_rows(rows)] == ["SUITE_VISIBLE_SIN_TIEMPO:801_de_800"]


def test_a_lot_whose_own_file_does_not_fit_is_said(tmp_path):
    rows = room.rows(_suite(tmp_path, a=1), _lots(300, 301))
    assert [(r["cases"], r["cap"], r["fits"]) for r in rows] == [(301, 800, True), (301, 300, False)]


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
    report = _t7(tmp_path, monkeypatch, _suite(tmp_path / "r", **{c: 300 for c in "abcd"}), _lots(13))
    text = notice.body(json.loads(report.read_text("utf-8")))
    assert "- `req77frontend1` (FRONTEND): `SUITE_VISIBLE_SIN_LUGAR:1213_de_1200`" in text
    assert "No detiene el pedido" in text
    assert "T7_VISIBLE_SUITE:SOL-K0:1213/1200:SUITE_VISIBLE_SIN_LUGAR" in capsys.readouterr().err


def test_t7_writes_no_notice_when_it_fits(tmp_path, monkeypatch, capsys):
    assert not _t7(tmp_path, monkeypatch, _suite(tmp_path / "r", a=291), _lots(13)).exists()
    assert "T7_VISIBLE_SUITE:SOL-K0:304/800:CABE" in capsys.readouterr().err


def test_an_unreadable_suite_is_one_line_and_t7_goes_on(tmp_path, monkeypatch, capsys):
    root = _suite(tmp_path / "r", a=1)
    (root / SUITE / "bad.json").write_text("{", "utf-8")
    assert not _t7(tmp_path, monkeypatch, root, _lots(1)).exists()
    assert "T7_VISIBLE_SUITE:UNAVAILABLE:" in capsys.readouterr().err


# --- the text that comes late ---------------------------------------------------

class _Page:
    """A page whose text is "Validando" for ``late`` reads after each load, and
    whose element keeps the asserted style when ``weak`` (nothing to discriminate)."""
    def __init__(self, late, final="Listo", weak=False, late_again=None):
        self.late, self.final, self.weak = late, final, weak
        self.late_again = late if late_again is None else late_again
        self.reads = self.loads = 0
        self.mutated = False

    def goto(self, *a, **k):
        if self.loads:
            self.late = self.late_again
        self.reads, self.mutated, self.loads = 0, False, self.loads + 1
        return type("Response", (), {"status": 200})()

    def locator(self, selector):
        return self

    first = property(lambda self: self)

    def wait_for(self, **k):
        pass

    def wait_for_timeout(self, ms):
        import time
        time.sleep(ms / 1000)

    def inner_text(self, timeout=None):
        self.reads += 1
        return "Validando" if self.reads <= self.late else self.final

    def evaluate(self, js, arg=None):
        if js == gate.IN_PAGE_JS:
            return {"doubt": "anchor-missing"}          # judged on fresh pages
        if js == gate.MUTATION_JS:
            self.mutated = True
            return True
        if js == gate.SNAPSHOT_JS:
            return {"attr": None, "load": self.loads, "mutated": self.mutated}
        if js == gate.RESTORE_JS:
            self.mutated = False
            return None
        return "otro" if self.mutated and not self.weak else "1px"


CASE = {"id": "c-1", "path": "/x", "selector": "p", "text": "Listo", "css": {"top": "1px"}}


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(gate, "TEXT_WAIT_SECONDS", 0.3)
    monkeypatch.setitem(gate._TEXT_WAIT, "left", 30.0)


def _codes(page):
    return [f["code"] for f in gate.run_suite(page, [CASE], 1000, True)[0]]


def test_a_late_text_is_waited_for(quick):
    assert gate._wait_text(_Page(3), CASE, _Page(3)) is True
    assert _codes(_Page(3)) == []


@pytest.mark.parametrize("late", [0, 3])
def test_a_weak_case_is_rejected_whenever_its_text_comes(quick, late):
    assert _codes(_Page(late, weak=True)) == ["BROWSER_CASE_NOT_DISCRIMINATING:c-1"]


def test_a_page_loaded_to_be_mutated_must_pass_first(quick):
    """Without its text any mutation would "fail": that proves nothing."""
    with pytest.raises(gate.BrowserBlocked, match="^BROWSER_ASSERTION_FAILED:c-1$"):
        gate._load_item(_Page(10 ** 6), CASE, 1000)
    assert _codes(_Page(0, weak=True, late_again=10 ** 6)) == ["BROWSER_ASSERTION_FAILED:c-1"]


def test_a_text_already_there_costs_one_read(quick):
    page = _Page(0)
    assert gate._wait_text(page, CASE, page) is False and page.reads == 1


def test_only_a_text_that_never_comes_is_charged_to_the_suite(quick):
    page = _Page(3)
    assert gate._wait_text(page, CASE, page) is True and gate._TEXT_WAIT["left"] == 30.0
    page = _Page(0, "Otro")
    assert gate._wait_text(page, CASE, page) is False
    assert 29.0 < gate._TEXT_WAIT["left"] < 29.8
    assert _codes(_Page(0, "Otro")) == ["BROWSER_ASSERTION_FAILED:c-1"]


def test_a_spent_suite_wait_reads_once(quick, monkeypatch):
    monkeypatch.setitem(gate._TEXT_WAIT, "left", 0.0)
    page = _Page(5)
    assert gate._wait_text(page, CASE, page) is False and page.reads == 1
