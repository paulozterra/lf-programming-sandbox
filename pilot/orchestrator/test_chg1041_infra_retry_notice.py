"""CHG-1041: one short line on the request issue per automatic relaunch."""
import json
from pathlib import Path

from pilot.orchestrator import chain_lots
from pilot.orchestrator import infra_retry_notice as notice

ROOT = Path(__file__).resolve().parents[2]
REPO = "paulozterra/lf-programming-sandbox"
TASK = "req1426backend3"
SHA = "c4ead05ca3893b0b9c4f53a07cd1d8be0a413b19"
TITLE = f"lf-native-infra-retry-{TASK}-{SHA}"
STEP = "Checkout trusted main control code"


def listing(*rows):
    return {"workflow_runs": [dict(id=i, display_title=t) for i, t in rows]}


def test_real_case_line():
    text = notice.body(repo=REPO, key=f"{TASK}:{SHA}", step=STEP, original_run_id=50377212738,
                       new_run_id=50381322462, title=TITLE)
    assert text.splitlines() == [
        f"<!-- LF_INFRA_RETRY:{TASK}:{SHA} -->",
        "Relanzamiento automático por infraestructura (sin cobrar intento): falló "
        "«Checkout trusted main control code» en "
        f"https://github.com/{REPO}/actions/runs/50377212738; nueva corrida: "
        f"https://github.com/{REPO}/actions/runs/50381322462."]
    pending = notice.body(repo=REPO, key="k", step=STEP, original_run_id=1, new_run_id=None, title=TITLE)
    assert f"nueva corrida: `{TITLE}` (todavía sin número)." in pending


def test_new_run_lookup_waits_a_little_and_matches_the_exact_title():
    answers = [listing(), listing((5, TITLE), (90, "other")), listing((90, TITLE))]
    reads, sleeps = [], []
    def read(path):
        reads.append(path)
        return answers[len(reads) - 1]
    found = notice.find_new_run(read, workflow="worker-native.yml", title=TITLE, after_id=10,
                                sleep=sleeps.append)
    assert found == 90 and sleeps == [4, 8] and len(reads) == 3
    assert reads[0] == "actions/workflows/worker-native.yml/runs?event=workflow_dispatch&per_page=20"
    reads.clear()
    assert notice.find_new_run(lambda p: reads.append(p) or listing(), workflow="w.yml", title=TITLE,
                               after_id=1, sleep=lambda s: None) is None
    assert len(reads) == notice.TRIES


def test_announce_writes_even_without_the_new_number():
    posted = []
    def broken(path):
        raise ValueError("listing")
    out = notice.announce(repo=REPO, issue=1426, key="k", step=STEP, original_run_id=1,
                          workflow="worker-native.yml", title=TITLE, read=broken,
                          comment=lambda n, b: posted.append((n, b)), sleep=lambda s: None)
    assert out["status"] == "INFRA_RETRY_NOTICE_POSTED" and out["new_run_id"] is None
    assert posted[0][0] == 1426 and "(todavía sin número)" in posted[0][1]


def _dispatched():
    return {"status": "NATIVE_INFRA_RETRY_DISPATCHED", "task": TASK, "proposal_sha": SHA,
            "source_run_id": 50377212738, "failed_step": STEP}


def test_chain_lots_writes_one_line_per_t21_relaunch(monkeypatch):
    commands, opened = [], []
    monkeypatch.setattr(chain_lots, "run", lambda *a, **k: commands.append(a) or "")
    monkeypatch.setattr(chain_lots, "github_api_raw",
                        lambda path: json.dumps(listing((50381322462, TITLE))))
    monkeypatch.setattr(chain_lots, "require_open", lambda req, api, root: opened.append(req))
    monkeypatch.setattr(chain_lots.time, "sleep", lambda s: None)
    other = {"status": "REQUEST_CLOSED", "task": "x"}
    out = chain_lots.announce_native_infra_retries([other, _dispatched()], {TASK: {"req-1426"}})
    assert out[:2] == [other, _dispatched()]          # T21 outcomes untouched
    assert out[2] == {"status": "INFRA_RETRY_NOTICE_POSTED", "key": f"{TASK}:{SHA}", "issue": 1426,
                      "source_run_id": 50377212738, "new_run_id": 50381322462}
    assert opened == ["req-1426"]                      # live check right before writing
    assert len(commands) == 1 and commands[0][:6] == ("gh", "issue", "comment", "1426", "--repo", REPO)
    assert "50381322462" in commands[0][-1] and STEP in commands[0][-1]


def test_chain_lots_notice_never_blocks_the_relaunch(monkeypatch):
    monkeypatch.setattr(chain_lots, "github_api_raw", lambda path: json.dumps(listing()))
    monkeypatch.setattr(chain_lots.time, "sleep", lambda s: None)
    def closed(req, api, root):
        raise chain_lots.ChainBlocked("REQUEST_NOT_OPEN")
    monkeypatch.setattr(chain_lots, "require_open", closed)
    out = chain_lots.announce_native_infra_retries([_dispatched()], {TASK: {"req-1426"}})
    assert out[0] == _dispatched() and out[1]["status"] == "INFRA_RETRY_NOTICE_FAILED"
    out = chain_lots.announce_native_infra_retries([_dispatched()], {TASK: {"req-1", "req-2"}})
    assert out[1] == {"task": TASK, "status": "INFRA_RETRY_NOTICE_SKIPPED", "reason": "REQUEST_UNRESOLVED"}
    assert chain_lots.announce_native_infra_retries([], {}) == []


def test_chain_lots_wires_the_notice_to_t21():
    text = (ROOT / "pilot/orchestrator/chain_lots.py").read_text()
    phase = text.split('            ("T20_NATIVE_INFRA",\n')[1][:400]
    assert phase.lstrip().startswith("lambda: announce_native_infra_retries(retry_native_infra(")
    assert 'p2_shadow("T20_NATIVE_INFRA", attempt_task_live)), owners)),' in phase
