"""CHG-1000: what the UX routine's PR may contain and who integrates it.

Branch lf/ux/<fixture>. The PR adds or replaces the visual spec of one ficha:
  analysis/fixtures/<fixture>/visual_spec.json   (required)
  analysis/fixtures/<fixture>/visual_tests.json  (required, CHG-1006: exactly
                                                  what the spec generates)
  <frontend>/public/brand/[<brand>/]sbx-*.<png|jpg|jpeg|webp|avif|woff2>
                                                 (CHG-1053: an asset the spec
                                                  declares, extracted from the
                                                  prototype; never SVG)
Nothing else: never the prototype (pilot/prototypes), never code, never the
ficha's SOURCE_PIN.json (CHG-1053: the FixtureHost pin lists exactly the
ficha's sources; the visual spec is pinned by its own sha256 in the T7
resume pin, decision_packet.pin_sha256). CI (visual_tests --check-fichas,
a required check) refuses an asset file no ficha declares and a declared
file with another sha256.

Integration (owner decision 16/12/2026):
- AUTO: the PR enters without the owner (Policy C, CHG-1008) when it is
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
ASSET_FILE = re.compile(r"public/brand/(?:[a-z0-9-]{1,32}/)?sbx-[a-z0-9-]{1,80}\.(?:png|jpg|jpeg|webp|avif|woff2)\Z")


def _asset_path(path: str) -> bool:
    from pilot.config import project_config
    root = project_config.area_component("FRONTEND", "npm")["root"].rstrip("/")
    return path.startswith(root + "/") and bool(ASSET_FILE.fullmatch(path[len(root) + 1:]))


class UxPolicyBlocked(ValueError):
    pass


def identity(branch: str, paths) -> str:
    match = BRANCH.fullmatch(branch or "")
    if not match or not isinstance(paths, list) or len(set(paths)) != len(paths):
        raise UxPolicyBlocked("UX_PR_INVALID")
    fixture = match.group(1)
    spec = f"analysis/fixtures/{fixture}/{visual_spec.SPEC_FILE}"
    suite = f"analysis/fixtures/{fixture}/visual_tests.json"
    if spec not in paths or suite not in paths \
            or any(p not in (spec, suite) and not _asset_path(p) for p in paths):
        raise UxPolicyBlocked("UX_PR_PATH_NOT_ALLOWED")
    return fixture


def _approved_assets(contract: dict, base_spec: dict | None) -> dict:
    known = {}
    for row in ((contract.get("visual") or {}).get("brand_assets") or []):
        if isinstance(row, dict) and row.get("code") and row.get("sha256"):
            known[row["code"]] = row["sha256"]
    for row in (base_spec or {}).get("assets", []) or []:
        # CHG-1053: an asset of main's spec is in main with its file: the owner
        # approved it (an extracted asset enters only with the owner's label).
        if isinstance(row, dict) and row.get("code") and row.get("sha256") and row.get("path"):
            known.setdefault(row["code"], row["sha256"])
    return known


def pin_problems(base_pin: dict, head_pin: dict, spec_bytes: bytes | None = None) -> list[str]:
    """CHG-1053: the UX PR never changes SOURCE_PIN.json (its file list is
    closed: FixtureHost refuses any other entry, SBX_SOURCE_PIN_INVALID)."""
    return [] if base_pin == head_pin else ["UX_PR_PIN_CHANGED"]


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
        if known.get(asset["code"]) == asset.get("sha256"):
            continue
        reasons.append(f"ACTIVO_NUEVO:{asset['kind']}:{asset['code']}")
    return {"integration": "OWNER_REQUIRED" if reasons else "AUTO", "owner_reasons": sorted(reasons)}
