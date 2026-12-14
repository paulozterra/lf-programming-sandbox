"""Owner decision 14/12/2026: a ficha may leave items for later (deferred).

The mark lives in the pinned ficha (decision_asof.json ``deferred``). What it
defers leaves the readback, so no stage sees it; the gaps it absorbed are
DIFERIDO, never BLOQUEA; an incoherent mark BLOQUEA a new request. A ficha
without the mark reads, analyses and packages exactly as before. The variants
below are built in tmp_path from a copy of the real ficha req-1323 pinned
(rule 8, CHG-0956: the live ficha is v6); the repository's fichas are never
changed.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from analysis.host import deferred_items as di
from analysis.host import req1323_ficha
from analysis.host.fixture_readback_host import FixtureHost
from analysis.host.run_a1_a8_fixture import run_f3

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "analysis/fixtures"
FIXTURES = req1323_ficha.fixtures()   # the fichas as req-1323 pinned them (rule 8, CHG-0956)
SALY = FIXTURES / "sbx_saly_login"
REQUEST = "modifica SBX-SALY-LOGIN"
MFA_RULE = "SBX-SALY-LOGIN-R-AUTH-MFA-BEFORE-SESSION"
MFA_STATE = "SBX-SALY-LOGIN-ST-MFA-REQUIRED"
MFA_RESPONSE = {"operation": "POST /api/saly/auth/login", "http_status": 200, "outcome": "MFA_REQUIRED"}
LOCKOUT = "SBX-SALY-LOGIN-P-LOCKOUT"


def entry(leaves: dict, code: str = "DIFERIDO:SBX-SALY-LOGIN:MFA", **extra) -> dict:
    return {"code": code, "topic": "Segundo factor (MFA)", "defined_by": "ANALISIS",
            "owner_decision_date": "2026-12-14",
            "reason": "Análisis define la verificación del código en un pedido posterior.",
            "leaves_out": leaves, **extra}


MFA = {"rules": [MFA_RULE], "states": [MFA_STATE], "responses": [MFA_RESPONSE]}


def variant(tmp_path: Path, deferred, *, resolve: bool = False) -> Path:
    """A copy of the real ficha with a deferred list, re-pinned (tmp only)."""
    folder = tmp_path / "analysis/fixtures/sbx_saly_login"
    shutil.copytree(SALY, folder)
    asof = json.loads((folder / di.FILE).read_text("utf-8"))
    asof[di.KEY] = deferred
    (folder / di.FILE).write_text(json.dumps(asof, ensure_ascii=False, indent=2) + "\n", "utf-8")
    if resolve:
        policies = json.loads((folder / "policies.json").read_text("utf-8"))
        for obj in policies["policy_objects"]:
            if obj["policy_code"] == LOCKOUT:
                obj["parameters"].update(lock_seconds=900, max_failed_attempts=5)
        (folder / "policies.json").write_text(json.dumps(policies, ensure_ascii=False), "utf-8")
        for name, key, field in (("effective_rules.json", "rules", "config"),
                                 ("direct_rules.json", "valor_config", "valor_config")):
            doc = json.loads((folder / name).read_text("utf-8"))
            for row in doc[key]:
                if row["code"] == "SBX-SALY-LOGIN-R-DATA-ACCOUNTS":
                    for seed in row[field]["schema"]["seed"]:
                        seed.setdefault("password_hash_source", "app.saly.auth.default-password-bcrypt")
            (folder / name).write_text(json.dumps(doc, ensure_ascii=False), "utf-8")
    pin = json.loads((folder / "SOURCE_PIN.json").read_text("utf-8"))
    for row in pin["files"]:
        row["sha256"] = hashlib.sha256((folder / row["file"]).read_bytes()).hexdigest()
    (folder / "SOURCE_PIN.json").write_text(json.dumps(pin, indent=2) + "\n", "utf-8")
    return folder


def problems(folder: Path) -> list[tuple[str, str]]:
    host = FixtureHost(folder)
    host.read_all(REQUEST)
    return [(p["motive"], p["item"]) for p in host.deferred["problems"]]


@pytest.mark.parametrize("folder", sorted(p for p in FIXTURES.iterdir() if (p / "SOURCE_PIN.json").is_file()),
                         ids=lambda p: p.name)
def test_no_current_ficha_defers_anything(folder):
    """Rule 8: no ficha a historical request pinned has the mark, so nothing
    changes (the fichas as of req-1323's pin; v6 is the first with the mark)."""
    data = {di.FILE: json.loads((folder / di.FILE).read_text("utf-8"))} if (folder / di.FILE).is_file() else {}
    assert di.declared(data) == []
    assert di.apply(data, folder.name) == (data, None)


def test_saly_login_v6_defers_only_the_second_factor_coherently():
    """CHG-0956: the live ficha v6 (owner decision 14/12/2026) carries the mark;
    it is coherent and leaves only the second factor out."""
    host = FixtureHost(LIVE / "sbx_saly_login")
    data = host.read_all(REQUEST)
    assert host.deferred["problems"] == []
    assert [d["code"] for d in host.deferred["items"]] == ["DIFERIDO:SBX-SALY-LOGIN:MFA"]
    kept = {k: v for k, v in data.items() if k not in (di.FILE, "semantic_signals.json")}
    text = json.dumps(kept, ensure_ascii=False)
    assert MFA_RULE not in text and MFA_STATE not in text and "MFA_REQUIRED" not in text


def test_without_the_mark_the_readback_is_the_same_object():
    data = {di.FILE: {"state": "UNKNOWN"}, "effective_rules.json": {"rules": []}}
    assert di.apply(data, "X")[0] is data


def test_mfa_deferred_leaves_the_readback_and_is_coherent(tmp_path):
    host = FixtureHost(variant(tmp_path, [entry(MFA)]))
    data = host.read_all(REQUEST)
    assert host.deferred["problems"] == []
    kept = {k: v for k, v in data.items() if k not in (di.FILE, "semantic_signals.json")}
    text = json.dumps(kept, ensure_ascii=False)
    assert MFA_RULE not in text and MFA_STATE not in text and "MFA_REQUIRED" not in text
    assert MFA_RULE in json.dumps(host.raw, ensure_ascii=False)   # the pinned bytes are untouched


def test_mfa_gap_is_diferido_and_the_lockout_still_stops(tmp_path):
    result = run_f3(fixtures=variant(tmp_path, [entry(MFA)]), request=REQUEST, decision_gate=True)
    codes = [d["code"] for d in result["ficha_decisions_pending"]]
    assert not any(MFA_RULE in c for c in codes)
    assert f"REQUIRES_DECISION:SBX-SALY-LOGIN:{LOCKOUT}#lock_seconds" in codes
    assert result["a8"]["decision"] == "REQUIRES_DECISION"
    rules = {r["rule_code"] for r in result["stages"]["A3"]["policy_scope_clear_rule_candidates"]}
    assert MFA_RULE not in rules
    [item] = result["deferred_items"]
    assert item["code"] == "DIFERIDO:SBX-SALY-LOGIN:MFA" and item["defined_by"] == "ANALISIS"
    assert item["covers"] == [{"code": f"FICHA_INCOMPLETA:SBX-SALY-LOGIN:{MFA_RULE}#sandbox_policy:valor_pendiente",
                               "severity_without_deferral": "BLOQUEA"}]


def test_same_deferred_items_with_and_without_the_gate(tmp_path):
    folder = variant(tmp_path, [entry(MFA)])
    gated = run_f3(fixtures=folder, request=REQUEST, decision_gate=True)
    plain = run_f3(fixtures=folder, request=REQUEST)
    assert gated["deferred_items"] == plain["deferred_items"]
    assert "ficha_decisions_pending" not in plain


def test_resolved_variant_has_no_decision(tmp_path):
    result = run_f3(fixtures=variant(tmp_path, [entry(MFA)], resolve=True), request=REQUEST,
                    decision_gate=True)
    assert result["ficha_decisions_pending"] == []
    assert result["a8"]["decision"] != "REQUIRES_DECISION"


def test_deferring_mfa_but_leaving_its_response_blocks(tmp_path):
    folder = variant(tmp_path, [entry({"rules": [MFA_RULE], "states": [MFA_STATE]})])
    assert problems(folder) == [("depende_de_diferido", "MFA_REQUIRED")]
    result = run_f3(fixtures=folder, request=REQUEST, decision_gate=True)
    blocked = [d for d in result["ficha_decisions_pending"] if d["classification"] == di.CLASSIFICATION]
    assert [d["code"] for d in blocked] == [
        "REQUIRES_DECISION:SBX-SALY-LOGIN:DIFERIDO-MFA#depende_de_diferido/MFA_REQUIRED"]
    assert blocked[0]["origin"]["ficha_path"].startswith("ficha:")


def test_something_left_that_names_a_deferred_item_blocks(tmp_path):
    folder = variant(tmp_path, [entry({"errors": ["SBX-SALY-LOGIN-E-LOCKED"]}, code="DIFERIDO:SBX-SALY-LOGIN:LOCK")])
    assert ("referencia_a_diferido", "SBX-SALY-LOGIN-E-LOCKED") in problems(folder)


def test_a_code_the_ficha_does_not_have_blocks(tmp_path):
    folder = variant(tmp_path, [entry({**MFA, "rules": [MFA_RULE, "SBX-SALY-LOGIN-R-NOPE"],
                                       "responses": [MFA_RESPONSE, {**MFA_RESPONSE, "http_status": 418}]})])
    assert problems(folder) == [("codigo_inexistente", "POST /api/saly/auth/login 418 MFA_REQUIRED"),
                                ("codigo_inexistente", "SBX-SALY-LOGIN-R-NOPE")]


def test_an_l1_minimum_cannot_be_deferred(tmp_path):
    # The accounts rule cites STD-DB-01..09 (STD-DB-06 and -08 are non-waivable).
    folder = variant(tmp_path, [entry({"rules": ["SBX-SALY-LOGIN-R-DATA-ACCOUNTS"]}, code="DIFERIDO:SBX-SALY-LOGIN:DATA"),
                                entry({**MFA, "rules": [MFA_RULE, "STD-SEC-01"]})])
    found = problems(folder)
    assert ("minimo_l1", "STD-DB-06") in found and ("minimo_l1", "STD-DB-08") in found
    assert ("minimo_l1", "STD-SEC-01") in found
    assert "STD-SEC-01" in di.l1_minimums() and "STD-DB-06" in di.l1_minimums()
    assert "STD-DB-01" not in di.l1_minimums()   # an L2 default can be deferred


@pytest.mark.parametrize("bad,field", [
    ({"defined_by": "GPT"}, "defined_by"),
    ({"owner_decision_date": "14/12/2026"}, "owner_decision_date"),
    ({"code": "DIFERIDO:OTRA-PANTALLA:MFA"}, "code"),
    ({"leaves_out": {"rules": []}}, "leaves_out"),
    ({"leaves_out": {"policies": ["X"]}}, "leaves_out"),
    ({"extra": 1}, "extra"),
])
def test_an_invalid_entry_blocks_and_defers_nothing(tmp_path, bad, field):
    host = FixtureHost(variant(tmp_path, [{**entry(MFA), **bad}]))
    data = host.read_all(REQUEST)
    assert ("diferido_invalido", field) in [(p["motive"], p["item"]) for p in host.deferred["problems"]]
    assert host.deferred["items"] == []
    assert MFA_RULE in json.dumps(data["effective_rules.json"], ensure_ascii=False)


def test_decisions_and_summaries_are_pure():
    report = {"screen": "S", "items": [], "problems": [
        {"entry": "DIFERIDO:S:T", "motive": "minimo_l1", "item": "STD-SEC-01", "path": "ficha:x"}]}
    [d] = di.decisions(report)
    assert d["code"] == "REQUIRES_DECISION:S:DIFERIDO-T#minimo_l1/STD-SEC-01"
    assert d["classification"] == "FICHA_DIFERIDO_INCOHERENTE" and "mínimo L1" in d["question"]
    assert di.decisions(None) == [] and di.package_items(None) == [] and di.summary(None) == []
    item = {**entry(MFA), "covers": [{"code": "G", "severity_without_deferral": "BLOQUEA"}]}
    [row] = di.summary([item])
    assert row["leaves_out"] == [f"ficha:states/{MFA_STATE}",
                                 "response:POST /api/saly/auth/login 200 MFA_REQUIRED", f"rule:{MFA_RULE}"]
    assert row["covers"] == ["G"]
    assert di.tokens([item]) == sorted([MFA_RULE, MFA_STATE, "MFA_REQUIRED"])
    assert any("fuera de alcance" in line for line in di.markdown([item], "Lead"))
