"""CHG-1000: what the UX routine's PR may contain and who integrates it.

Branch lf/ux/<fixture>. The PR adds or replaces the visual spec of one ficha:
  analysis/fixtures/<fixture>/visual_spec.json   (required)
  analysis/fixtures/<fixture>/visual_tests.json  (required, CHG-1006: exactly
                                                  what the spec generates)
  analysis/fixtures/<fixture>/SOURCE_PIN.json    (only the spec's own entry)
Nothing else: never the prototype (pilot/prototypes), never an image or a
font file, never code.

Integration (owner decision 16/12/2026):
- AUTO: the PR enters without the owner (Policy C, once wired) when it is
  valid, public-safe, current with the ficha's prototype, and brings no new
  image or font;
- OWNER_REQUIRED: the spec declares an image or font that is not already
  approved for the ficha (rule 3); the owner approves it.
Any other problem blocks the PR (UX_PR_*).
"""
from __future__ import annotations

import hashlib
import json
import re

from pilot.ux import visual_spec

BRANCH = re.compile(r"lf/ux/([a-z][a-z0-9_]{0,63})\Z")
PIN_ENTRY = {"file": "visual_spec.json", "imitates": "SBX visual spec derived from the private prototype (CHG-1000)"}


class UxPolicyBlocked(ValueError):
    pass


def identity(branch: str, paths) -> str:
    match = BRANCH.fullmatch(branch or "")
    if not match or not isinstance(paths, list) or len(set(paths)) != len(paths):
        raise UxPolicyBlocked("UX_PR_INVALID")
    fixture = match.group(1)
    spec = f"analysis/fixtures/{fixture}/{visual_spec.SPEC_FILE}"
    suite = f"analysis/fixtures/{fixture}/visual_tests.json"
    pin = f"analysis/fixtures/{fixture}/SOURCE_PIN.json"
    if spec not in paths or suite not in paths or not set(paths) <= {spec, suite, pin}:
        raise UxPolicyBlocked("UX_PR_PATH_NOT_ALLOWED")
    return fixture


def _approved_assets(contract: dict, base_spec: dict | None) -> dict:
    known = {}
    for row in ((contract.get("visual") or {}).get("brand_assets") or []):
        if isinstance(row, dict) and row.get("code") and row.get("sha256"):
            known[row["code"]] = row["sha256"]
    for row in (base_spec or {}).get("assets", []) or []:
        if row.get("approval") == "APPROVED" and row.get("sha256"):
            known.setdefault(row["code"], row["sha256"])
    return known


def pin_problems(base_pin: dict, head_pin: dict, spec_bytes: bytes) -> list[str]:
    """SOURCE_PIN changes only by the visual spec's own entry, with its hash."""
    def rest(pin):
        return [f for f in pin.get("files", []) if f.get("file") != PIN_ENTRY["file"]]
    problems = []
    if {k: v for k, v in base_pin.items() if k != "files"} != {k: v for k, v in head_pin.items() if k != "files"} \
            or rest(base_pin) != rest(head_pin):
        problems.append("UX_PR_PIN_OTHER_CHANGES")
    entries = [f for f in head_pin.get("files", []) if f.get("file") == PIN_ENTRY["file"]]
    if len(entries) != 1 or entries[0].get("sha256") != hashlib.sha256(spec_bytes).hexdigest() \
            or entries[0].get("imitates") != PIN_ENTRY["imitates"]:
        problems.append("UX_PR_PIN_SPEC_ENTRY")
    return problems


def classify(*, fixture: str, contract: dict, head_spec_bytes: bytes, base_spec: dict | None,
             base_pin: dict | None = None, head_pin: dict | None = None,
             head_suite_bytes: bytes | None = None) -> dict:
    """{"integration": AUTO | OWNER_REQUIRED, "owner_reasons": [...]} or raises
    UxPolicyBlocked with every blocking problem."""
    try:
        spec = json.loads(head_spec_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UxPolicyBlocked("UX_PR_SPEC_NOT_JSON") from exc
    problems = list(visual_spec.validate(spec))
    if not problems:
        if spec["fixture"] != fixture:
            problems.append("UX_PR_FIXTURE_MISMATCH")
        gaps = visual_spec.completeness(spec, contract)
        problems += ["UX_PR_SPEC_NOT_COMPLETE:" + g for g in gaps]
        if base_spec is not None and spec["spec_version"] <= base_spec.get("spec_version", 0):
            problems.append("UX_PR_SPEC_VERSION_NOT_BUMPED")
    if not problems:
        # CHG-1006: the ficha's visual suite is exactly what the spec generates.
        from pilot.ux import visual_tests
        try:
            expected = visual_tests.suite_text(visual_tests.generate(spec)).encode("utf-8")
        except visual_tests.VisualTestsBlocked as exc:
            problems.append("UX_PR_VISUAL_TESTS_NOT_GENERATED:" + str(exc)[:80])
        else:
            if head_suite_bytes is None:
                problems.append("UX_PR_VISUAL_TESTS_MISSING")
            elif head_suite_bytes != expected:
                problems.append("UX_PR_VISUAL_TESTS_STALE")
    if base_pin is not None and head_pin is not None:
        problems += pin_problems(base_pin, head_pin, head_spec_bytes)
    if problems:
        raise UxPolicyBlocked(";".join(sorted(set(problems))))
    known = _approved_assets(contract, base_spec)
    reasons = []
    for asset in spec["assets"]:
        if asset["approval"] == "APPROVED" and known.get(asset["code"]) == asset.get("sha256"):
            continue
        reasons.append(f"ACTIVO_NUEVO:{asset['kind']}:{asset['code']}")
    return {"integration": "OWNER_REQUIRED" if reasons else "AUTO", "owner_reasons": sorted(reasons)}
