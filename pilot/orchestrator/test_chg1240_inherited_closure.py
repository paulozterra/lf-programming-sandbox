"""CHG-1240: the closure lists each inherited audit defect. SHADOW shows it,
ENFORCED does not close with one neither proved nor accepted by the owner."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
for entry in (str(ROOT), str(ROOT / "pilot" / "worker_v08")):
    if entry not in sys.path:
        sys.path.insert(0, entry)
from pilot.audit import build_input                                          # noqa: E402
from pilot.orchestrator import inherited_closure as ic                       # noqa: E402
from pilot.orchestrator import inherited_defects as ind                      # noqa: E402
from pilot.orchestrator import pg37_evidence, rule_ledger                    # noqa: E402
from pilot.orchestrator.lifecycle_test_support import evidence_fixture       # noqa: E402
from pilot.orchestrator.test_chg0911_rule_ledger_closure import (            # noqa: E402
    SHA, SLUG, TASK, _reconcile, _request)

FILE, RULE = "a/X.java", "R-CASE"
PROVED, NOEX, OPEN = "req-1:F-A", "req-1:F-B", "req-1:F-C"
CLOSED = {"SOL-001": TASK}


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


def _inherit(root, mode, *, listed=True, closures=(), lot_files=(FILE,)):
    folder = _request(root)
    reuse = json.loads((folder / "reuse_assessment.json").read_text())
    registry = root / "pilot/registry/finding_closures.json"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(closures if isinstance(closures, str) else json.dumps(
        {"schema_version": "T7_FINDING_CLOSURES_V3", "closures": list(closures)}))
    _git(root, "init", "-q")
    _git(root, "add", "pilot/registry")
    _git(root, "commit", "-qm", "x")
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()
    reuse["finding_policy"] = {"cutoff_commit": head, "open_defects": [
        {"finding": f, "rule_code": RULE, "file": FILE, "area": "BACKEND"} for f in (PROVED, NOEX, OPEN)]
        + [{"finding": "rollback-debt:F-X", "rule_code": RULE, "file": FILE, "area": "BACKEND"}]}
    if mode:
        reuse[ind.KEY] = {"version": ind.VERSION, "mode": mode}
    (folder / "reuse_assessment.json").write_text(json.dumps(reuse))
    lots = json.loads((folder / "lots.json").read_text())
    lots["lots"][0]["write_paths"] = list(lot_files)
    (folder / "lots.json").write_text(json.dumps(lots))
    if listed:
        path = folder / "claude_meta" / (TASK + ".json")
        path.write_text(json.dumps({**json.loads(path.read_text()), ind.KEY: [
            {"finding": PROVED, "state": "CASO"},
            {"finding": NOEX, "state": "NO_EXAMINABLE", "reason": "SOLO_LECTURA_DE_CODIGO"},
            {"finding": OPEN, "state": "SIN_CASO"}]}))
    return folder


def _risk(finding, rule=RULE, review_by="2099-01-01"):
    return {"finding": finding, "rule_code": rule, "resolution": "ACCEPTED_RISK", "justification": "se acepta",
            "reopen_if": "cambia", "review_by": review_by, "approved_by": "owner", "approved_on": "2020-01-01"}


def _states(ledger):
    return {r["finding"]: r["state"] for r in ledger[ind.KEY]["defects"]}


def test_shadow_lists_every_defect_and_closes(tmp_path):
    folder = _inherit(tmp_path, "SHADOW")
    ledger = rule_ledger.closing(tmp_path, SLUG, CLOSED)
    assert _states(ledger) == {PROVED: "PROBADO", NOEX: "NO_EXAMINABLE:SOLO_LECTURA_DE_CODIGO",
                               OPEN: "ABIERTO:SIN_CASO"}      # the rollback debt is not an audit defect
    assert ledger["closure_pending"] == []
    result, _ = _reconcile(tmp_path, folder)
    assert result["status"] == "CHAIN_COMPLETE_DRAFT"
    state = json.loads((folder / "state.json").read_text())
    assert rule_ledger.valid_snapshot(state["rule_ledger"])
    text = pg37_evidence.render(SLUG, [evidence_fixture(SLUG, "SOL-001", SHA)], state["rule_ledger"])
    assert "Sin probar ni aceptar: 2 de 3. Modo aviso" in text and f"| {OPEN} | {RULE} | SOL-001 |" in text
    focus = [f["reason"] for f in build_input.audit_focus(folder) if f["rule_code"] == RULE]
    assert focus == [ic.FOCUS_REASON + ":" + NOEX, ic.FOCUS_REASON + ":" + OPEN]


def test_enforced_does_not_close_until_proved_or_accepted(tmp_path):
    folder = _inherit(tmp_path / "a", "ENFORCED", closures=[_risk(NOEX)])
    result, drafted = _reconcile(tmp_path / "a", folder)
    assert result["status"] == "CHAIN_COMPLETE_LEDGER_PENDING" and drafted == []
    assert result["pending_rules"] == [RULE] and result["pending_inherited_defects"] == [OPEN]
    folder = _inherit(tmp_path / "b", "ENFORCED", closures=[_risk(NOEX), _risk(OPEN)])
    assert _reconcile(tmp_path / "b", folder)[0]["status"] == "CHAIN_COMPLETE_DRAFT"
    assert _states(rule_ledger.closing(tmp_path / "b", SLUG, CLOSED))[OPEN] == (
        "ACEPTADO_POR_EL_OWNER:ACCEPTED_RISK")


@pytest.mark.parametrize("row", [_risk(OPEN, rule="R-OTHER"), _risk(OPEN, review_by="2020-02-01")])
def test_an_acceptance_of_another_rule_or_expired_does_not_count(tmp_path, row):
    _inherit(tmp_path, "ENFORCED", closures=[row])
    assert _states(rule_ledger.closing(tmp_path, SLUG, CLOSED))[OPEN] == "ABIERTO:SIN_CASO"


@pytest.mark.parametrize("extra, integrated, why", [
    ({"listed": False}, CLOSED, "EXAMEN_SIN_LISTA_DE_DEFECTOS"),
    ({}, {}, "LOTE_NO_INTEGRADO"),
    ({"lot_files": ("a/Y.java",)}, CLOSED, "SIN_LOTE")])
def test_what_nobody_proved_is_open(tmp_path, extra, integrated, why):
    _inherit(tmp_path, "SHADOW", **extra)
    assert set(_states(rule_ledger.closing(tmp_path, SLUG, integrated)).values()) == {"ABIERTO:" + why}


def test_an_unreadable_registry_never_stops_a_shadow_closure(tmp_path):
    _inherit(tmp_path / "a", "SHADOW", closures="{")
    ledger = rule_ledger.closing(tmp_path / "a", SLUG, CLOSED)
    assert ledger[ind.KEY]["problem"] == ic.UNREADABLE_REGISTRY and ledger["closure_pending"] == []
    assert rule_ledger.valid_snapshot(rule_ledger.snapshot(ledger))
    _inherit(tmp_path / "b", "ENFORCED", closures="{")
    with pytest.raises(ValueError, match="CIERRES_HALLAZGOS_INVALIDO"):
        rule_ledger.closing(tmp_path / "b", SLUG, CLOSED)


def test_a_request_without_the_policy_closes_as_before(tmp_path):
    folder = _inherit(tmp_path, None)
    snap = rule_ledger.snapshot(rule_ledger.closing(tmp_path, SLUG, CLOSED))
    assert set(snap) == {"schema_version", "rules", "closure_pending", "audit_focus"}
    assert "Defectos heredados" not in "\n".join(pg37_evidence.render_ledger(snap))
    assert _reconcile(tmp_path, folder)[0]["status"] == "CHAIN_COMPLETE_DRAFT"


def test_a_malformed_list_is_not_a_valid_snapshot(tmp_path):
    _inherit(tmp_path, "SHADOW")
    snap = rule_ledger.snapshot(rule_ledger.closing(tmp_path, SLUG, CLOSED))
    snap[ind.KEY]["defects"][0]["state"] = "CERRADO"
    assert not rule_ledger.valid_snapshot(snap)
