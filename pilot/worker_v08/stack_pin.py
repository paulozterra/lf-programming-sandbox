"""CHG-1140 (E3 B1): the route skill a product's lots get, pinned by sha256.

A project profile may declare ``stack_pins`` ({area: file of
pilot/config/stack_pins/}). Each file pins one skill of standards/skills/: its
two files by sha256, its version, its area and the standards family whose
rules travel in skills.md. A project without ``stack_pins`` (the sandbox) is
not touched: it keeps the pinned LF stack and pilot/nextjs_source_pin.json.

A project that declares them never falls back to the sandbox's stack: an area
without a pin stops the registration (STACK_PIN_AREA_MISSING). Offline.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_VERSION = "LF_ROUTE_STACK_PIN_V1"
KEYS = frozenset({"schema_version", "project", "area", "skill_id", "skill_version",
                  "skill_sha256", "manifest_sha256", "standard_family", "format_rule_id",
                  "production_authority"})
SKILL_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
RULE = re.compile(r"STD-[A-Z]+-[0-9]{2}\Z")


class StackPinInvalid(ValueError):
    """The message is the code."""


def _bytes(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise StackPinInvalid("STACK_PIN_MISSING")
    return path.read_bytes()


def role(area: str) -> str:
    """CONTRATO and INFRA lots use the BACKEND stack, as in the sandbox."""
    return "BACKEND" if area in ("CONTRATO", "INFRA") else area


def active(project: str | None = None) -> tuple[str, dict[str, str]] | None:
    """(project, its stack_pins), or None: today's stack."""
    from pilot.config import project_config
    pins = project_config.stack_pins(project)
    if pins is None:
        return None
    return project or project_config.active_project(root=project_config.CONFIG_ROOT), pins


def load(area: str, project: str | None = None, *, root: Path = ROOT) -> dict | None:
    """The pin of `area`, checked against the skill's files; None when the
    project declares no pins at all."""
    found = active(project)
    if found is None:
        return None
    name, pins = found
    area = role(area)
    if area not in pins:
        raise StackPinInvalid("STACK_PIN_AREA_MISSING:" + area)
    try:
        pin = json.loads(_bytes(root / pins[area]).decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        if isinstance(exc, StackPinInvalid):
            raise
        raise StackPinInvalid("STACK_PIN_INVALID") from None
    if (type(pin) is not dict or set(pin) != KEYS or pin["schema_version"] != SCHEMA_VERSION
            or pin["project"] != name or pin["area"] != area or pin["production_authority"] is not False
            or not isinstance(pin["skill_id"], str) or not SKILL_ID.fullmatch(pin["skill_id"])
            or not (pin["format_rule_id"] is None or (isinstance(pin["format_rule_id"], str)
                                                      and RULE.fullmatch(pin["format_rule_id"])))):
        raise StackPinInvalid("STACK_PIN_INVALID")
    folder = root / "standards/skills" / pin["skill_id"]
    skill, manifest = _bytes(folder / "SKILL.md"), _bytes(folder / "skill.json")
    if (hashlib.sha256(skill).hexdigest() != pin["skill_sha256"]
            or hashlib.sha256(manifest).hexdigest() != pin["manifest_sha256"]):
        raise StackPinInvalid("STACK_PIN_SHA_DRIFT")
    metadata = json.loads(manifest.decode("utf-8"))
    projects = metadata.get("projects")
    if (metadata.get("skill_id") != pin["skill_id"] or metadata.get("skill_version") != pin["skill_version"]
            or metadata.get("scope") != "L2_STACK_ONLY"
            or pin["standard_family"] not in metadata.get("domains", [])
            or (projects is not None and name not in projects)):
        raise StackPinInvalid("STACK_PIN_METADATA_INVALID")
    return {**pin, "code": pin["skill_id"].upper().replace("-", "_"),
            "skill_text": skill.decode("utf-8")}
