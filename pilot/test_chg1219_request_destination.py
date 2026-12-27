"""CHG-1219 (E1-c): the destination gate of a request in T7 and in CP3.6.

No network and no token: GitHub is a fake in every test.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pilot.orchestrator import request_destination as rd  # noqa: E402
from pilot.orchestrator import t7_pending_reconcile as r1  # noqa: E402

SHA = "a" * 40


def issue(*names, number=901):
    return {"number": number, "state": "open",
            "labels": [{"name": n} for n in ("lf-request", *names)]}


def tree(tmp_path: Path) -> Path:
    """A root with the route's real identity and destination files."""
    for rel in ("pilot/config/route_identity.py", "pilot/config/destinations.json",
                "pilot/config/destinations.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tmp_path / rel)
    return tmp_path


# ------------------------------------------------------------------ the gate

def test_owner_case_upper_case_label_blocks_the_request():
    # route_identity.destination_labels is case-sensitive (CHG-1217); the gate
    # lowers the names first, so this label is not "no label": it blocks.
    assert rd.route_identity.destination_labels(["LF-Destino-saly"]) == []
    assert rd.labels_of(issue("LF-Destino-saly")) == ["lf-destino-saly"]
    assert rd.admission_code("req-901", issue("LF-Destino-saly")) == rd.UNKNOWN
    assert rd.admission_code("req-901", issue("LF-DESTINO-SALY")) == rd.UNKNOWN


@pytest.mark.parametrize("labels", [(), ("ficha-incompleta",), ("lf-request-blocked",),
                                    ("destino-saly",), ("x-lf-destino-saly",)])
def test_a_request_without_destination_label_goes_on_as_before(labels):
    assert rd.admission_code("req-901", issue(*labels)) is None
    assert rd.chain_code("req-901", issue(*labels)) is None


@pytest.mark.parametrize("label", ["lf-destino-saly", "lf-destino-sandbox", "lf-destino-",
                                   "lf-destino-prueba"])
def test_every_destination_label_is_unknown_in_e1(label):
    assert rd.admission_code("req-901", issue(label)) == rd.UNKNOWN


def test_two_destination_labels_block_whatever_their_case():
    assert rd.admission_code("req-901", issue("lf-destino-a", "LF-Destino-b")) == rd.MULTIPLE


def test_a_late_label_in_the_chain_is_a_changed_destination():
    assert rd.chain_code("req-901", issue("lf-destino-saly")) == rd.CHANGED
    assert rd.chain_code("req-901", issue("LF-Destino-Saly")) == rd.CHANGED


def test_a_destination_file_is_incoherent_in_e1(tmp_path):
    root = tree(tmp_path)
    folder = root / "pilot/runs/req-901"
    folder.mkdir(parents=True)
    (folder / "destination.json").write_text("{}")
    assert rd.admission_code("req-901", issue(), root=root) == rd.INCOHERENT
    assert rd.chain_code("req-901", issue(), root=root) == rd.INCOHERENT


def test_an_invalid_destination_list_blocks_a_labelled_request(tmp_path):
    root = tree(tmp_path)
    (root / "pilot/config/destinations.json").write_text("{}")
    assert rd.admission_code("req-901", issue("lf-destino-saly"), root=root) == rd.INVALID


def test_the_common_path_reads_no_destination_file(tmp_path):
    # Partial trees (tests, ci.yml copies) have no destinations.json: a request
    # with no label and no destination.json is the sandbox without reading it.
    assert rd.admission_code("req-901", issue(), root=tmp_path) is None
    assert rd.chain_code("req-901", issue(), root=tmp_path) is None
    assert rd.chain_code("req-901", None, root=tmp_path) is None


def test_synthetic_requests_have_no_destination():
    assert rd.admission_code("sbx-demo", issue()) is None
    assert rd.chain_code("sbx-demo", issue()) is None


# ------------------------------------------------------------------ T7 run

class FakeGitHub:
    def __init__(self, issues, comments=None):
        self.issues, self.comments, self.calls, self.posts = issues, comments or {}, [], []

    def __call__(self, args, payload=None):
        self.calls.append(list(args))
        if args[0] == "-X":
            self.posts.append((args[2], payload))
            if args[2].endswith("/comments"):
                self.comments.setdefault(args[2].split("/")[-2], []).append(
                    {"user": {"login": "github-actions[bot]"}, "body": payload["body"]})
            return {}
        path = args[-1]
        if "/comments" in path:
            return [self.comments.get(path.split("/")[-2].split("?")[0], [])]
        return self.issues[int(path.rsplit("/", 1)[1])]


def test_owner_case_a_bad_destination_does_not_stop_the_other_request(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", "paulozterra/lf-programming-sandbox")
    listing, blocked = tmp_path / "list.txt", tmp_path / "blocked.txt"
    listing.write_text("pilot/runs/req-901/request.md\npilot/runs/req-902/request.md\n")
    gh = FakeGitHub({901: issue("LF-Destino-saly", number=901), 902: issue(number=902)})
    assert rd.t7_filter(listing, blocked, gh=gh) == ["req-901 DESTINO_DESCONOCIDO"]
    assert listing.read_text() == "pilot/runs/req-902/request.md\n"
    assert blocked.read_text() == "req-901 DESTINO_DESCONOCIDO\n"
    out = capsys.readouterr().out
    assert "API_CALLS:T7_DESTINATION:2" in out
    assert "DESTINATION_GATE_BLOCKED:req-901:DESTINO_DESCONOCIDO" in out


def test_t7_filter_keeps_every_request_without_label(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "paulozterra/lf-programming-sandbox")
    listing, blocked = tmp_path / "list.txt", tmp_path / "blocked.txt"
    text = "pilot/runs/req-901/request.md\n"
    listing.write_text(text)
    assert rd.t7_filter(listing, blocked, gh=FakeGitHub({901: issue()})) == []
    assert listing.read_text() == text and not blocked.exists()


@pytest.mark.parametrize("repo", ["someone/lf-programming-sandbox", "paulozterra/saly-main",
                                  "Paulozterra/lf-programming-sandbox", ""])
def test_t7_steps_refuse_another_repository(tmp_path, monkeypatch, repo):
    monkeypatch.setenv("GITHUB_REPOSITORY", repo)
    listing = tmp_path / "list.txt"
    listing.write_text("pilot/runs/req-901/request.md\n")
    gh = FakeGitHub({901: issue()})
    with pytest.raises(SystemExit, match="DESTINATION_GATE_REPO_INVALID"):
        rd.t7_filter(listing, tmp_path / "b.txt", gh=gh)
    with pytest.raises(SystemExit, match="DESTINATION_GATE_REPO_INVALID"):
        rd.t7_notice(tmp_path / "b.txt", gh=gh)
    assert gh.calls == []


def test_t7_steps_refuse_a_missing_repository_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    with pytest.raises(SystemExit, match="DESTINATION_GATE_REPO_INVALID"):
        rd.t7_notice(tmp_path / "b.txt", gh=FakeGitHub({}))


def test_t7_filter_refuses_an_odd_list(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "paulozterra/lf-programming-sandbox")
    listing = tmp_path / "list.txt"
    listing.write_text("pilot/runs/../x/request.md\n")
    with pytest.raises(SystemExit, match="DESTINATION_GATE_LIST_INVALID"):
        rd.t7_filter(listing, tmp_path / "b.txt", gh=FakeGitHub({}))


def test_t7_notice_comments_once_and_labels_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "paulozterra/lf-programming-sandbox")
    blocked = tmp_path / "blocked.txt"
    blocked.write_text("req-901 DESTINO_DESCONOCIDO\n")
    gh = FakeGitHub({901: issue("lf-destino-saly")})
    assert rd.t7_notice(blocked, gh=gh) == 0
    assert rd.t7_notice(blocked, gh=gh) == 0
    comments = [p for p in gh.posts if p[0].endswith("/comments")]
    labels = [p for p in gh.posts if p[0].endswith("/labels")]
    assert len(comments) == 1 and len(labels) == 2
    assert comments[0][1]["body"].startswith(rd.marker("req-901", rd.UNKNOWN))
    assert labels[0][1] == {"labels": ["lf-request-blocked"]}
    assert rd.t7_notice(tmp_path / "none.txt", gh=gh) == 0


def test_t7_notice_rejects_a_forged_line(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "paulozterra/lf-programming-sandbox")
    blocked = tmp_path / "blocked.txt"
    blocked.write_text("req-901 SOMETHING_ELSE\n")
    gh = FakeGitHub({901: issue()})
    assert rd.t7_notice(blocked, gh=gh) == 1 and gh.posts == []


# ------------------------------------------------------------------ hourly sweep

def _sweep(tmp_path, monkeypatch, labels, runs, comments=()):
    folder = tmp_path / "requests" / "req-901"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "request.md").write_text("Create request")
    (folder / "request_meta.json").write_text(json.dumps({"issue": 901}))
    monkeypatch.setattr(r1, "storage_path", lambda *_a, **_k: tmp_path / "requests")
    monkeypatch.setattr(r1, "request_state",
                        lambda request, api, **k: (api("issues/901"), "OPEN")[1])
    monkeypatch.setattr(r1, "original_request_merge", lambda *a: SHA)
    monkeypatch.setattr(r1, "route_changed_since", lambda root, run: False)
    current = {"issue": issue(*labels)}
    reads = []

    def api(path):
        reads.append(path)
        if path == "issues/901":
            return current["issue"]
        return {"total_count": len(runs), "workflow_runs": list(runs)}

    def api_list(path):
        reads.append(path)
        return list(comments) if path == "issues/901/comments" else []

    monkeypatch.setattr(r1.chain_lots, "api", api)
    monkeypatch.setattr(r1.chain_lots, "api_list", api_list)
    return current, reads


