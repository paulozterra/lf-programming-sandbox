"""CHG-0969: the ficha sbx_saly_login v6.1, uploaded as delivered.

Only the rule SBX-SALY-LOGIN-R-PARAMS-NO-HARDCODED-TIMES changes: parameters
are read with ``@Value`` and the ficha's value as fallback, and the Spring
properties file is changed only if the lot may write it (profile v1.1). A NEW
request of the Saly login therefore has no obligation out of the lots' write
scope (CHG-0967). req-1338 is historical: its analysis keeps the v6 pins
(rule 8).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from analysis.host import technical_profile as tp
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
    folder = ROOT / "pilot/runs/req-1338"
    text = (folder / "analysis.json").read_text("utf-8")
    old, new = (json.dumps(x, ensure_ascii=False)[1:-1] for x in (V6_WHERE, _live_where()))
    assert text.count(old) >= 1
    return json.loads(text.replace(old, new)), _json(folder / "lots.json")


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
    text = (ROOT / "pilot/runs/req-1338/analysis.json").read_text("utf-8")
    assert all(sha in text for sha in V6.values())
    assert json.dumps(V6_WHERE, ensure_ascii=False)[1:-1] in text
