"""CHG-0951 (PG-10): the human decision packet of a request stopped in the analysis.

Owner decision 13/12/2026, point 4. Real case (rule 8): the ficha
``sbx_saly_login`` (the one req-1323 pinned) stops a NEW request; T7 plans no
lot, exits clean and hands a ``PROGRAMMING_HUMAN_DECISION_PACKET_V1`` report to
the publishing step, which comments once on the request issue and adds the
label ``lf-request-decision``. ``sbx_colab_list`` hands a CLEAR report. The
scheduled T7 (R1) analyses the request again only when its ficha pin changed.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from analysis.host.run_a1_a9_fixture import run_f4
from pilot.orchestrator import decision_packet as dp
from pilot.orchestrator import t7_entry
from pilot.orchestrator import t7_pending_reconcile as r1
from pilot.orchestrator.test_chg0949_ficha_decision import pin_req1323_fichas

ROOT = Path(__file__).resolve().parents[2]
SALY = ROOT / "analysis/fixtures/sbx_saly_login"
SHA = "a" * 40
LOCKOUT = "REQUIRES_DECISION:SBX-SALY-LOGIN:SBX-SALY-LOGIN-P-LOCKOUT#max_failed_attempts"


def _folder(tmp_path: Path, text: str, slug="req-990051") -> Path:
    folder = tmp_path / "pilot/runs" / slug
    folder.mkdir(parents=True)
    (folder / "request.md").write_text(text + "\n", "utf-8")
    (folder / "request_meta.json").write_text(json.dumps({"issue": int(slug[4:])}), "utf-8")
    return folder


@pytest.fixture(scope="module")
def saly(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("saly")
    source = pin_req1323_fichas(tmp)   # the ficha req-1323 pinned (rule 8, CHG-0956)
    folder = _folder(tmp, "modifica SBX-SALY-LOGIN")
    package = run_f4(tmp, slug=folder.name, decision_gate=True)["package"]
    return package, dp.packet(folder.name, SHA, package, t7_entry.ficha_decisions(package), source, tmp), source


def test_saly_login_packet_has_one_block_per_decision(saly):
    package, doc, source = saly
    assert doc["schema_version"] == dp.SCHEMA and doc["status"] == "REQUIRES_DECISION"
    assert doc["screen"] == "SBX-SALY-LOGIN"
    assert doc["blocking_code"] == package["research_stop"]["blocking_code"]
    assert doc["ficha"]["fixture"] == "analysis/fixtures/sbx_saly_login"
    assert doc["ficha"]["source_pin_sha256"] == dp.pin_sha256(source)
    assert doc["lots_planned"] == 0 and doc["attempts_spent"] == 0
    codes = [d["code"] for d in doc["decisions"]]
    assert LOCKOUT in codes and codes == sorted(codes)
    assert codes == sorted(d["code"] for d in t7_entry.ficha_decisions(package))
    for block in doc["decisions"]:
        assert block["question"] and block["risk"] and isinstance(block["options"], list)
        assert block["reference"].startswith("ficha:")
        assert block["reference"] in block["resume_condition"]


def test_body_carries_the_marker_and_every_block(saly):
    _, doc, _ = saly
    text = dp.body(doc)
    assert text.startswith(dp.marker(doc["request"], doc["ficha"]["source_pin_sha256"]))
    for block in doc["decisions"]:
        assert block["code"] in text
    for word in ("Pregunta", "Opciones", "Riesgo de no decidir", "Referencia", "Reanudación"):
        assert text.count(f"**{word}:**") == len(doc["decisions"])
    comments = [{"user": {"login": "someone"}, "body": dp.marker(doc["request"], "f" * 64)},
                {"user": {"login": dp.BOT}, "body": text}]
    # Only the bot's packet counts: a human cannot forge a resume.
    assert dp.latest_packet_pin(comments, doc["request"]) == doc["ficha"]["source_pin_sha256"]
    assert dp.latest_packet_pin(comments[:1], doc["request"]) is None


class FakeGH:
    def __init__(self, labels=("lf-request",), state="open", label_exists=False):
        self.labels, self.state, self.label_exists = list(labels), state, label_exists
        self.comments, self.calls = [], []

    def __call__(self, args, payload=None):
        self.calls.append((tuple(args), payload))
        path = args[-1]
        if args[:2] == ["-X", "POST"] and path.endswith("/comments"):
            self.comments.append({"user": {"login": dp.BOT}, "body": payload["body"]})
            return {}
        if args[:2] == ["-X", "POST"] and path.endswith("/labels") and "/issues/" in path:
            if not self.label_exists:
                raise RuntimeError("DECISION_PACKET_GITHUB_FAILED")
            self.labels += payload["labels"]
            return []
        if args[:2] == ["-X", "POST"] and path.endswith("/labels"):
            self.label_exists = True
            return {}
        if args[:2] == ["-X", "DELETE"]:
            self.labels.remove(path.rsplit("/", 1)[1])
            return []
        if "comments" in path:
            return [list(self.comments)]
        return {"state": self.state, "labels": [{"name": n} for n in self.labels]}


def _report(tmp_path, doc, monkeypatch):
    out = tmp_path / "reports"
    monkeypatch.setenv(dp.REPORT_DIR_ENV, str(out))
    dp.write_report(doc)
    _folder(tmp_path, "x", doc["request"])
    monkeypatch.setattr("pilot.config.project_config.storage_path",
                        lambda name, root=None: tmp_path / "pilot/runs")
    return out / (doc["request"] + ".json")


def test_notify_posts_once_adds_the_label_and_clear_removes_it(tmp_path, monkeypatch, saly):
    _, doc, _ = saly
    report = _report(tmp_path, doc, monkeypatch)
    gh = FakeGH()
    assert dp.notify(tmp_path, report, "o/r", gh) == "DECISION_PACKET_POSTED"
    assert dp.LABEL in gh.labels and gh.label_exists   # created on first use
    assert len(gh.comments) == 1 and LOCKOUT in gh.comments[0]["body"]
    # A second run with the same ficha does not repeat the packet.
    assert dp.notify(tmp_path, report, "o/r", gh) == "DECISION_PACKET_ALREADY_POSTED"
    assert len(gh.comments) == 1
    clear = tmp_path / "reports" / (doc["request"] + ".json")
    clear.write_text(json.dumps(dp.clear(doc["request"], SHA)), "utf-8")
    assert dp.notify(tmp_path, clear, "o/r", gh) == "DECISION_PACKET_LABEL_REMOVED"
    assert dp.LABEL not in gh.labels
    assert dp.notify(tmp_path, clear, "o/r", gh) == "DECISION_PACKET_CLEAR"


def test_notify_never_writes_on_a_closed_or_foreign_issue(tmp_path, monkeypatch, saly):
    _, doc, _ = saly
    report = _report(tmp_path, doc, monkeypatch)
    for gh in (FakeGH(state="closed"), FakeGH(labels=())):
        assert dp.notify(tmp_path, report, "o/r", gh) == "DECISION_PACKET_ISSUE_NOT_OPEN"
        assert not gh.comments
    broken = dict(doc, decisions=[])
    report.write_text(json.dumps(broken), "utf-8")
    assert dp.notify(tmp_path, report, "o/r", FakeGH()) == "DECISION_PACKET_REPORT_INVALID"


def test_main_is_never_silent(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    assert dp.main(["--reports", str(tmp_path / "none")]) == 0
    (tmp_path / "req-990051.json").write_text(json.dumps({"schema_version": "X"}), "utf-8")
    assert dp.main(["--reports", str(tmp_path)]) == 1
    assert "req-990051:DECISION_PACKET_REPORT_INVALID" in capsys.readouterr().out


def test_decision_stop_hands_the_packet_and_leaves_the_folder_as_found(tmp_path, monkeypatch):
    out = tmp_path / "reports"
    monkeypatch.setenv(dp.REPORT_DIR_ENV, str(out))
    source = pin_req1323_fichas(tmp_path)   # the ficha req-1323 pinned (rule 8, CHG-0956)
    folder = _folder(tmp_path, "modifica SBX-SALY-LOGIN")
    package = run_f4(tmp_path, slug=folder.name, decision_gate=True)["package"]
    (folder / "ficha_gaps.json").write_text("{}", "utf-8")
    with pytest.raises(t7_entry.EntryBlocked, match=t7_entry.DECISION_BLOCKED):
        t7_entry._decision_stop(folder, folder.name, package, source=source, root=ROOT,
                                base_sha=SHA, preexisting=frozenset())
    assert sorted(p.name for p in folder.iterdir()) == ["request.md", "request_meta.json"]
    doc = json.loads((out / f"{folder.name}.json").read_text("utf-8"))
    assert doc["status"] == "REQUIRES_DECISION" and LOCKOUT in [d["code"] for d in doc["decisions"]]


def test_colab_list_hands_a_clear_report(tmp_path, monkeypatch):
    out = tmp_path / "reports"
    monkeypatch.setenv(dp.REPORT_DIR_ENV, str(out))
    folder = _folder(tmp_path, "modifica SBX-COLAB-LIST")
    package = run_f4(tmp_path, slug=folder.name, decision_gate=True)["package"]
    assert t7_entry._decision_stop(folder, folder.name, package, source=SALY, root=ROOT,
                                   base_sha=SHA) is None
    assert json.loads((out / f"{folder.name}.json").read_text("utf-8"))["status"] == "CLEAR"
    assert (folder / "analysis.json").is_file()


def test_t7_main_exits_clean_without_lots(monkeypatch, capsys):
    def stop(*_a):
        raise t7_entry.EntryBlocked(t7_entry.DECISION_BLOCKED)
    monkeypatch.setattr(t7_entry, "process", stop)
    monkeypatch.setattr("sys.argv", ["t7", "--root", ".", "--request-id", "req-990051",
                                     "--base-head-sha", SHA])
    assert t7_entry.main() == 0
    captured = capsys.readouterr()
    assert "T7_DECISION_STOP:" + t7_entry.DECISION_BLOCKED in captured.err
    assert json.loads(captured.out) == {"request": "req-990051", "status": "REQUIRES_DECISION",
                                        "lots": 0}

    def other(*_a):
        raise t7_entry.EntryBlocked("PEDIDO_AMBIGUO")
    monkeypatch.setattr(t7_entry, "process", other)
    assert t7_entry.main() == 2


def _sweep(tmp_path, monkeypatch, *, labels, comments, runs, pin):
    folder = tmp_path / "requests" / "req-990051"
    folder.mkdir(parents=True)
    (folder / "request.md").write_text("modifica SBX-SALY-LOGIN\n", "utf-8")
    (folder / "request_meta.json").write_text(json.dumps({"issue": 990051}), "utf-8")
    monkeypatch.setattr(r1, "storage_path", lambda *_a, **_k: tmp_path / "requests")
    monkeypatch.setattr(r1, "request_state", lambda *a, **k: "OPEN")
    monkeypatch.setattr(r1, "original_request_merge", lambda *a: SHA)
    monkeypatch.setattr(r1.chain_lots, "api_list",
                        lambda path: list(comments) if path.endswith("/comments") else [])

    def api(path):
        if path.startswith("issues/"):
            return {"labels": [{"name": n} for n in labels]}
        return {"total_count": len(runs), "workflow_runs": list(runs)}
    monkeypatch.setattr(r1.chain_lots, "api", api)
    fixture = tmp_path / "fixture"
    fixture.mkdir(exist_ok=True)
    (fixture / "SOURCE_PIN.json").write_text(pin, "utf-8")
    monkeypatch.setattr("analysis.host.request_catalog.resolve",
                        lambda root, raw: ("SBX-SALY-LOGIN", fixture))
    return "requests/req-990051/request.md"


def _packet_comment(pin_text: str, at="2026-12-13T10:00:00Z"):
    import hashlib
    pin = hashlib.sha256(pin_text.encode()).hexdigest()
    return {"user": {"login": dp.BOT}, "created_at": at, "body": dp.marker("req-990051", pin)}


STOPPED = {"id": 1, "display_title": "T7 req-990051", "created_at": "2026-12-13T09:59:00Z",
           "status": "completed", "conclusion": "success"}


def test_sweep_resumes_only_when_the_ficha_changed(tmp_path, monkeypatch):
    comments = [_packet_comment("old pin")]
    path = _sweep(tmp_path, monkeypatch, labels=["lf-request", r1.DECISION_LABEL],
                  comments=comments, runs=[STOPPED], pin="new pin")
    assert r1.select(root=tmp_path) == path


def test_sweep_waits_while_the_ficha_is_the_same(tmp_path, monkeypatch):
    _sweep(tmp_path, monkeypatch, labels=["lf-request", r1.DECISION_LABEL],
           comments=[_packet_comment("same")], runs=[STOPPED], pin="same")
    assert r1.select(root=tmp_path) is None


def test_sweep_does_not_duplicate_or_loop_a_resume(tmp_path, monkeypatch):
    runs = [STOPPED, {"id": 2, "display_title": "T7 " + "b" * 40, "created_at": "2026-12-13T11:00:00Z",
                      "status": "in_progress", "conclusion": None}]
    _sweep(tmp_path, monkeypatch, labels=["lf-request", r1.DECISION_LABEL],
           comments=[_packet_comment("old")], runs=runs, pin="new")
    assert r1.select(root=tmp_path) is None
    runs[1:] = [{"id": 10 + i, "display_title": "T7 " + "b" * 40,
                 "created_at": f"2026-12-13T1{i + 1}:00:00Z", "status": "completed",
                 "conclusion": "failure"} for i in range(r1.MAX_T7_FAILURES)]
    assert r1.select(root=tmp_path) is None


def test_sweep_without_packet_keeps_the_existing_logic(tmp_path, monkeypatch):
    """No label: a successful T7 without analysis stays a governance boundary."""
    _sweep(tmp_path, monkeypatch, labels=["lf-request"], comments=[_packet_comment("old")],
           runs=[STOPPED], pin="new")
    assert r1.select(root=tmp_path) is None


def test_workflow_publishes_the_packet_never_silently():
    flow = yaml.safe_load((ROOT / ".github/workflows/t7-request.yml").read_text("utf-8"))
    steps = flow["jobs"]["admit"]["steps"]
    resolve = next(s for s in steps if s.get("id") == "resolve")
    assert resolve["env"][dp.REPORT_DIR_ENV] == "${{ runner.temp }}/decision-packets"
    publish = next(s for s in steps if "decision_packet.py" in str(s.get("run")))
    assert publish["if"] == "always()" and "continue-on-error" not in publish
    assert '--reports "$RUNNER_TEMP/decision-packets"' in publish["run"]
    names = [s.get("name") for s in steps]
    assert names.index(publish["name"]) > names.index("Stage generated evidence only in a governed Draft PR")