def _failed_run(created):
    return {"id": 100, "display_title": "T7 req-901", "head_sha": "b" * 40,
            "created_at": created, "status": "completed", "conclusion": "failure"}


def _notice(created, code=rd.UNKNOWN):
    return {"user": {"login": "github-actions[bot]"}, "created_at": created,
            "body": rd.marker("req-901", code) + "\nDestino del pedido"}


def test_owner_case_a_blocked_request_is_never_dispatched_again(tmp_path, monkeypatch):
    # Every sweep (each 10 minutes) reads the same issue and does not select it,
    # even with no T7 history at all and a route that changed.
    _, reads = _sweep(tmp_path, monkeypatch, ("lf-destino-saly", "lf-request-blocked"), [])
    monkeypatch.setattr(r1, "route_changed_since", lambda root, run: True)
    for _ in range(3):
        assert r1.select(root=tmp_path) is None
    assert "issues/901/comments" not in reads


def test_owner_case_removing_the_label_resumes_the_normal_path(tmp_path, monkeypatch):
    runs = [_failed_run("2026-12-27T10:00:00Z")]
    current, _ = _sweep(tmp_path, monkeypatch, ("LF-Destino-saly", "lf-request-blocked"), runs,
                        comments=[_notice("2026-12-27T10:01:00Z")])
    assert r1.select(root=tmp_path) is None
    current["issue"] = issue("lf-request-blocked")          # the owner removed the label
    assert r1.select(root=tmp_path) == "requests/req-901/request.md"
    # The resumed run counts normally afterwards: a new failure stops it again.
    runs.append(dict(_failed_run("2026-12-27T11:00:00Z"), id=101))
    assert r1.select(root=tmp_path) is None


