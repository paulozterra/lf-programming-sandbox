"""CHG-0978: stable content fingerprint of a ficha rule.

Owner decision (15/12/2026, option 1): a rule is reused as is only if its
content is the same as when it was implemented; if it changed, it is
programmed again and examined. The fingerprint is a sha256 over the rule's
content as the A9 package carries it, never over its code alone:

* the rule row (``applicable_rules``): title, category, configuration
  (``valor_config`` without ``obligation_areas``: the area is decided by the
  partition, reuse is already per area), cross-cutting flag, source status;
* its requirement (the row whose id is the rule's ``requirement_id``):
  outcome, acceptance signal and checks (the rule's description);
* what the ficha links to it: every entry of the screen contract sections
  (fields, errors, ...) that names the rule's code or source reference.

A DATA lot implements only the rule's ``schema`` (tables, constraints, seed);
the rest of a DATA rule's configuration is implemented by its BACKEND area
projection, which has its own registry entry. So the DATA scope of a rule
that declares a ``schema`` covers only that schema; any other rule, or any
other area, covers the whole content.

A registry entry carries the fingerprints of its rules (``rule_fingerprints``,
written when CP3.6 records the merge). An entry recorded before carries none:
its fingerprint is derived the same way from the implementing request's
``analysis.json`` at the entry's merge commit (reproducible with git). When
neither gives one, the rule counts as changed, never as the same.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

VERSION = "SBX_RULE_CONTENT_V1"
RULE_KEYS = ("titulo", "categoria", "valor_config", "es_transversal", "source_status")
REQUIREMENT_KEYS = ("outcome", "acceptance_signal", "acceptance_checks")
AREA_KEYS = ("obligation_areas",)


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def _names(node, needles: set) -> bool:
    if isinstance(node, str):
        return node in needles
    if isinstance(node, dict):
        return any(_names(v, needles) for v in node.values())
    if isinstance(node, list):
        return any(_names(v, needles) for v in node)
    return False


def _linked(package: dict, needles: set) -> list:
    try:
        sections = (package["programming_context_snapshot"]["decision_context"]["material_ledger"]
                    ["source_detail"]["a3_material_contract"]["contract_sections"])
    except (KeyError, TypeError):
        return []
    out = []
    for name in sorted(sections if isinstance(sections, dict) else {}):
        value = sections[name]
        if isinstance(value, list):
            out += [[name, row] for row in value if _names(row, needles)]
    return sorted(out, key=_canonical)


def scope(area) -> str:
    return "DATA" if area == "DATA" else "*"


def content(package: dict, rule: str, area=None) -> dict | None:
    """The content the fingerprint covers, or None when the package does not
    hold exactly one row for the rule."""
    rows = [r for r in package.get("applicable_rules") or []
            if isinstance(r, dict) and r.get("rule_code") == rule]
    if len(rows) != 1:
        return None
    row = rows[0]
    body = {k: row.get(k) for k in RULE_KEYS}
    if isinstance(body["valor_config"], dict):
        body["valor_config"] = {k: v for k, v in body["valor_config"].items() if k not in AREA_KEYS}
    reqs = [r for r in package.get("requirements") or []
            if isinstance(r, dict) and r.get("requirement_id") == row.get("requirement_id")]
    requirement = {k: reqs[0].get(k) for k in REQUIREMENT_KEYS} if len(reqs) == 1 else None
    if (scope(area) == "DATA" and isinstance(body["valor_config"], dict)
            and "schema" in body["valor_config"]):
        return {"version": VERSION, "rule_code": rule, "scope": "DATA",
                "schema": body["valor_config"]["schema"]}
    needles = {rule} | ({row["source_ref"]} if isinstance(row.get("source_ref"), str) else set())
    return {"version": VERSION, "rule_code": rule, "rule": body, "requirement": requirement,
            "linked": _linked(package, needles)}


def fingerprint(package: dict, rule: str, area=None) -> str | None:
    value = content(package, rule, area)
    return None if value is None else hashlib.sha256(_canonical(value)).hexdigest()


def fingerprints(package: dict, rules=None, area=None) -> dict:
    codes = sorted({r.get("rule_code") for r in package.get("applicable_rules") or []
                    if isinstance(r, dict) and isinstance(r.get("rule_code"), str)}
                   if rules is None else set(rules))
    out = {}
    for code in codes:
        value = fingerprint(package, code, area)
        if value is not None:
            out[code] = value
    return out


_PACKAGES: dict = {}


def _package_at(git_root: Path, commit: str, request: str):
    key = (str(git_root), commit, request)
    if key not in _PACKAGES:
        from pilot.config.project_config import repo_storage
        path = f"{repo_storage()['requests_root']}/{request}/analysis.json"
        done = subprocess.run(["git", "-C", str(git_root), "show", f"{commit}:{path}"],
                              capture_output=True, timeout=60)
        try:
            value = json.loads(done.stdout) if done.returncode == 0 else None
        except ValueError:
            value = None
        _PACKAGES[key] = value if isinstance(value, dict) else None
    return _PACKAGES[key]


def registered(git_root: Path, entry: dict, rule: str) -> str | None:
    """The fingerprint of ``rule`` when ``entry`` implemented it: the one the
    registry recorded, else derived from the implementing request's analysis
    at the entry's merge commit; None when neither exists."""
    stored = entry.get("rule_fingerprints")
    if isinstance(stored, dict) and isinstance(stored.get(rule), str):
        return stored[rule]
    commit, request = entry.get("merge_sha"), entry.get("request")
    if not (isinstance(commit, str) and isinstance(request, str) and git_root is not None):
        return None
    package = _package_at(Path(git_root), commit, request)
    return None if package is None else fingerprint(package, rule, entry.get("area"))


def current(package: dict) -> dict:
    """{scope: {rule: fingerprint}} of a package, for every scope."""
    return {"*": fingerprints(package), "DATA": fingerprints(package, area="DATA")}
