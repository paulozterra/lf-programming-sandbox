"""CHG-1031: the programmer routine in the repo (continuity design CHG-1025, PR 4).

Rule 8: with no lot assigned to Claude (every request today) the queue and
the CP3.6 wake make zero calls and change nothing; the examiner's claim and
procedure keep working as before.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.orchestrator import examiner_claim
from pilot.orchestrator import programmer_assignment as pa
from pilot.orchestrator import programmer_claim as pc
from pilot.orchestrator import programmer_queue as pq
from pilot.orchestrator import programmer_wake as pw

T0 = 1_766_000_000
H = 3600
FB = "<!-- LF_NATIVE_VISIBLE_FEEDBACK:req777backend1:" + "a" * 40 + ":{n} -->"


def _iso(t):
    import datetime as dt
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tree(tmp_path: Path, *, claude=True) -> Path:
    root = tmp_path / "root"
    (root / "pilot/config").mkdir(parents=True)
    for name in (ROOT / "pilot/config").iterdir():
        if name.is_file():
            (root / "pilot/config" / name.name).write_bytes(name.read_bytes())
    folder = root / "pilot/runs/req-777"
    (folder / "proposal_requests").mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps({"stage": "LOTS_PLANNED"}))
    (folder / "request_meta.json").write_text(json.dumps({"issue": 777}))
    (folder / "proposal_requests/req777backend1.proposal-request.json").write_text(
        json.dumps({"task_name": "req777backend1", "lot_id": "BE-001"}))
    reg = root / "pilot/worker_v08/native_tasks/req777backend1.json"
    reg.parent.mkdir(parents=True)
    reg.write_text("{}")
    (root / "pilot/registry").mkdir(parents=True)
    (root / "pilot/registry/implemented.json").write_text(json.dumps({"entries": []}))
    if claude:
        src = "OWNER_LABEL:" + pa.OWNER_LABEL
        (folder / pa.FILE).write_text(json.dumps({
            "schema_version": pa.SCHEMA, "request_id": "req-777",
            "tasks": {"req777backend1": {"programmer": "claude", "lot_id": "BE-001",
                                         "since": "2026-12-17T19:00:00Z", "requested_by": "owner",
                                         "source": src}},
            "history": [{"task": "req777backend1", "from": "gpt", "to": "claude",
                         "at": "2026-12-17T19:00:00Z", "requested_by": "owner", "source": src}]}))
    return root


class Fake:
    def __init__(self, *, heads=None, comments=None, issues=None):
        self.heads = heads or {}
        self.comments = comments or []
        self.issues = issues if issues is not None else [{"number": 777, "labels": []}]
        self.reads, self.git_calls, self.labels = [], [], []

    def git(self, *args):
        self.git_calls.append(args)
        if args[0] == "log":
            return f"{T0}\n"
        if args[0] == "ls-remote":
            return "".join(f"{sha}\trefs/heads/{ref}\n" for ref, (sha, _) in self.heads.items()
                           if any(ref == p or (p.endswith("*") and ref.startswith(p[:-1])) for p in args[3:]))
        if args[0] == "fetch":
            return ""
        if args[0] == "show":
            times = {sha: t for sha, t in self.heads.values()}
            return "".join(f"{sha} {times[sha]}\n" for sha in args[3:])
        raise AssertionError(args)

    def read(self, path):
        self.reads.append(path)
        if "/issues?state=open" in path:
            return self.issues
        if "/comments?since=" in path:
            return self.comments
        raise AssertionError(path)


def _bot(body, t, cid=1):
    return {"id": cid, "user": {"login": "github-actions[bot]"}, "body": body, "created_at": _iso(t)}


def _owner(body, t, cid=2):
    return {"id": cid, "user": {"login": "owner"}, "body": body, "created_at": _iso(t)}


# --- Config -------------------------------------------------------------------

def test_config_holds_the_owner_decisions():
    cfg = pc.config()
    assert cfg["daily_attempt_cap"] == 12 and cfg["max_lots_at_once"] == 2 and cfg["exam_first"] is True
    assert cfg["wake_label"] == "lf-lot-ready" and cfg["owner_label"] == pa.OWNER_LABEL
    assert set(cfg["forbidden_env"]) == {"PILOT_HOLDOUT_AGE_KEY", "PILOT_PROTOTYPE_AGE_KEY"}
    assert cfg["git_identity"]["email"] == "programador-claude@lf-sandbox.invalid"
    assert cfg["github_identity"] == {"expected_login": None, "provisional": "owner"}


# --- Claim ----------------------------------------------------------------------

def test_claim_body_has_its_own_marker_not_the_examiners():
    text = pc.body("req777backend1", 2)
    assert text.endswith("<!-- LF_PROGRAMMER_CLAIM:req777backend1:2 -->")
    assert not text.lstrip().startswith(examiner_claim.CLAIM)


def test_first_claim_wins_and_second_loses():
    a = _owner(pc.body("req777backend1", 1), T0, 10)
    b = _owner(pc.body("req777backend1", 1), T0 + 30, 11)
    assert pc.decide([a, b], 10, "req777backend1", 1, 90) == "CLAIM_WON"
    assert pc.decide([a, b], 11, "req777backend1", 1, 90) == "CLAIM_LOST:10"


@pytest.mark.parametrize("rival", [
    _owner(pc.body("req777backend1", 1), T0 - 100 * 60, 9),       # outside the window
    _owner(pc.body("req777backend1", 2), T0 - 60, 9),             # another attempt
    _owner(pc.body("req777frontend1", 1), T0 - 60, 9),            # another task
    {"id": 9, "user": {"login": "someone"}, "body": pc.body("req777backend1", 1),
     "created_at": _iso(T0 - 60)},                                # another account
])
def test_rivals_that_do_not_count(rival):
    own = _owner(pc.body("req777backend1", 1), T0, 10)
    assert pc.decide([rival, own], 10, "req777backend1", 1, 90) == "CLAIM_WON"


def test_unverified_claims():
    own = _owner("hola", T0, 10)
    assert pc.decide([own], 10, "req777backend1", 1, 90) == "CLAIM_UNVERIFIED:NOT_A_CLAIM"
    assert pc.decide([], 10, "req777backend1", 1, 90) == "CLAIM_UNVERIFIED:OWN_CLAIM_NOT_LISTED"


# --- Queue ----------------------------------------------------------------------

def test_queue_without_claude_lots_is_zero_calls(tmp_path):
    fake = Fake()
    out = pq.build(_tree(tmp_path, claude=False), now=T0 + H, git=fake.git, gh_read=fake.read)
    assert out["pending"] == [] and fake.reads == [] and fake.git_calls == []


def test_ready_claude_lot_is_pending_with_attempt_one(tmp_path):
    fake = Fake()
    out = pq.build(_tree(tmp_path), now=T0 + H, git=fake.git, gh_read=fake.read)
    assert [(r["task"], r["attempt"], r["issue"]) for r in out["pending"]] == [("req777backend1", 1, 777)]
    # comments since the lot's registration or the start of the UTC day (quota), the earlier
    assert any(f"/comments?since={_iso(min(T0, T0 - T0 % 86400))}" in r for r in fake.reads)
    assert not any("exam-request" in r or "holdouts" in r for r in fake.reads)


def test_failed_attempt_makes_attempt_two(tmp_path):
    fake = Fake(heads={"lf/native-proposal/req777backend1": ("a" * 40, T0 + 600)},
                comments=[_bot(FB.format(n=1), T0 + 2 * H)])
    out = pq.build(_tree(tmp_path), now=T0 + 3 * H, git=fake.git, gh_read=fake.read)
    assert out["pending"][0]["attempt"] == 2


def test_push_after_the_verdict_waits_for_the_worker(tmp_path):
    fake = Fake(heads={"lf/native-proposal/req777backend1": ("b" * 40, T0 + 3 * H)},
                comments=[_bot(FB.format(n=1), T0 + 2 * H)])
    out = pq.build(_tree(tmp_path), now=T0 + 3 * H + 60, git=fake.git, gh_read=fake.read)
    assert out["pending"] == [] and out["waiting_verdict"][0]["head"] == "b" * 40


def test_rejected_push_is_ready_again(tmp_path):
    rejected = _bot("<!-- LF_NATIVE_PUSH_REJECTED:req777backend1:" + "b" * 40 + ":NATIVE_AUTHOR_MISMATCH -->",
                    T0 + H + 60)
    fake = Fake(heads={"lf/native-proposal/req777backend1": ("b" * 40, T0 + H)}, comments=[rejected])
    out = pq.build(_tree(tmp_path), now=T0 + 2 * H, git=fake.git, gh_read=fake.read)
    assert out["pending"][0]["attempt"] == 1


def test_active_claim_is_in_progress(tmp_path):
    fake = Fake(comments=[_owner(pc.body("req777backend1", 1), T0 + H)])
    out = pq.build(_tree(tmp_path), now=T0 + H + 20 * 60, git=fake.git, gh_read=fake.read)
    assert out["pending"] == [] and out["in_progress"][0]["task"] == "req777backend1"
    # a claim older than the window no longer holds the lot
    out = pq.build(_tree(tmp_path / "b"), now=T0 + H + 120 * 60, git=fake.git, gh_read=fake.read)
    assert out["pending"][0]["task"] == "req777backend1"


@pytest.mark.parametrize("comment,reason", [
    (_bot(FB.format(n=3), T0 + H), "ATTEMPTS_SPENT"),
    (_bot("<!-- LF_NATIVE_LOT_BLOCKED:worker:req777backend1:" + "c" * 40 + " -->", T0 + H), "LF_NATIVE_LOT_BLOCKED"),
])
def test_blocked_lots_are_never_pending(tmp_path, comment, reason):
    fake = Fake(comments=[comment])
    out = pq.build(_tree(tmp_path), now=T0 + 2 * H, git=fake.git, gh_read=fake.read)
    assert out["pending"] == [] and out["blocked"][0]["reason"] == reason


def test_exam_goes_first(tmp_path):
    fake = Fake(issues=[{"number": 777, "labels": []},
                        {"number": 900, "labels": [{"name": "exam-request"}]}])
    out = pq.build(_tree(tmp_path), now=T0 + H, git=fake.git, gh_read=fake.read)
    assert out["pending"] == [] and out["exam_first"] == {"pending_exams": 1}
    blocked_exam = Fake(issues=[{"number": 777, "labels": []},
                                {"number": 900, "labels": [{"name": "exam-request"},
                                                           {"name": "examiner-blocked"}]}])
    out = pq.build(_tree(tmp_path / "b"), now=T0 + H, git=blocked_exam.git, gh_read=blocked_exam.read)
    assert len(out["pending"]) == 1


def test_daily_cap_stops_with_one_notice_per_day(tmp_path):
    day = T0 - (T0 % 86400)
    claims = [_owner(pc.body("req777frontend1", 1), day + 60 * i, 100 + i) for i in range(12)]
    fake = Fake(comments=claims)
    out = pq.build(_tree(tmp_path), now=day + 13 * H, git=fake.git, gh_read=fake.read)
    assert out["quota"] == {"cap": 12, "used": 12, "exhausted": True} and out["pending"] == []
    assert out["notices"][0]["issue"] == 777 and "PROGRAMADOR_SIN_CUOTA" in out["notices"][0]["body"]
    sent = _bot(out["notices"][0]["body"], day + 13 * H)
    fake2 = Fake(comments=claims + [sent])
    assert pq.build(_tree(tmp_path / "b"), now=day + 13 * H + 60, git=fake2.git,
                    gh_read=fake2.read)["notices"] == []


def test_at_most_two_lots_at_once(tmp_path):
    root = _tree(tmp_path)
    fake = Fake(comments=[_owner(pc.body("req777backend1", 1), T0 + H)])
    cfg = dict(pc.config(), max_lots_at_once=1)
    out = pq.build(root, now=T0 + H + 60, git=fake.git, gh_read=fake.read, cfg=cfg)
    assert out["in_progress"] and out["pending"] == []


def test_closed_request_issue_is_not_queued(tmp_path):
    fake = Fake(issues=[])
    out = pq.build(_tree(tmp_path), now=T0 + H, git=fake.git, gh_read=fake.read)
    assert out["pending"] == []


# --- CP3.6 wake -----------------------------------------------------------------

class Labels:
    def __init__(self):
        self.calls = []

    def add(self, number, label):
        self.calls.append(("add", number, label))

    def remove(self, number, label):
        self.calls.append(("remove", number, label))


def _wake(root, issue, fake, labels, now, runs=None):
    return pw.step("req-777", issue, root=root, now=now, git=fake.git,
                   runs_listing=lambda: runs or {"workflow_runs": []},
                   add_label=labels.add, remove_label=labels.remove)


def test_wake_without_claude_lot_is_nothing(tmp_path, capsys):
    fake, labels = Fake(), Labels()
    assert _wake(_tree(tmp_path, claude=False), {"number": 777, "labels": []}, fake, labels, T0 + 60) == []
    assert labels.calls == [] and fake.git_calls == []
    assert "API_CALLS" not in capsys.readouterr().err


def test_wake_adds_the_label(tmp_path, capsys):
    fake, labels = Fake(), Labels()
    out = _wake(_tree(tmp_path), {"number": 777, "labels": []}, fake, labels, T0 + 60)
    assert out[0]["status"] == "PROGRAMMER_WAKE_LABELED" and labels.calls == [("add", 777, "lf-lot-ready")]
    assert "API_CALLS:CP36_PROGRAMMER:1" in capsys.readouterr().err


def test_wake_relabels_a_lot_until_the_label_is_newer_than_it(tmp_path):
    # CHG-1154: no 30-minute window; the label's last labeled event decides
    # (pilot/orchestrator/test_chg1154_wake_on_ready.py has the real case).
    issue = {"number": 777, "labels": [{"name": "lf-lot-ready"}]}
    older = [{"event": "labeled", "label": {"name": "lf-lot-ready"}, "created_at": _iso(T0 - 60)}]
    newer = [{"event": "labeled", "label": {"name": "lf-lot-ready"}, "created_at": _iso(T0 + 60)}]
    for now in (T0 + 60, T0 + 2 * H):
        fake, labels = Fake(), Labels()
        out = pw.step("req-777", issue, root=_tree(tmp_path / str(now)), now=now, git=fake.git,
                      runs_listing=lambda: {"workflow_runs": []}, add_label=labels.add,
                      remove_label=labels.remove, label_events=lambda n: older, issue_labels=lambda n: [])
        assert out[0]["status"] == "PROGRAMMER_WAKE_RELABELED"
        assert labels.calls == [("remove", 777, "lf-lot-ready"), ("add", 777, "lf-lot-ready")]
    fake, labels = Fake(), Labels()
    out = pw.step("req-777", issue, root=_tree(tmp_path / "b"), now=T0 + 2 * H, git=fake.git,
                  runs_listing=lambda: {"workflow_runs": []}, add_label=labels.add,
                  remove_label=labels.remove, label_events=lambda n: newer, issue_labels=lambda n: [])
    assert out[0]["status"] == "PROGRAMMER_WAKE_ALREADY_SIGNALED" and labels.calls == []


def test_wake_waits_while_the_worker_runs(tmp_path):
    fake = Fake(heads={"lf/native-proposal/req777backend1": ("a" * 40, T0 + 600)})
    runs = {"workflow_runs": [{"status": "in_progress",
                               "display_title": "lf-native-auto-lf/native-proposal/req777backend1-" + "a" * 40}]}
    labels = Labels()
    out = _wake(_tree(tmp_path), {"number": 777, "labels": []}, fake, labels, T0 + 900, runs)
    assert out[0]["status"] == "PROGRAMMER_WAKE_NOTHING_READY" and labels.calls == []


def test_chain_lots_wires_the_wake_isolated():
    text = (ROOT / "pilot/orchestrator/chain_lots.py").read_text()
    assert "programmer_wake_step(request, seen_issue.get(\"issue\"))" in text
    assert "PROGRAMMER_WAKE_FAILED" in text
    assert "require_open(request, lifecycle_api, root=ROOT)" in text.split("def programmer_wake_step")[1][:600]


# --- Environment --------------------------------------------------------------

SCRIPT = ROOT / "pilot/orchestrator/programmer_env.sh"


@pytest.mark.parametrize("name", ["PILOT_HOLDOUT_AGE_KEY", "PILOT_PROTOTYPE_AGE_KEY"])
def test_env_with_a_key_stops_without_printing_it(name):
    env = {k: v for k, v in os.environ.items() if k not in ("PILOT_HOLDOUT_AGE_KEY", "PILOT_PROTOTYPE_AGE_KEY")}
    env[name] = "AGE-SECRET-KEY-NOT-A-REAL-ONE"
    done = subprocess.run(["bash", str(SCRIPT), "check"], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and done.stderr.strip() == "PROGRAMMER_ENV_HAS_SECRET:" + name
    assert "AGE-SECRET" not in done.stdout + done.stderr


def test_env_without_keys_passes():
    env = {k: v for k, v in os.environ.items() if k not in ("PILOT_HOLDOUT_AGE_KEY", "PILOT_PROTOTYPE_AGE_KEY")}
    done = subprocess.run(["bash", str(SCRIPT), "check"], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and done.stdout.strip() == "PROGRAMMER_ENV_NO_SECRET"


def test_env_clone_leaves_out_exam_paths_and_branches():
    text = SCRIPT.read_text()
    assert "--filter=blob:none" in text and "--single-branch --branch main" in text
    assert "sparse-checkout set --no-cone" in text
    cfg = pc.config()
    assert cfg["sparse_excludes"] == ["/pilot/holdouts/", "/pilot/runs/*/claude_meta/"]
    assert "PROGRAMMER_ENV_NOT_READY:exam-branches" in text and "PROGRAMMER_IDENTITY_PROVISIONAL:owner" in text


# --- Procedures ---------------------------------------------------------------

def test_procedures_cross_their_never_lists():
    examiner = (ROOT / "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md").read_text()
    never = examiner.split("## Nunca")[1]
    for item in ("lf/native-proposal/*", "lf/native-precheck/*", "LF_NATIVE_VISIBLE_FEEDBACK", "LF_PROGRAMMER_CLAIM"):
        assert item in never
    programmer = (ROOT / "pilot/orchestrator/PROGRAMADOR_AUTOMATICO.md").read_text()
    never = programmer.split("## Nunca")[1]
    for item in ("pilot/holdouts/", "claude_meta", "exam-request", "exam/*", "EXAMINADOR_AUTOMATICO.md"):
        assert item in never
    assert "MODO_CONTINUO.md" in programmer and "CLAUDE_NATIVE" in programmer
    assert "programmer_claim.py" in programmer and "programmer_queue.py" in programmer
    assert "PROGRAMADOR_AUTOMATICO.md" not in examiner.split("## Nunca")[0]


def test_owner_guide_covers_environment_routine_and_handover():
    guide = (ROOT / "pilot/orchestrator/RUTINA_PROGRAMADOR.md").read_text()
    for item in ("LF programador", "Programador LF", "lf-lot-ready", "lf-programmer-claude",
                 "PILOT_HOLDOUT_AGE_KEY", "PILOT_PROTOTYPE_AGE_KEY", "programmer_env.sh",
                 "PROGRAMADOR_AUTOMATICO.md", "expected_login"):
        assert item in guide


def test_key_texts_say_the_examiner_needs_no_private_key():
    assert "decrypt back and compare bytes;" not in (ROOT / "pilot/orchestrator/publish_exam.py").read_text()
    assert "tienen la de los exámenes y no deben ver" not in (ROOT / "pilot/prototypes/README.md").read_text()
    assert "Worker y el examinador, que tienen la clave" not in (ROOT / "pilot/ux/README.md").read_text()