def test_other_failures_still_hold_without_a_destination_notice(tmp_path, monkeypatch):
    runs = [_failed_run("2026-12-27T10:00:00Z")]
    _, reads = _sweep(tmp_path, monkeypatch, ("lf-request-blocked",), runs, comments=[])
    assert r1.select(root=tmp_path) is None
    assert reads.count("issues/901/comments") == 1


def test_a_notice_by_someone_else_does_not_release(tmp_path, monkeypatch):
    forged = dict(_notice("2026-12-27T10:01:00Z"), user={"login": "paulozterra"})
    _sweep(tmp_path, monkeypatch, ("lf-request-blocked",), [_failed_run("2026-12-27T10:00:00Z")],
           comments=[forged])
    assert r1.select(root=tmp_path) is None


def test_no_comment_read_without_the_blocked_label(tmp_path, monkeypatch):
    _, reads = _sweep(tmp_path, monkeypatch, (), [_failed_run("2026-12-27T10:00:00Z")])
    assert r1.select(root=tmp_path) is None
    assert "issues/901/comments" not in reads


# ------------------------------------------------------------------ CP3.6

def test_cp36_holds_a_request_with_a_late_label_without_any_effect(monkeypatch):
    from pilot.orchestrator import chain_lots
    effects = []
    monkeypatch.setattr(chain_lots, "lifecycle_api", lambda path: issue("LF-Destino-saly"))
    monkeypatch.setattr(chain_lots, "request_state", lambda request, api, **k: (api("issues/901"), "OPEN")[1])
    class Past(Exception):
        pass

    def completed(*a, **k):
        effects.append("completed")
        raise Past                                   # stop right after the gate
    monkeypatch.setattr(chain_lots, "completed_lots", completed)
    out = chain_lots.process_one_plan("req-901", {"lots": []}, {}, {}, SHA, "TRAIN", True, False,
                                      None, [])
    assert out == [{"request": "req-901", "status": "DESTINATION_HOLD", "reason_code": rd.CHANGED}]
    assert effects == []
    # Without the label the same sweep goes on past the gate.
    monkeypatch.setattr(chain_lots, "lifecycle_api", lambda path: issue())
    with pytest.raises(Past):
        chain_lots.process_one_plan("req-901", {"lots": []}, {}, {}, SHA, "TRAIN", True, False,
                                    None, [])
    assert effects == ["completed"]


