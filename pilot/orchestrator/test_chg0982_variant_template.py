"""CHG-0982 (owner, 15/12/2026): the examiner finds a registration variant's template.

CHG-0979 lets T26 re-derive the pages of a registered FRONTEND lot that never
ran; CP3.6 then registers the lot again as a variant (``req1364frontend22``,
t4_admission.registration_variant) and asks for its exam (#1380). The variant
has no template of its own: its template is the lot's
(``templates/req1364frontend2.task.json``). The examiner brief, the publisher,
the CHG-0961 reference gate, the queue and the exam-request closure now resolve
it through lot_recovery.public_task, with the same guarantee as a successor:
authorized on main, and only for the exact template version that produced it.

Real requests are read at a fixed commit (CHG-0972), never from the live tree;
synthetic edits are made on a disposable checkout of that commit.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from pilot import pinned_repo
from pilot.exam_issue_lifecycle import close_registered
from pilot.orchestrator import examiner_brief, examiner_queue as eq, lot_recovery, publish_exam
from pilot.orchestrator.exam_reference_gate import template_binding

REQUESTS, REGISTRATIONS, PLANS = pinned_repo.storage_roots()
ROOT = Path(__file__).resolve().parents[2]
# main once #1379 (CHG-0980) integrated the 4-page plan of req1364frontend2 and
# CP3.6 asked for the exam of its variant (#1380, blocked EXAMINER_BRIEF_MISSING)
MAIN_3E9295B = "3e9295b864eb4865185a4471dbca760260f60147"
REQUEST, LOT, LOT_TASK, VARIANT = "req-1364", "SOL-001", "req1364frontend2", "req1364frontend22"
SALY_PAGES = ["frontend/src/app/saly-inicio/page.tsx", "frontend/src/app/saly-login/page.tsx",
              "frontend/src/app/saly-recuperar/page.tsx", "frontend/src/lib/sbx-saly-login.ts"]
# version CP3.6 stamped in the key of #1380 (chain_lots.exam_key)
KEY_1380 = "aeebce955310bd864813f389c826890739b64ee1eec5b99f73fe668a23c7add0"


@pytest.fixture(scope="module")
def main_tree(tmp_path_factory) -> Path:
    return pinned_repo.checkout(tmp_path_factory.mktemp("pinned") / "main", MAIN_3E9295B, paths=None)


@pytest.fixture
def own_tree(tmp_path) -> Path:
    return pinned_repo.checkout(tmp_path / "main", MAIN_3E9295B, paths=None)


def _lot(root: Path, request: str, lot_id: str) -> dict:
    lots = json.loads((root / REQUESTS / request / "lots.json").read_text("utf-8"))["lots"]
    return next(lot for lot in lots if lot["id"] == lot_id)


def _template_rel(task: str, request: str = REQUEST) -> str:
    return f"{REQUESTS}/{request}/templates/{task}.task.json"


def _spec(root: Path, task: str = LOT_TASK) -> dict:
    return json.loads((root / _template_rel(task)).read_text("utf-8"))["task_spec"]


def _version(spec: dict) -> str:
    return hashlib.sha256((json.dumps(spec, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=True) + "\n").encode("utf-8")).hexdigest()


def _register(root: Path, task: str, template_path: str) -> None:
    (root / REGISTRATIONS / f"{task}.json").write_text(
        json.dumps({"task_name": task, "template_path": template_path}), "utf-8")


# ---------------------------------------------------------------- resolution

def test_variant_of_req1364_resolves_to_the_lot_template(main_tree):
    assert not (main_tree / _template_rel(VARIANT)).exists()
    assert lot_recovery.variant_original(main_tree, REQUEST, VARIANT) == LOT_TASK
    assert lot_recovery.public_task(main_tree, REQUEST, VARIANT) == LOT_TASK
    assert lot_recovery.public_task(main_tree, REQUEST, VARIANT, lot=LOT) == LOT_TASK
    assert sorted(_spec(main_tree)["write_path_patterns"]) == SALY_PAGES


@pytest.mark.parametrize("request_id,task,lot", [
    (REQUEST, LOT_TASK, None),             # the lot task itself
    (REQUEST, "req1364frontend23", None),  # not the suffix CP3.6 allocates next
    (REQUEST, "req1364frontend21", None),
    (REQUEST, VARIANT, "SOL-002"),         # another lot
    (REQUEST, "req1364backend12", None),   # SOL-002 is integrated (#1370)
    ("req-1005", VARIANT, None),           # another request's plan
    ("req-1226", "req1226frontend52", None),
])
def test_anything_else_is_not_a_variant(main_tree, request_id, task, lot):
    assert lot_recovery.variant_original(main_tree, request_id, task, lot=lot) is None
    if lot is None:
        assert lot_recovery.public_task(main_tree, request_id, task) == task


def test_owner_successor_is_resolved_as_before(main_tree):
    assert lot_recovery.public_task(main_tree, "req-1005", "req1005frontend22") == "req1005frontend2"
    assert lot_recovery.variant_original(main_tree, "req-1005", "req1005frontend22") is None


def test_registered_variant_must_keep_the_lot_template(own_tree):
    _register(own_tree, VARIANT, _template_rel(LOT_TASK))
    assert lot_recovery.public_task(own_tree, REQUEST, VARIANT) == LOT_TASK
    # the next one CP3.6 would allocate after it
    assert lot_recovery.variant_original(own_tree, REQUEST, "req1364frontend23") == LOT_TASK
    _register(own_tree, VARIANT, _template_rel("req1364backend1"))
    assert lot_recovery.variant_original(own_tree, REQUEST, VARIANT) is None
    assert lot_recovery.public_task(own_tree, REQUEST, VARIANT) == VARIANT


def test_integrated_or_unreadable_lot_has_no_variant(own_tree):
    implemented = own_tree / lot_recovery.IMPLEMENTED
    doc = json.loads(implemented.read_text("utf-8"))
    doc["entries"].append({"request": REQUEST, "lot": LOT})
    implemented.write_text(json.dumps(doc), "utf-8")
    assert lot_recovery.variant_original(own_tree, REQUEST, VARIANT) is None
    implemented.write_text("{", "utf-8")
    assert lot_recovery.variant_original(own_tree, REQUEST, VARIANT) is None
    assert lot_recovery.public_task(own_tree, REQUEST, VARIANT) == VARIANT


def test_binding_must_point_at_the_lot_template(own_tree):
    plan_path = own_tree / REQUESTS / REQUEST / "chain_plan.json"
    plan = json.loads(plan_path.read_text("utf-8"))
    for binding in plan["bindings"]:
        if binding["task_name"] == LOT_TASK:
            binding["template_path"] = _template_rel(VARIANT)
    plan_path.write_text(json.dumps(plan), "utf-8")
    assert lot_recovery.variant_original(own_tree, REQUEST, VARIANT) is None


def test_unregistered_lot_task_has_no_variant(own_tree):
    (own_tree / REGISTRATIONS / f"{LOT_TASK}.json").unlink()
    assert lot_recovery.variant_original(own_tree, REQUEST, VARIANT) is None


# ---------------------------------------------------------------- examiner brief

def test_variant_brief_has_the_four_pages_and_the_variant_identity(main_tree):
    lot = _lot(main_tree, REQUEST, LOT)
    assert sorted(lot["write_paths"]) == SALY_PAGES
    brief = examiner_brief.build_brief(main_tree, REQUEST, VARIANT, lot["write_paths"],
                                       lot["requirement_ids"], issue=1380)
    assert (brief["task"], brief["lot"], brief["area"]) == (VARIANT, LOT, "FRONTEND")
    assert sorted(brief["write_paths"]) == SALY_PAGES
    assert brief["publish"]["branch"] == f"exam/{VARIANT}"
    assert brief["publish"]["paths"] == [f"pilot/holdouts/{VARIANT}.oracle.json.age",
                                         f"pilot/holdouts/{VARIANT}.reference.json.age",
                                         f"{REQUESTS}/{REQUEST}/claude_meta/{VARIANT}.json"]
    assert brief["rules_without_text"] == []
    lot_brief = examiner_brief.build_brief(main_tree, REQUEST, LOT_TASK, lot["write_paths"],
                                           lot["requirement_ids"], issue=1380)
    for field in ("task", "publish"):
        brief.pop(field), lot_brief.pop(field)
    assert brief == lot_brief


def _cli_brief(code: Path, data: Path, out: Path, request: str, task: str, lot_id: str):
    lot = _lot(data, request, lot_id)
    done = subprocess.run(
        [sys.executable, str(code / "pilot/orchestrator/examiner_brief.py"), "--request", request,
         "--task", task, "--write-paths", json.dumps(lot["write_paths"]),
         "--requirement-ids", json.dumps(lot["requirement_ids"]), "--issue", "1",
         "--root", str(data), "--out", str(out)],
        capture_output=True, text=True, timeout=300)
    status = json.loads(done.stdout.strip().splitlines()[-1])
    files = {p.name: p.read_bytes() for p in sorted(out.glob("*"))} if out.is_dir() else {}
    return status["status"], status.get("detail"), files


@pytest.mark.parametrize("request_id,task,lot_id", [
    ("req-1005", "req1005frontend22", "SOL-001"),   # owner successor
    (REQUEST, LOT_TASK, LOT),                       # the lot task itself
    (REQUEST, "req1364backend1", "SOL-002"),        # an ordinary registered task
])
def test_other_briefs_are_byte_identical_to_main(main_tree, tmp_path, request_id, task, lot_id):
    before = _cli_brief(main_tree, main_tree, tmp_path / "main", request_id, task, lot_id)
    after = _cli_brief(ROOT, main_tree, tmp_path / "now", request_id, task, lot_id)
    assert before[0] == "EXAMINER_BRIEF_READY" and before[2]
    stripped = _without_ledger_cut2(after)
    assert stripped[:2] == before[:2]
    for name, raw in before[2].items():
        expected = json.loads(raw) if name.endswith(".json") else raw
        assert stripped[2][name] == expected, name
    assert set(stripped[2]) == set(before[2])


def _without_ledger_cut2(result):
    """Rule ledger cut 2 (owner decision 16/12/2026) adds one key to the brief
    and one section to its markdown, on purpose; everything else stays the
    brief CHG-0982 pinned, byte for byte."""
    status, detail, files = result
    out = dict(files)
    for name, raw in files.items():
        if name.endswith(".json"):
            value = json.loads(raw)
            assert set(value.pop("rule_coverage")) == {"requirement_ids", "reasons", "declaration"}
            out[name] = value
        elif name.endswith(".md"):
            text = raw.decode("utf-8").split("\n")
            start = text.index("## Cada regla del lote: un caso o la declaración de no examinable")
            end = next(i for i in range(start + 1, len(text)) if text[i].startswith("## "))
            out[name] = "\n".join(text[:start - 1] + text[end - 1:]).encode("utf-8")
    return status, detail, out


def test_main_code_blocked_the_variant_brief_and_now_it_is_ready(main_tree, tmp_path):
    before = _cli_brief(main_tree, main_tree, tmp_path / "main", REQUEST, VARIANT, LOT)
    assert before[:2] == ("EXAMINER_BRIEF_BLOCKED", f"EXAMINER_BRIEF_MISSING:{VARIANT}.task.json")
    after = _cli_brief(ROOT, main_tree, tmp_path / "now", REQUEST, VARIANT, LOT)
    assert after[0] == "EXAMINER_BRIEF_READY"
    assert sorted(json.loads(after[2]["brief.json"])["write_paths"]) == SALY_PAGES


# ---------------------------------------------------------------- publisher and CHG-0961 gate

def test_publisher_and_reference_gate_bind_the_variant_to_the_lot(main_tree):
    assert publish_exam.lot_row(main_tree, REQUEST, VARIANT)["id"] == LOT
    folder, lot, template = template_binding(main_tree, REQUEST, VARIANT)
    assert folder == main_tree / REQUESTS / REQUEST
    assert lot["id"] == LOT
    assert template["task_spec"] == _spec(main_tree)


# ---------------------------------------------------------------- examiner queue

def _issue(key: str | None, labels=("exam-request",), lot: dict | None = None) -> dict:
    lot = lot or {}
    body = ("Solicitud automática de examen independiente (T4).\n\n"
            f"- Pedido: `{REQUEST}`\n- Lote: `{LOT}`\n- Task ID: `{VARIANT}`\n"
            f"- Rutas de escritura: `{json.dumps(lot.get('write_paths', SALY_PAGES))}`\n"
            f"- REQ: `{json.dumps(lot.get('requirement_ids', ['REQ-SBX-X']))}`\n\n"
            f"<!-- LF_EXAM_REQUEST_TASK:{VARIANT} -->\n"
            + (f"<!-- {key} -->\n" if key else ""))
    return {"number": 1380, "state": "open", "title": f"EXAM_REQUEST: {VARIANT}",
            "user": {"login": eq.BOT}, "labels": [{"name": n} for n in labels], "body": body}


def _where(queue: dict) -> list[str]:
    return [name for name in ("pending", "blocked", "in_flight", "stale")
            if any(row["task"] == VARIANT for row in queue[name])]


def test_queue_takes_the_variant_only_with_the_key_of_the_current_template(main_tree):
    version = _version(_spec(main_tree))
    assert version == lot_recovery.template_spec_sha256(_spec(main_tree)) == KEY_1380
    key = f"LF_EXAM_REQUEST_KEY:{REQUEST}:{VARIANT}:{version}"
    lot = _lot(main_tree, REQUEST, LOT)
    assert _where(eq.build_queue([_issue(key, lot=lot)], [], root=main_tree)) == ["pending"]
    # #1380 today, and after the owner swaps examiner-blocked for exam-retry
    blocked = _issue(key, ("exam-request", "examiner-blocked"), lot)
    assert _where(eq.build_queue([blocked], [], root=main_tree)) == ["blocked"]
    retry = _issue(key, ("exam-request", "exam-retry"), lot)
    assert _where(eq.build_queue([retry], [], root=main_tree)) == ["pending"]
    for wrong in (None, f"LF_EXAM_REQUEST_KEY:{REQUEST}:{VARIANT}:{'0' * 64}",
                  f"LF_EXAM_REQUEST_KEY:{REQUEST}:{LOT_TASK}:{version}"):
        assert _where(eq.build_queue([_issue(wrong, lot=lot)], [], root=main_tree)) == ["stale"]


# ---------------------------------------------------------------- exam-request closure

class _API:
    def __init__(self):
        self.writes = []

    def call(self, method, path, data=None):
        if method == "GET" and path.startswith("/issues?state=open&labels=exam-request"):
            issue = _issue(None)
            issue["labels"] = [{"name": "exam-request"}]
            return [issue]
        if method in ("POST", "PATCH"):
            self.writes.append((method, path, data))
            return {}
        raise AssertionError(path)


def test_registering_the_variant_closes_its_exam_request(own_tree):
    _register(own_tree, VARIANT, _template_rel(LOT_TASK))
    api = _API()
    registered = f"{REGISTRATIONS}/{VARIANT}.json"
    with patch("pilot.orchestrator.request_lifecycle.require_open"):
        result = close_registered(api, "a" * 40, f"lf/native-registration/{VARIANT}-{'b' * 12}",
                                  lambda *args: registered, own_tree)
    assert result == "EXAM_ISSUE_CLOSED"
    assert [(m, p) for m, p, _ in api.writes] == [("POST", "/issues/1380/comments"),
                                                  ("PATCH", "/issues/1380")]
