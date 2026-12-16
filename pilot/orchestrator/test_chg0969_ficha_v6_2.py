"""CHG-0969: the ficha sbx_saly_login v6.2, uploaded as delivered.

It carries the v6.1 change (the rule SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES
follows the profile v1.1: parameters are read with ``@Value`` and the ficha's
value as fallback; the Spring properties file is changed only if the lot may
write it), so a NEW request of the Saly login has no obligation out of the
lots' write scope (CHG-0967). The v6.2 also states the lockout as the B2B
precedent does: the failures already stored are counted before the password is
checked, and the failure that completes the threshold still answers 401.
req-1338 is historical: its analysis keeps the v6 pins (rule 8).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from analysis.host import technical_profile as tp
from pilot import pinned_repo
from pilot.orchestrator import write_scope as ws

ROOT = Path(__file__).resolve().parents[2]
SALY = ROOT / "analysis/fixtures/sbx_saly_login"
RULE = "SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES"
V1 = "analysis/profile/sandbox_technical_profile_v1.json"
# v6 (CHG-0956), as req-1338's analysis pinned them.
V6 = {"direct_rules.json": "3eee376180b6a55d776affdb4849683d56d7ab5483df072d91f871893a2eb7bc",
      "effective_rules.json": "4e345bcdce8c80bdb5c48c4b2c10c3c9277afb1cf1ec8a35f286c07fdf216f01"}
V6_WHERE = ("application.properties, sin literales en el código; las pruebas los fijan con "
            "@SpringBootTest(properties=...) (P2.1)")


def _json(path: Path):
    return json.loads(path.read_text("utf-8"))


def _live_where() -> str:
    rules = [r for r in _json(SALY / "effective_rules.json")["rules"] if r.get("code") == RULE]
    assert len(rules) == 1
    return rules[0]["config"]["where"]


def test_every_file_matches_its_source_pin():
    pin = _json(SALY / "SOURCE_PIN.json")
    for entry in pin["files"]:
        assert hashlib.sha256((SALY / entry["file"]).read_bytes()).hexdigest() == entry["sha256"]
    sha = {e["file"]: e["sha256"] for e in pin["files"]}
    assert all(sha[name] != old for name, old in V6.items())


def test_the_rule_names_no_file_in_both_rule_files():
    where = _live_where()
    assert ws.file_tokens(where) == [] and "application.properties" not in where
    direct = _json(SALY / "direct_rules.json")["valor_config"]
    assert [r["valor_config"]["where"] for r in direct if r.get("code") == RULE] == [where]


def _req1338_as_new():
    """req-1338's package with the rule as the live ficha now states it."""
    # CHG-0972: req-1338 as on main at 7e5c611, never the live tree.
    folder = "pilot/runs/req-1338"
    text = pinned_repo.show(f"{folder}/analysis.json", pinned_repo.MAIN_7E5C611).decode("utf-8")
    old, new = (json.dumps(x, ensure_ascii=False)[1:-1] for x in (V6_WHERE, _live_where()))
    assert text.count(old) >= 1
    return (json.loads(text.replace(old, new)),
            pinned_repo.read_json(f"{folder}/lots.json", pinned_repo.MAIN_7E5C611))


def test_a_new_saly_request_has_no_obligation_out_of_scope():
    package, lots = _req1338_as_new()
    profile = _json(ROOT / tp.PATH)
    assert ws.decisions("SBX-SALY-LOGIN", ws.obligations(profile, tp.PATH, package, lots)) == []


def test_with_the_profile_v1_only_its_p21_remains():
    package, lots = _req1338_as_new()
    found = ws.obligations(_json(ROOT / V1), V1, package, lots)
    assert [d["code"] for d in ws.decisions("SBX-SALY-LOGIN", found)] == [
        "REQUIRES_DECISION:SBX-SALY-LOGIN:PERFIL-P2.1#application.properties"]


def test_req1338_keeps_the_v6_it_pinned():
    text = pinned_repo.show("pilot/runs/req-1338/analysis.json", pinned_repo.MAIN_7E5C611).decode("utf-8")
    assert all(sha in text for sha in V6.values())
    assert json.dumps(V6_WHERE, ensure_ascii=False)[1:-1] in text


LOCKOUT = "SBX-SALY-LOGIN-R-SECURITY-LOCKOUT"


def _v6_2(name: str):
    """A file of the v6.2 as integrated (main 7e5c611): later fichas (v6.3,
    CHG-0981) replace it, so its own content is read pinned (CHG-0972)."""
    return pinned_repo.read_json(f"analysis/fixtures/sbx_saly_login/{name}", pinned_repo.MAIN_7E5C611)


def test_v6_2_lockout_follows_the_b2b_precedent_in_both_rule_files():
    effective = [r for r in _v6_2("effective_rules.json")["rules"] if r.get("code") == LOCKOUT]
    direct = [r for r in _v6_2("direct_rules.json")["valor_config"] if r.get("code") == LOCKOUT]
    assert len(effective) == len(direct) == 1
    config = effective[0]["config"]
    assert config == direct[0]["valor_config"]
    assert config["evaluation_order"].startswith("primero el bloqueo")
    assert "401 INVALID_CREDENTIALS" in config["threshold_failure_response"]
    assert "lock_seconds" in config["lock_until"] and config["retry_after"]
    assert "sbxb2blogin" in config["precedent"]
    linked = [r for r in _v6_2("direct_rules.json")["linked_rules"] if r.get("code") == LOCKOUT]
    assert len(linked) == 1 and linked[0]["descripcion"] == effective[0]["descripcion"]
    assert "el quinto fallo todavía responde 401" in effective[0]["descripcion"]


def test_v6_2_is_named_in_the_contract():
    derived = _v6_2("screen_contract.json")["contract"]["metadata"]["derived_from"]
    assert "v6.2 (14/12/2026)" in derived and "perfil técnico del sandbox v1.1" in derived