# ------------------------------------------------------------------ wiring

def test_t7_workflow_filters_before_admission_and_fails_at_the_end():
    text = (ROOT / ".github/workflows/t7-request.yml").read_text()
    gate = text.index("request_destination.py \\\n              --t7-filter")
    assert text.index("--filter-admitted") < gate < text.index('if [ ! -s "$RUNNER_TEMP/t7-requests.txt" ]; then')
    assert gate < text.index("pilot/orchestrator/t7_entry.py")
    notice = text.index("--t7-notice")
    fail = text.index("Fail the run when the destination gate blocked a request")
    assert text.index("gh pr create") < notice < fail < text.index("Wake route watchdog even when T7 fails")


def test_route_error_catalog_names_the_codes():
    catalog = json.loads((ROOT / "pilot/ekb/route_error_catalog.json").read_text())
    text = json.dumps(catalog)
    for code in (rd.UNKNOWN, rd.MULTIPLE, rd.CHANGED, rd.INCOHERENT):
        assert code in text


def test_the_module_loads_alone_from_a_clean_copy(tmp_path):
    for rel in ("pilot/orchestrator/request_destination.py", "pilot/config/route_identity.py",
                "pilot/config/destinations.py", "pilot/config/destinations.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tmp_path / rel)
    done = subprocess.run([sys.executable, "-I", str(tmp_path / "pilot/orchestrator/request_destination.py"),
                           "--t7-notice", str(tmp_path / "none.txt")],
                          capture_output=True, text=True, timeout=60,
                          env={"GITHUB_REPOSITORY": "paulozterra/lf-programming-sandbox", "PATH": "/usr/bin:/bin"})
    assert done.returncode == 0 and "DESTINATION_NOTICE_NONE" in done.stdout


# ------------------------------------------------------------------ rehearsal

def _rehearsal():
    sys.path.insert(0, str(ROOT / "pilot/rehearsal"))
    import destination_gate_rehearsal as dg
    import route_rehearsal as rr
    return dg, rr


def test_destination_gate_is_a_rehearsal_kind_with_the_read_token_only(monkeypatch, tmp_path):
    dg, rr = _rehearsal()
    assert "destination-gate" in rr.KINDS
    assert "destination-gate" not in (rr.EXAMINER_KINDS + rr.CHROMIUM_KINDS + rr.SELECTOR_KINDS)
    text = (ROOT / ".github/workflows/route-rehearsal.yml").read_text()
    assert "t9-report, destination-gate]" in text
    seen = {}

    def execute(argv, cwd, env, timeout):
        seen.update(argv=argv, env=env)
        return {"rc": 0, "stdout_tail": "", "stderr_tail": ""}
    monkeypatch.setattr(rr, "execute", execute)
    value = rr.destination_gate_side(tmp_path, tmp_path, "job-read")
    assert seen["argv"][1] == "-I" and seen["argv"][2].endswith("destination_gate_rehearsal.py")
    assert seen["env"]["GH_TOKEN"] == "job-read"
    assert value["status"] == "REHEARSAL_DESTINATION_GATE_NO_REPORT"
    assert rr.side_stop("destination-gate", value) == ("REHEARSAL_DESTINATION_GATE_NO_REPORT", False)
    assert rr.side_stop("destination-gate", {"facts": {"status": "REHEARSAL_DESTINATION_GATE_DONE"}}) is None


def test_the_rehearsal_on_this_tree_and_on_a_tree_without_the_gate(monkeypatch, tmp_path):
    dg, _ = _rehearsal()
    reads = []

    def read_issue(repo, number, token):
        reads.append((repo, number))
        return {"number": number, "state": "closed", "labels": [{"name": "lf-request"}]}
    monkeypatch.setattr(dg, "read_issue", read_issue)
    facts = dg.rehearse(ROOT, "t")
    assert facts["gate"] == "PRESENT" and facts["api_calls"] == 2 and facts["writes_sent"] == 0
    assert reads == [("paulozterra/lf-programming-sandbox", 1571), ("paulozterra/lf-programming-sandbox", 1520)]
    for number in (1571, 1520):
        assert facts[f"{number}_as_read_t7"] == facts[f"{number}_as_read_cp36"] == "GOES_ON"
        assert facts[f"{number}_unknown_t7"] == facts[f"{number}_upper_t7"] == rd.UNKNOWN
        assert facts[f"{number}_multiple_t7"] == rd.MULTIPLE
        assert facts[f"{number}_upper_cp36"] == rd.CHANGED
    old = tmp_path / "old"
    (old / "pilot/config").mkdir(parents=True)
    shutil.copy2(ROOT / "pilot/config/route_identity.py", old / "pilot/config/route_identity.py")
    before = dg.rehearse(old, "t")
    assert before["gate"] == "ABSENT"
    assert {v for k, v in before.items() if k.endswith(("_t7", "_cp36"))} == {"GOES_ON"}


def test_the_rehearsal_reports_a_missing_token(tmp_path, monkeypatch):
    dg, _ = _rehearsal()
    monkeypatch.delenv("GH_TOKEN", raising=False)
    out = tmp_path / "out.json"
    assert dg.main(["x", str(ROOT), str(out)]) == 0
    assert json.loads(out.read_text())["status"] == "REHEARSAL_DESTINATION_GATE_NO_TOKEN"


def test_the_lesson_is_catalogued_and_reaches_no_builder_lot():
    sys.path.insert(0, str(ROOT / "pilot/ekb"))
    import route_ekb as r
    catalog, cfg = r.load_catalog(), r.load_config()
    code = "DESTINO_DEL_PEDIDO_NO_VALIDO"
    assert list(catalog)[-1] == code
    entry = catalog[code]
    assert set(entry) == set(catalog["BASE_NO_VERDE"]) and r._valid_tags(entry["aplicabilidad"])
    writable = {**r._writable(entry), "codigo": r.route_code(code), "evidencia": "CHG-1219"}
    assert r.validate_entry(writable, cfg)["codigo"] == "LF-ROUTE-DESTINO-DEL-PEDIDO-NO-VALIDO"
    before = {k: v for k, v in catalog.items() if k != code}
    for area, skills in (("FRONTEND", ["NEXTJS"]), ("BACKEND", ["SPRINGBOOT_EXP"]), ("DATA", ["FLYWAY_EXP"])):
        profile = r.lot_profile(area, skills)
        assert r.select_codes(catalog, profile) == r.select_codes(before, profile), area
