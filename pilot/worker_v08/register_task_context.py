#!/usr/bin/env python3
"""2B candidate-only pinned LF profile + stack context registration.

No model, Supabase, network, vendor modification or production profile activation.
The caller commits generated context into the task's base tree before dispatch.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path, storage

import argparse
import copy
import glob
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
from derive_context import derive, ContextBlocked as DeriveBlocked
from lot_preflight import check_task, LotBlocked
from holdout_age import holdout_ref, AgeBlocked
from visible_output_limit import with_visible_limits

# CHG-1208 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
PINROOT = ROOT / "pilot/lf_profiles_pinned"
PINFILE = PINROOT / "SOURCE_PIN.json"
LF_SHA = "6c3092a88da95a6be5649448c52dd9a920325317"
SHA64 = re.compile(r"^[0-9a-f]{64}$")
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
NATIVE_ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SHA40 = re.compile(r"^[0-9a-f]{40}$")
PROFILE = {"BACKEND": "prog_backend_exp", "FRONTEND": "prog_frontend_exp",
           "DATA": "prog_data_exp"}
PROFILE_CODE = {"BACKEND": "PERFIL-PROG-BACKEND-EXP",
                "FRONTEND": "PERFIL-PROG-FRONTEND-EXP",
                "DATA": "PERFIL-PROG-DATA-EXP"}
def format_command(project: str | None = None) -> dict | None:
    """STD-BE-05 formatting gate on the project's BACKEND maven build (T54 3c).

    None when the project has no BACKEND maven component: there is nothing for
    Spotless to check, and no other area may be blocked for its absence.
    CHG-1120 (E3 A3): the argv is the component's commands.format_check from
    the profile (project_config.component_commands); the sandbox, without a
    block, gets today's `mvn -B -q -f <pom> spotless:check`, byte for byte.
    Name, timeout and output limit do not change.
    """
    from pilot.config import project_config as _project
    if not [item for _, item in _project.area_components("BACKEND", project) if item["kind"] == "maven"]:
        return None
    component = _project.area_component("BACKEND", "maven", project)
    return {
        "name": "std-be-05-spotless-check",
        "argv": _project.component_commands(component, project)["format_check"],
        "timeout_seconds": 600,
        "max_output_bytes": 16000,
    }


class ContextBlocked(ValueError):
    pass


def block(reason: str) -> None:
    raise ContextBlocked("REGISTER_CONTEXT_BLOCK:" + reason)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical(obj: object) -> bytes:
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")


def safe_rel(value: str) -> str:
    if (not isinstance(value, str) or not value or "\\" in value or
            value.startswith("/") or "\x00" in value or
            any(p in (".", "..") for p in PurePosixPath(value).parts)):
        block("UNSAFE_PATH")
    return value


def read_pins(root: Path = PINROOT) -> tuple[dict, dict[str, bytes]]:
    manifest = json.loads((root / "SOURCE_PIN.json").read_text("utf-8"))
    if (manifest.get("schema_version") != "LF_PROFILE_SOURCE_PIN_V1" or
        manifest.get("source_commit_sha") != LF_SHA or
        manifest.get("source_repository") != "cristhianlujan/claude-persona-lf-patch" or
        manifest.get("status") != "CANDIDATE_SANDBOX_ONLY" or
        manifest.get("production_authority") is not False):
        block("SOURCE_IDENTITY")
    entries = manifest.get("files")
    if not isinstance(entries, dict) or not entries:
        block("SOURCE_MANIFEST_EMPTY")
    present = {p.relative_to(root).as_posix() for p in root.rglob("*")
               if p.is_file() and p.name != "SOURCE_PIN.json"}
    if present != set(entries):
        block("SOURCE_INVENTORY_DRIFT")
    files = {}
    for rel, meta in sorted(entries.items()):
        safe_rel(rel)
        path = root / rel
        if path.is_symlink() or not path.is_file():
            block("SOURCE_SYMLINK_OR_MISSING")
        raw = path.read_bytes()
        if (not isinstance(meta, dict) or len(meta.get("sha256", "")) != 64 or
            not SHA64.fullmatch(meta["sha256"]) or
            digest(raw) != meta["sha256"] or len(raw) != meta.get("bytes")):
            block("SOURCE_PIN_MISMATCH:" + rel)
        git = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        if git != meta.get("git_blob_sha1"):
            block("SOURCE_GIT_BLOB_DRIFT:" + rel)
        files[rel] = raw
    required = {"prog_backend_exp/SKILL.md",
                "prog_backend_exp/contracts/main_contract.md",
                "prog_backend_exp/contracts/runtime_binding.json",
                "prog_frontend_exp/contracts/runtime_binding.json",
                "prog_data_exp/contracts/runtime_binding.json",
                "stack_skills_exp/pg00_normative_catalog_snapshot.json",
                "stack_skills_exp/skill_catalog_exp.json",
                "stack_skills_exp/project_stack_binding_fixtures.json"}
    if not required.issubset(files):
        block("SOURCE_ESSENTIAL_MISSING")
    return manifest, files


def classify_path(value: str) -> str:
    """Never infer from role name alone: only canonical, independently scoped paths."""
    safe_rel(value)
    from pathlib import PurePosixPath
    import re
    from pilot.config import project_config as _project
    migrations = _project.area_component("DATA", "maven")["migrations_root"]
    if migrations and re.fullmatch(
            re.escape(migrations) + r"/V[0-9]+__[a-z][a-z0-9_]*[.]sql", value):
        return "DATA"
    # CHG-0261: the STD-DB-08 rollback lives beside the Flyway location.
    if migrations and re.fullmatch(
            re.escape(str(PurePosixPath(migrations).parent)) + r"/rollback/U[0-9]+__[a-z][a-z0-9_]*[.]sql", value):
        return "DATA"
    if value.startswith(_project.area_project_roots("BACKEND")):
        return "BACKEND"
    # T26.3: existing project tests planned into a backend lot ("pruebas afectadas"),
    # same classifier as the planner.
    import sys as _sys
    from pathlib import Path as _Path
    _orchestrator = str(_Path(__file__).resolve().parents[1] / "orchestrator")
    if _orchestrator not in _sys.path:
        _sys.path.insert(0, _orchestrator)
    from affected_tests import is_project_test
    if is_project_test(value):
        return "BACKEND"
    if value.startswith(_project.area_project_roots("FRONTEND")):
        return "FRONTEND"
    if value.startswith(_project.free_project_roots("DATA") + ("standards/kit-base/",)):
        return "DATA"
    block("UNCLASSIFIED_LOT_PATH:" + value)


def select_area(paths: list[str], declared: str) -> str:
    if not paths or not isinstance(declared, str):
        block("LOT_AREA_REQUIRED")
    if declared == "CONTRATO":
        # Derive permitted contract paths from the same T2 atomizer policy,
        # not from case-specific route or module names.
        policy_file = Path(__file__).resolve().parents[1] / "orchestrator/atomize_rules_v1.json"
        policy = json.loads(policy_file.read_text("utf-8"))["contract_lot"]
        template = policy.get("write_path")
        if not isinstance(template, str) or template.count("{module}") != 1:
            block("CONTRACT_POLICY_UNRESOLVED")
        pattern = re.escape(template).replace(re.escape("{module}"), r"[a-z][a-z0-9-]*")
        if (len(paths) != 1 or len(set(paths)) != 1
                or not all(re.fullmatch(pattern, p) for p in paths)):
            block("LOT_AREA_MISMATCH")
        return "BACKEND"
    if declared == "INFRA":
        # An INFRA task is explicitly a BACKEND-profile alias, restricted
        # to allowlisted configuration files, never an arbitrary multi-area task.
        from pilot.orchestrator import infra_lot
        allowlist = json.loads(infra_lot.policy_file().read_text(encoding="utf-8"))
        allowed = infra_lot.allowed_paths(allowlist)
        if (allowlist.get("schema_version") != "T3_DEPENDENCY_ALLOWLIST_V1"
                or not set(paths).issubset(allowed)
                or len(set(paths)) != len(paths)):
            block("DEPENDENCIA_NO_PERMITIDA")
        return "BACKEND"
    areas = {classify_path(p) for p in paths}
    if len(areas) != 1:
        block("LOT_MULTI_AREA")
    actual = next(iter(areas))
    if actual != declared:
        block("LOT_AREA_MISMATCH")
    if actual not in PROFILE:
        block("PROFILE_NOT_AVAILABLE:" + actual)
    return actual


def clean_generated_markdown(raw: bytes) -> bytes:
    """Produce a single final newline, without trailing whitespace in any line.

    Source files and their pinned SHA-256 are not changed: only the assembled
    context artifact is normalized before its receipt digest is computed.
    """
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        block("CONTEXT_MARKDOWN_ENCODING_INVALID")
    while lines and not lines[-1].strip():
        lines.pop()
    return ("\n".join(line.rstrip(" \t\r") for line in lines) + "\n").encode("utf-8")


def assert_generated_context_clean(artifacts: dict[str, bytes]) -> None:
    """Never persist an artifact whose bytes fail git diff --check hygiene."""
    for path, raw in artifacts.items():
        if not raw.endswith(b"\n") or raw.endswith(b"\n\n"):
            block("CONTEXT_OUTPUT_WHITESPACE:" + path)
        if any(line.endswith((b" ", b"\t", b"\r"))
               for line in raw.splitlines()):
            block("CONTEXT_OUTPUT_WHITESPACE:" + path)


def check_ekb_manifest(manifest: bytes, ekb_markdown: bytes | None) -> None:
    """The manifest must describe exactly the ekb.md it travels with (or its absence)."""
    if not isinstance(manifest, bytes) or not manifest or len(manifest) > 64_000:
        block("EKB_MANIFEST_INVALID")
    try:
        doc = json.loads(manifest.decode("utf-8"))
    except (UnicodeError, ValueError):
        block("EKB_MANIFEST_INVALID")
    expected = digest(ekb_markdown) if ekb_markdown is not None else None
    if (not isinstance(doc, dict) or doc.get("schema_version") != "LF_ROUTE_EKB_MANIFEST_V1"
            or doc.get("ekb_md_sha256") != expected
            or doc.get("status") not in ("ADDED", "SKIPPED", "EMPTY")
            or (doc.get("status") == "ADDED") != (ekb_markdown is not None)
            or (doc.get("status") != "ADDED" and not isinstance(doc.get("omission_reason"), str))):
        block("EKB_MANIFEST_INVALID")


def source_text(files: dict[str, bytes], name: str) -> str:
    try:
        return files[name].decode("utf-8")
    except (KeyError, UnicodeDecodeError):
        block("SOURCE_TEXT_UNAVAILABLE:" + name)


def build_material(files: dict[str, bytes], project: str, area: str) -> tuple[bytes, bytes, list[dict], str]:
    slug = PROFILE[area]
    binding = json.loads(source_text(files, slug + "/contracts/runtime_binding.json"))
    if (binding.get("area") != area or
        binding.get("profile_code") != PROFILE_CODE[area] or
        binding.get("runtime_enabled") is not False or
        binding.get("production_authority") is not False):
        block("PROFILE_BINDING_INVALID")
    profile_parts = [
        "# LF programmer profile / CANDIDATE_SANDBOX_ONLY",
        "Source commit: " + LF_SHA,
    ]
    for name in ("SKILL.md", "contracts/main_contract.md",
                 "contracts/missing_input_policy.md",
                 "checklists/preflight_checklist.md",
                 "checklists/priority_checklist.md"):
        path = slug + "/" + name
        profile_parts.append("\n## " + path + "\n" + source_text(files, path))
    profile_bytes = clean_generated_markdown(("\n".join(profile_parts) + "\n").encode("utf-8"))

    stackroot = "stack_skills_exp/"
    # CHG-1140: a product with stack_pins gets the route's pinned skill, never
    # the sandbox's rows; None (the sandbox) leaves everything below as it was.
    from pilot.worker_v08.stack_pin import load as load_stack_pin, StackPinInvalid
    try:
        pin = load_stack_pin(area)
    except StackPinInvalid as exc:
        block(str(exc))
    rows = json.loads(source_text(files, stackroot + "project_stack_binding_fixtures.json"))["rows"]
    catalog = json.loads(source_text(files, stackroot + "skill_catalog_exp.json"))["skills"]
    bindings = [r for r in rows if r.get("project_ref") == project and r.get("area") == area]
    if pin is not None:
        bindings = []
    elif not bindings and area != "FRONTEND":
        block("STACK_NOT_BOUND")
    priorities = [r.get("priority") for r in bindings]
    if any(type(p) is not int or p < 1 for p in priorities) or len(set(priorities)) != len(priorities):
        block("STACK_PRIORITY_INVALID")
    bindings = sorted(bindings, key=lambda r: (r["priority"], r["skill_code"]))
    standards = json.loads(source_text(files, stackroot + "pg00_normative_catalog_snapshot.json"))
    source_manifest = json.loads(source_text(files, stackroot + "pg00_catalog_sources_exp.json"))
    if digest(files[stackroot + "pg00_normative_catalog_snapshot.json"]) != source_manifest.get("source_sha256"):
        block("PG00_NORMATIVE_SHA_DRIFT")
    if standards.get("status") != "BORRADOR_EN_REPO_DE_CALIFICACION":
        block("PG00_STATUS_CHANGED")
    by_code = {(r["skill_code"], r["version"]): r for r in catalog}
    skill_parts = ["# LF pinned stack skills / CANDIDATE_SANDBOX_ONLY",
                   "Standards source: " + source_manifest["source_ref"],
                   "Catalog SHA-256: " + source_manifest["source_sha256"]]
    selected = []
    if pin is not None:
        # The rules' text comes from the live catalog (the pinned snapshot has
        # no product family); a pending rule keeps its status in the text.
        live = json.loads((ROOT / "standards/catalog.json").read_text("utf-8"))["rules"]
        official = [r for r in live if r.get("domain") == pin["standard_family"]]
        if len(official) < 3:
            block("STD_RULES_UNAVAILABLE")
        selected.append({"code": pin["code"], "version": pin["skill_version"], "priority": 1,
                         "sha256": pin["skill_sha256"], "rules_sha256": pin["manifest_sha256"],
                         "standard_family": pin["standard_family"]})
        skill_parts.extend(["\n## " + pin["code"] + "@" + pin["skill_version"] + " priority 1",
                            pin["skill_text"], "\n### Literal catalog " + pin["standard_family"] + " rules"])
        skill_parts.extend("- " + rule["id"] + " [" + rule["status"] + "]: " + rule["rule"]
                           for rule in official)
    elif area == "FRONTEND":
        # The LF fixture is immutable and historically bound to Angular.
        # Only this sandbox explicitly binds FRONTEND to pinned Next.js.
        nextpin_path = ROOT / "pilot/nextjs_source_pin.json"
        if nextpin_path.is_symlink() or not nextpin_path.is_file():
            block("NEXTJS_PIN_MISSING")
        nextpin = json.loads(nextpin_path.read_text("utf-8"))
        if (nextpin.get("schema_version") != "LF_SANDBOX_NEXTJS_PIN_V1"
                or nextpin.get("source_repository") != route_identity.ROUTE_REPO
                or nextpin.get("skill_path") != "standards/skills/nextjs/SKILL.md"
                or nextpin.get("manifest_path") != "standards/skills/nextjs/skill.json"
                or nextpin.get("skill_id") != "nextjs"
                or nextpin.get("area") != "FRONTEND"
                or nextpin.get("production_authority") is not False):
            block("NEXTJS_PIN_INVALID")
        nextskill = ROOT / nextpin["skill_path"]
        nextmanifest = ROOT / nextpin["manifest_path"]
        if (nextskill.is_symlink() or nextmanifest.is_symlink()
                or not nextskill.is_file() or not nextmanifest.is_file()
                or digest(nextskill.read_bytes()) != nextpin.get("skill_sha256")
                or digest(nextmanifest.read_bytes()) != nextpin.get("manifest_sha256")):
            block("NEXTJS_PIN_SHA_DRIFT")
        metadata = json.loads(nextmanifest.read_text("utf-8"))
        if (metadata.get("skill_id") != nextpin["skill_id"]
                or metadata.get("skill_version") != nextpin.get("skill_version")
                or metadata.get("scope") != "L2_STACK_ONLY"
                or "STD-FE" not in metadata.get("domains", [])):
            block("NEXTJS_METADATA_INVALID")
        official = [r for r in standards["rules"] if r.get("domain") == "STD-FE"]
        if len(official) < 3:
            block("STD_RULES_UNAVAILABLE")
        selected.append({"code": "NEXTJS", "version": metadata["skill_version"],
                         "priority": 1, "sha256": nextpin["skill_sha256"],
                         "rules_sha256": nextpin["manifest_sha256"],
                         "standard_family": "STD-FE"})
        skill_parts.extend(["\n## NEXTJS@" + metadata["skill_version"] + " priority 1",
                            nextskill.read_text("utf-8"),
                            "\n### Literal PG00 STD-FE rules"])
        skill_parts.extend("- " + rule["id"] + " [" + rule["status"] + "]: " + rule["rule"]
                           for rule in official)
        bindings = []
    for row in bindings:
        code, version = row["skill_code"], row["skill_version"]
        entry = by_code.get((code, version))
        if not entry or entry["area"] != area:
            block("STACK_VERSION_OR_AREA_MISMATCH")
        path = stackroot + entry["path"]
        rules_path = stackroot + entry["rules_path"]
        rules = json.loads(source_text(files, rules_path))
        if (rules.get("skill_code") != code or rules.get("version") != version or
            rules.get("standard_family") != entry["standard_family"]):
            block("SKILL_RULES_METADATA_DRIFT")
        official = [r for r in standards["rules"] if r.get("domain") == entry["standard_family"]]
        if len(official) < 3:
            block("STD_RULES_UNAVAILABLE")
        selected.append({"code": code, "version": version, "priority": row["priority"],
                         "sha256": digest(files[path]), "rules_sha256": digest(files[rules_path]),
                         "standard_family": entry["standard_family"]})
        skill_source = source_text(files, path)
        if area == "BACKEND":
            # Deduplicate STD-BE-05 from pinned Spring Boot prose without
            # modifying any pinned source bytes; PG00 emits the canonical rule.
            skill_source = "\n".join(line for line in skill_source.split("\n")
                                      if not line.startswith("- **STD-BE-05:"))
        skill_parts.extend(["\n## " + code + "@" + version + " priority " + str(row["priority"]),
                            skill_source,
                            "\n### Source-bound expert rules\n" + source_text(files, rules_path),
                            "\n### Literal PG00 " + entry["standard_family"] + " rules"])
        skill_parts.extend("- " + r["id"] + " [" + r["status"] + "]: " + r["rule"]
                           for r in official if r["id"] != "STD-BE-05" or
                           not any("STD-BE-05" in part for part in skill_parts))
    skills_bytes = clean_generated_markdown(("\n".join(skill_parts) + "\n").encode("utf-8"))
    return profile_bytes, skills_bytes, selected, source_manifest["source_sha256"]


def expanded_context_size(root: Path, patterns: list[str], excluded: set[str]) -> int:
    paths = set()
    for pattern in patterns:
        safe_rel(pattern)
        for match in glob.glob(str(root / pattern), recursive=True):
            file = Path(match)
            if file.is_file() and not file.is_symlink():
                rel = file.relative_to(root).as_posix()
                if rel not in excluded:
                    paths.add(rel)
    return sum((root / name).stat().st_size for name in paths)


def register(task: dict, *, project: str, area: str, lot_paths: list[str],
             task_name: str, budget: int, root: Path = ROOT,
             pinned: Path = PINROOT, persist: bool = True,
             requirement_ids: list[str] | None = None,
             ekb_markdown: bytes | None = None,
             ekb_manifest: bytes | None = None,
             request_memory: bytes | None = None,
             reuse_view_requirements: list[str] | None = None,
             reexamined_requirement_ids: list[str] | None = None,
             yield_foreign_sources: bool = False,
             reference_material: list[str] | None = None,
             reference_repository_files: bool = False,
             visible_output_limits: bool = True,
             request_root: Path | None = None) -> tuple[dict, dict[str, bytes]]:
    # CHG-1145: a remote lot reads its code in the composed workspace (root)
    # and its request's analysis in the route (request_root). Absent: root.
    # CHG-1027: visible_output_limits=False only to replay a registration
    # written before CHG-1027 (t4_admission, visible_output_limit.limits_applied).
    if not ID.fullmatch(task_name):
        block("TASK_ID_UNSAFE")
    if task_name.lower() in {"ex6", "ex7"}:
        block("HISTORICAL_TASK_IMMUTABLE")
    if budget <= 0 or budget > 2_000_000:
        block("CONTEXT_BUDGET_INVALID")
    # Preserve the historical security failure code before generic lot
    # classification/mismatch (generated context is NEVER a write target).
    proposed = task.get("task_spec", task)
    if isinstance(proposed, dict) and any(
            isinstance(p, str) and p.startswith(".lf/worker-context/")
            for p in proposed.get("write_path_patterns", [])):
        block("CONTEXT_WRITE_SCOPE_OVERLAP")
    selected = select_area(lot_paths, area)
    spec_input = task.get("task_spec", task)
    if not isinstance(spec_input, dict):
        block("TASK_SPEC_INVALID")
    if sorted(set(lot_paths)) != sorted(set(spec_input.get("write_path_patterns", []))):
        block("LOT_WRITE_SCOPE_MISMATCH")
    # Fail closed on invalid/non-ancestor base before deriving any contextual files.
    if not (root / ".git").exists():
        block("LOT_PREFLIGHT_NO_GIT")
    if task_name.lower() not in {"ex6", "ex7", "ex8"}:
        from lot_preflight import base_tree
        try:
            base_tree(root, spec_input.get("base_head_sha"))
        except LotBlocked as exc:
            block(str(exc))
    try:
        spec_paths = spec_input.get("spec_paths")
        if spec_paths is None:
            spec_paths = [spec_input["spec_path"]] if spec_input.get("spec_path") else []
            spec_paths += [p for p in spec_input.get("context_path_patterns", [])
                           if isinstance(p, str) and p.endswith((".md", ".txt"))]
        derived = derive(root, lot_paths, sorted(set(spec_paths)))
    except (DeriveBlocked, TypeError, KeyError) as exc:
        block(str(exc))
    # Gate all new scopes against task.base_head_sha, never the control checkout.
    if not (root / ".git").exists():
        block("LOT_PREFLIGHT_NO_GIT")
    if task_name.lower() not in {"ex6", "ex7", "ex8"}:
        prepared = copy.deepcopy(task)
        effective = prepared.get("task_spec", prepared)
        effective["context_path_patterns"] = sorted(set(
            effective.get("context_path_patterns", []) + derived["context_paths"]))
        try:
            check_task(root, prepared)
        except LotBlocked as exc:
            block(str(exc))
    manifest, files = read_pins(pinned)
    profile, skills, identities, catalog_sha = build_material(files, project, selected)
    spec = task.get("task_spec") if "task_spec" in task else task
    if not isinstance(spec, dict):
        block("TASK_SPEC_INVALID")
    if spec.get("task_id") in {"LF-WORKER-NATIVE-EX6", "LF-WORKER-NATIVE-EX7"}:
        block("HISTORICAL_TASK_IMMUTABLE")
    output = copy.deepcopy(task)
    dest = output["task_spec"] if "task_spec" in output else output
    lf_rules = None
    lf_rule_receipt = None
    lf_rules_worker_safety = None
    if task_name.lower() not in {"ex6", "ex7", "ex8"}:
        from lf_rule_context import material, RuleContextBlocked
        from worker_context_safety import safe_rule_context, WorkerContextUnsafe
        try:
            source_rules, lf_rule_receipt = material(
                area, skill_codes=[r["code"] for r in identities])
            lf_rules, redaction_count = safe_rule_context(source_rules)
            lf_rules_worker_safety = {
                "source_sha256": digest(source_rules),
                "worker_sha256": digest(lf_rules),
                "assignment_examples_redacted": redaction_count,
                "vendor_secret_scanner_passed": True,
            }
        except (RuleContextBlocked, WorkerContextUnsafe) as exc:
            block(str(exc))
    reuse_markdown = None
    reuse_sha = {}
    reuse_changes = {}
    report_refs = [p for p in spec.get("context_path_patterns", [])
                   if isinstance(p, str) and re.fullmatch(
                       r"pilot/runs/[a-z][a-z0-9_-]{0,63}/reuse_assessment[.]json", p)]
    if len(report_refs) > 1:
        block("REUTILIZACION_INDETERMINADA")
    if report_refs:
        report_file = root / safe_rel(report_refs[0])
        if report_file.is_symlink() or not report_file.is_file():
            block("REUTILIZACION_INDETERMINADA")
        document = json.loads(report_file.read_text("utf-8"))
        if (document.get("schema_version") != "T7_REUSE_ASSESSMENT_V1"
                or not isinstance(document.get("obligations"), list)):
            block("REUTILIZACION_INDETERMINADA")
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from pilot.orchestrator.reuse_assessment import index as code_index
        indexed = code_index(root)["entries"]
        lines = ["# Reutilizar componentes verificados",
                 "Usar los componentes citados sin modificarlos ni reimplementarlos.",
                 "Las rutas de reutilización son solo contexto protegido."]
        for obligation in document["obligations"]:
            for entry in obligation.get("reuse_context", []):
                if not isinstance(entry, dict):
                    block("REUTILIZACION_INDETERMINADA")
                rel = safe_rel(entry.get("path"))
                sha = entry.get("sha256")
                src = root / rel
                # The report spans the request; only references selected by
                # the lot's generated context manifest belong to this task.
                if rel not in spec.get("context_path_patterns", []):
                    continue
                if (rel in lot_paths or src.is_symlink() or not src.is_file()
                        or not isinstance(sha, str)):
                    block("REUTILIZACION_INDETERMINADA")
                current = digest(src.read_bytes())
                if current != sha:
                    # CHG-0913: an earlier lot of this same request changed
                    # the file; only an attested integration explains it.
                    from reuse_evidence import attested_change, ReuseEvidenceMissing
                    try:
                        reuse_changes[rel] = attested_change(root, report_refs[0], rel, sha, current)
                    except ReuseEvidenceMissing as exc:
                        block(str(exc))
                    sha = current
                reuse_sha[rel] = sha
        for rel, sha in sorted(reuse_sha.items()):
            signatures = [r["key"] for r in indexed if r["path"] == rel
                          and r["kind"] in ("public_signature", "endpoint")]
            lines.append("## " + rel)
            lines.append("SHA-256: " + sha)
            if rel in reuse_changes:
                change = reuse_changes[rel]
                lines.append("SHA-256 del informe T7: " + change["t7_sha256"])
                lines.append("Cambiado por la integración atestiguada " + change["merge_sha"]
                             + " (" + change["request"] + " " + change["lot"] + ")")
            for signature in sorted(set(signatures)):
                lines.append("- " + signature)
        reuse_markdown = ("\n".join(lines) + "\n").encode("utf-8")
    # CHG-1021: only when the registration asks for it (the lot's context does
    # not fit): the model reads the lot's view of the report instead of the
    # whole report. Every control still finds and reads the whole report
    # (reuse_view.report_refs). Absent -> identical to registrations before it.
    # CHG-1061: only when the registration asks for it, as its last step (the
    # lot does not fit otherwise): code of the other implementation area is
    # not read by the model; it stays protected and in the workspace.
    # Absent -> identical to registrations before it.
    yielded: list[str] = []
    if yield_foreign_sources:
        from context_yield import foreign_sources
        yielded = foreign_sources(spec.get("context_path_patterns", []) + derived["context_paths"], area)
        if not yielded:
            block("FUENTES_AJENAS_SIN_FUENTES")
    # CHG-1229: only when the registration asks for it, as the step after that
    # one: the browser gate's source of a FRONTEND characterization lot is read
    # in the repository by path and sha256 (context_references), not here.
    # Absent -> identical to registrations before it.
    in_place: dict[str, bytes] = {}
    if reference_repository_files:
        from fnmatch import fnmatch
        from context_references import repository_files
        for name in repository_files(spec.get("context_path_patterns", []), lot_paths):
            path = root / name
            if path.is_symlink() or not path.is_file():
                block("REFERENCIA_REPOSITORIO_AUSENTE")
            if not any(isinstance(p, str) and fnmatch(name, p)
                       for p in spec.get("protected_path_patterns", [])):
                block("REFERENCIA_REPOSITORIO_NO_PROTEGIDA")
            in_place[name] = path.read_bytes()
        if not in_place:
            block("REFERENCIA_REPOSITORIO_SIN_ARCHIVOS")
    reuse_view = None
    if reuse_view_requirements is not None:
        from reuse_view import build as build_reuse_view, ReuseViewInvalid
        if len(report_refs) != 1 or not isinstance(reuse_view_requirements, list):
            block("REUTILIZACION_VISTA_SIN_INFORME")
        try:
            reuse_view = build_reuse_view(
                report_refs[0], (root / report_refs[0]).read_bytes(), reuse_view_requirements,
                [p for p in spec.get("context_path_patterns", []) + derived["context_paths"]
                 if p != report_refs[0] and p not in yielded])
        except ReuseViewInvalid as exc:
            block(str(exc))
    # T33: the lot's business rules and screen material travel with it.
    business = {}
    if requirement_ids is not None:
        from business_context import material as business_material, run_slug, BusinessContextBlocked
        try:
            slug = run_slug(spec.get("context_path_patterns", []))
            if slug is not None:
                if request_root is not None:
                    # CHG-1145: the request's analysis is the route's.
                    def business_material(_root, *args, _read=business_material, **kwargs):
                        return _read(request_root, *args, **kwargs)
                # CHG-1009: the template lets a gated FRONTEND lot carry its visual spec.
                if reexamined_requirement_ids is not None:
                    # CHG-1112: the reused rules the lot's exam examines again travel too.
                    import functools
                    business_material = functools.partial(
                        business_material, reexamined_ids=list(reexamined_requirement_ids))
                if "especificacion_visual.json" in (reference_material or []):
                    # CHG-1049: the visual spec's cap only while it is in the context.
                    business = business_material(root, slug, list(requirement_ids), area,
                                                 task_spec=spec, visual_capped=False)
                else:
                    business = business_material(root, slug, list(requirement_ids), area, task_spec=spec)
        except BusinessContextBlocked as exc:
            block(str(exc))
    # CHG-1049: only when the plan marks the lot (no split fits): the named
    # screen-wide material leaves the model's context for an exact reference.
    # The file stays, byte for byte, under referencias/ in the same folder
    # (protected, out of context_path_patterns); its index (INDEX,
    # referencias_indice.json since CHG-1202), in the
    # context, gives its path, size and sha256. Absent -> identical to before.
    referenced: dict[str, bytes] = {}
    if reference_material is not None:
        from context_references import split_material, ReferencesInvalid
        try:
            business, referenced = split_material(business, reference_material)
        except ReferencesInvalid as exc:
            block(str(exc))
        # CHG-1112 (owner, 21/12/2026): the rules examined again may go by
        # reference, but their list (code and title) stays in the context.
        from business_context import (REEXAMINED_FILE, REEXAMINED_LIST, reexamined_list,
                                      BusinessContextBlocked)
        if REEXAMINED_FILE in referenced:
            try:
                business[REEXAMINED_LIST] = reexamined_list(referenced[REEXAMINED_FILE])
            except BusinessContextBlocked as exc:
                block(str(exc))
    names = ["profile.md", "skills.md", "protocolo.md"]
    if reuse_markdown is not None:
        names.append("reutilizar.md")
    if reuse_view is not None:
        names.append("reutilizacion_lote.json")
    names.extend(sorted(business))
    references_raw = None
    if referenced:
        from context_references import INDEX, index_bytes, reference_path
        references_raw = index_bytes(task_name, referenced)
        names.append(INDEX)
    repository_raw = None
    if in_place:
        from context_references import REPOSITORY_INDEX, repository_index_bytes, repository_rows
        repository_raw = repository_index_bytes(task_name, in_place)
        names.append(REPOSITORY_INDEX)
    # T56: known errors from the EKB, looked up by a trusted step (already
    # sanitised). Absent → byte-identical to registrations before T56.
    if ekb_markdown is not None:
        if not isinstance(ekb_markdown, bytes) or not ekb_markdown or len(ekb_markdown) > 64_000:
            block("EKB_CONTEXT_INVALID")
        names.append("ekb.md")
    # F4.6 (CHG-0789): what the route asked the EKB and why rows were left out
    # (or why there is no ekb.md). Absent → identical to registrations before it.
    if ekb_manifest is not None:
        check_ekb_manifest(ekb_manifest, ekb_markdown)
        names.append("ekb_manifest.json")
    # F4.3 (CHG-0791): what earlier attempts of this same task did in this
    # same request (variants/successors only; derived from public markers).
    # Absent -> identical to registrations before it.
    if request_memory is not None:
        if (not isinstance(request_memory, bytes) or not request_memory
                or len(request_memory) > 16_000):
            block("REQUEST_MEMORY_CONTEXT_INVALID")
        names.append("memoria_pedido.md")
    if lf_rules is not None:
        names.extend(["lf_rules.md", "lf_rules.receipt.json"])
    names.append("receipt.json")
    paths = [f".lf/worker-context/{task_name}/{x}" for x in names]
    # The route itself tells the builder how to work (continuous mode by
    # default): the protocol travels inside every task's context pack.
    protocol_src = Path(__file__).resolve().parents[2] / "pilot" / "orchestrator" / "MODO_CONTINUO.md"
    if not protocol_src.is_file() or protocol_src.is_symlink():
        block("BUILDER_PROTOCOL_MISSING")
    protocol = (b"<!-- Protocolo del constructor inyectado por la ruta "
                b"(pilot/orchestrator/MODO_CONTINUO.md). No editar aqui. -->\n"
                + protocol_src.read_bytes())
    context = list(dest.get("context_path_patterns", []))
    if reuse_view is not None:
        context = [p for p in context if p != report_refs[0]]
    # Existing task context is retained; derived sources are selected without
    # hand-editing context_path_patterns.
    for selected_path in derived["context_paths"]:
        if selected_path not in context:
            context.append(selected_path)
    if yielded:
        context = [p for p in context if p not in yielded]
    if in_place:
        context = [p for p in context if p not in in_place]
    protected = list(dest.get("protected_path_patterns", []))
    writes = list(dest.get("write_path_patterns", []))
    if any(any(p == w or w.startswith(".lf/worker-context/") for w in writes) for p in paths):
        block("CONTEXT_WRITE_SCOPE_OVERLAP")
    if any(not isinstance(v, list) for v in (context, protected, writes)):
        block("TASK_SCOPE_SHAPE")
    for p in paths:
        if p not in context:
            context.append(p)
        if p not in protected:
            protected.append(p)
    commands = list(dest.get("acceptance_commands", []))
    if not isinstance(commands, list):
        block("ACCEPTANCE_COMMANDS_INVALID")
    from pilot.worker_v08.stack_pin import active as pinned_stack
    if area != "CONTRATO" and selected == "BACKEND" and (
            pinned_stack() is not None or any("SPRINGBOOT_EXP" == r["code"] for r in identities)):
        expected_format = format_command()
        if expected_format is None:
            block("FORMAT_COMMAND_NOT_CONFIGURED")
        if expected_format not in commands:
            if any(c.get("name") == expected_format["name"] for c in commands if isinstance(c, dict)):
                block("FORMAT_ACCEPTANCE_NAME_COLLISION")
            commands.append(copy.deepcopy(expected_format))
    if visible_output_limits:
        # CHG-1027: the commands that run a Maven test suite get its limit;
        # the template keeps its own (visible_output_limit.py).
        commands = with_visible_limits(commands)
    existing = expanded_context_size(
        root, [p for p in dest.get("context_path_patterns", [])
               if (reuse_view is None or p != report_refs[0]) and p not in yielded
               and p not in in_place], set(paths))
    receipt = {
        "schema_version": "LF_WORKER_PINNED_CONTEXT_RECEIPT_V1",
        "status": "CANDIDATE_SANDBOX_ONLY",
        "source_repository": manifest["source_repository"],
        "source_commit_sha": LF_SHA,
        "source_pin_sha256": digest((pinned / "SOURCE_PIN.json").read_bytes()),
        "profile": {"code": PROFILE_CODE[selected], "sha256": digest(profile),
                    "source_files": {k: v["sha256"] for k, v in manifest["files"].items()
                                     if k.startswith(PROFILE[selected] + "/")}},
        "skills": identities,
        "catalog_sha256": catalog_sha,
        "project_ref": project,
        "area": area,
        "task_name": task_name,
        "source_lot_paths": sorted(set(lot_paths)),
        "derived_context_sha256": digest(
            (json.dumps(derived, sort_keys=True, ensure_ascii=False,
                        separators=(",", ":")) + "\n").encode("utf-8")),
        "context_paths": paths,
        "context_sha256": {"profile.md": digest(profile), "skills.md": digest(skills),
                           "protocolo.md": digest(protocol),
                           **({"reutilizar.md": digest(reuse_markdown)}
                              if reuse_markdown is not None else {}),
                           **({"reutilizacion_lote.json": digest(reuse_view)}
                              if reuse_view is not None else {}),
                           **{k: digest(v) for k, v in sorted(business.items())},
                           **({INDEX: digest(references_raw)}
                              if references_raw is not None else {}),
                           **({REPOSITORY_INDEX: digest(repository_raw)}
                              if repository_raw is not None else {}),
                           **({"ekb.md": digest(ekb_markdown)} if ekb_markdown is not None else {}),
                           **({"ekb_manifest.json": digest(ekb_manifest)}
                              if ekb_manifest is not None else {}),
                           **({"memoria_pedido.md": digest(request_memory)}
                              if request_memory is not None else {}),
                           **({"lf_rules.md": digest(lf_rules),
                               "lf_rules.receipt.json": digest(canonical(lf_rule_receipt))}
                              if lf_rules is not None else {})},
        **({"lf_rules": lf_rule_receipt} if lf_rule_receipt is not None else {}),
        **({"lf_rules_worker_safety": lf_rules_worker_safety}
           if lf_rules_worker_safety is not None else {}),
        **({"reuse_context_sha256": reuse_sha} if reuse_markdown is not None else {}),
        # CHG-0913: both shas and the attesting integration; absent when no
        # reused file changed (receipt identical to before).
        **({"reuse_context_attested_changes": {k: reuse_changes[k] for k in sorted(reuse_changes)}}
           if reuse_changes else {}),
        # CHG-1061: what the model did not read (absent when nothing yielded).
        **({"context_yielded_foreign_sources": yielded} if yielded else {}),
        # CHG-1049: the material the model reads by exact reference.
        **({"context_references": [{"name": k, "path": reference_path(task_name, k),
                                    "sha256": digest(referenced[k]), "bytes": len(referenced[k])}
                                   for k in reference_material if k in referenced]}
           if referenced else {}),
        # CHG-1229: the repository files the model reads in place.
        **({"context_repository_references": repository_rows(in_place)} if in_place else {}),
        "builder_protocol": {"source": "pilot/orchestrator/MODO_CONTINUO.md",
                             "sha256": digest(protocol_src.read_bytes()), "mode": "CONTINUOUS_DEFAULT"},
        "production_authority": False,
    }
    receipt_raw = canonical(receipt)
    values = [profile, skills, protocol]
    if reuse_markdown is not None:
        values.append(reuse_markdown)
    if reuse_view is not None:
        values.append(reuse_view)
    values.extend(business[k] for k in sorted(business))
    if references_raw is not None:
        values.append(references_raw)
    if repository_raw is not None:
        values.append(repository_raw)
    if ekb_markdown is not None:
        values.append(ekb_markdown)
    if ekb_manifest is not None:
        values.append(ekb_manifest)
    if request_memory is not None:
        values.append(request_memory)
    if lf_rules is not None:
        values.extend([lf_rules, canonical(lf_rule_receipt)])
    values.append(receipt_raw)
    artifacts = dict(zip(paths, values))
    assert_generated_context_clean(artifacts)
    cap = min(budget, dest.get("max_context_bytes", budget))
    if existing + sum(map(len, artifacts.values())) > cap:
        block("CONTEXT_BUDGET_EXCEEDED")
    # CHG-1049: committed with the registration, never in the context.
    assert_generated_context_clean({reference_path(task_name, k): v for k, v in referenced.items()})
    for name, raw in sorted(referenced.items()):
        artifacts[reference_path(task_name, name)] = raw
        if reference_path(task_name, name) not in protected:
            protected.append(reference_path(task_name, name))
    dest["context_path_patterns"] = context
    dest["protected_path_patterns"] = protected
    dest["acceptance_commands"] = commands
    if persist:
        # Fail closed before touching any path; do not silently replace an older receipt.
        for name, raw in artifacts.items():
            path = root / name
            if path.is_symlink() or (path.exists() and path.read_bytes() != raw):
                block("CONTEXT_OUTPUT_CONFLICT:" + name)
        for name, raw in artifacts.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
    return output, artifacts


def native_registration_bytes(task_spec: dict, holdout_sha256: str,
                              holdout_reference: str | None = None,
                              task_name: str | None = None,
                              template_path: str | None = None,
                              template_sha256: str | None = None,
                              composite: dict | None = None) -> bytes:
    """Same two-key schema consumed by native_run.load_registration."""
    if not isinstance(holdout_sha256, str) or not SHA64.fullmatch(holdout_sha256):
        block("NATIVE_HOLDOUT_SHA_INVALID")
    if not isinstance(task_spec, dict) or task_spec.get("max_attempts") != 1:
        block("NATIVE_TASK_SPEC_INVALID")
    if not isinstance(task_spec.get("base_head_sha"), str) or not SHA40.fullmatch(task_spec["base_head_sha"]):
        block("NATIVE_BASE_HEAD_INVALID")
    result = {"task_spec": task_spec, "holdout_sha256": holdout_sha256}
    if (template_path is None) != (template_sha256 is None):
        block("NATIVE_TEMPLATE_ATTESTATION_INCOMPLETE")
    if template_path is not None:
        safe_rel(template_path)
        if not re.fullmatch(r"pilot/runs/req-[1-9][0-9]*/templates/[a-z][a-z0-9_-]{0,31}[.]task[.]json", template_path):
            block("NATIVE_TEMPLATE_PATH_INVALID")
        if not isinstance(template_sha256, str) or not SHA64.fullmatch(template_sha256):
            block("NATIVE_TEMPLATE_SHA_INVALID")
        result["template_path"] = template_path
        result["template_sha256"] = template_sha256
    if composite is not None:
        from pilot.orchestrator.composite_lot import check_record, CompositeLotBlocked
        try:
            result["composite"] = check_record(composite)
        except CompositeLotBlocked as exc:
            block(str(exc))
    if holdout_reference is not None:
        try:
            result["holdout_ref"] = holdout_ref(task_name, holdout_reference)
        except AgeBlocked as exc:
            block(str(exc))
    return canonical(result)


def native_path(root: Path, task_name: str, native_out: Path) -> Path:
    if not isinstance(task_name, str) or not NATIVE_ID.fullmatch(task_name):
        block("NATIVE_TASK_ID_INVALID")
    if task_name in {"ex6", "ex7", "ex8"}:
        block("HISTORICAL_TASK_IMMUTABLE")
    expected = storage_path("registrations_root", root=root) / (task_name + ".json")
    if native_out != expected and native_out.resolve() != expected.resolve():
        block("NATIVE_TASK_PATH_INVALID")
    destination = expected
    base = storage_path("registrations_root", root=root)
    if base.is_symlink() or destination.is_symlink() or not destination.resolve().is_relative_to(base.resolve()):
        block("NATIVE_TASK_PATH_INVALID")
    return destination


def write_native_registration(root: Path, task_name: str, native_out: Path,
                              task_spec: dict, holdout_sha256: str,
                              holdout_reference: str | None = None,
                              template_path: str | None = None,
                              template_sha256: str | None = None,
                              composite: dict | None = None) -> bytes:
    destination = native_path(root, task_name, native_out)
    payload = native_registration_bytes(task_spec, holdout_sha256,
                                        holdout_reference, task_name,
                                        template_path, template_sha256, composite)
    if destination.exists():
        if not destination.is_file() or destination.read_bytes() != payload:
            block("NATIVE_TASK_EXISTS")
        return payload  # deterministic replay: identical bytes, no rewrite
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation, never overwrite a concurrent registration.
    try:
        with destination.open("xb") as target:
            target.write(payload)
    except FileExistsError:
        block("NATIVE_TASK_EXISTS")
    return payload


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--task-file", type=Path, required=True)
    p.add_argument("--out-task", type=Path)
    p.add_argument("--native-out", type=Path,
                   help="Native task registration at pilot/worker_v08/native_tasks/<t>.json")
    p.add_argument("--holdout-sha256", help="External 64-hex digest, never the oracle body")
    p.add_argument("--holdout-ref", help="Optional pilot/holdouts/<task>.oracle.json.age")
    p.add_argument("--task-name", required=True)
    p.add_argument("--project", required=True)
    p.add_argument("--area", required=True, choices=("BACKEND", "FRONTEND", "DATA", "INFRA"))
    p.add_argument("--lot-path", required=True, action="append")
    p.add_argument("--context-budget-bytes", required=True, type=int)
    args = p.parse_args()
    if not args.out_task and not args.native_out:
        block("TASK_OUTPUT_REQUIRED")
    if args.native_out is None and (args.holdout_sha256 is not None or args.holdout_ref is not None):
        block("NATIVE_TASK_PATH_INVALID")
    if args.native_out is not None:
        native_path(ROOT, args.task_name, args.native_out)
        native_registration_bytes(
            json.loads(args.task_file.read_text("utf-8")).get("task_spec", {}),
            args.holdout_sha256, args.holdout_ref, args.task_name)
    if args.out_task and args.task_file.resolve() == args.out_task.resolve():
        block("TASK_INPUT_IMMUTABLE")
    # Generated task registrations must not overwrite vendor/, production profiles,
    # historical native_tasks/, or any unrelated repository file.
    if args.out_task:
        permitted = (ROOT / "pilot/worker_v08/registered_tasks").resolve()
        candidate = args.out_task.resolve()
        if not candidate.is_relative_to(permitted) or candidate.suffix != ".json":
            block("TASK_OUTPUT_SCOPE_INVALID")
        if args.out_task.exists() or args.out_task.is_symlink():
            block("TASK_OUTPUT_EXISTS")
    task = json.loads(args.task_file.read_text("utf-8"))
    enriched, _ = register(task, project=args.project, area=args.area,
                           lot_paths=args.lot_path, task_name=args.task_name,
                           budget=args.context_budget_bytes)
    if args.native_out:
        spec = enriched["task_spec"] if "task_spec" in enriched else enriched
        write_native_registration(ROOT, args.task_name, args.native_out, spec,
                                  args.holdout_sha256, args.holdout_ref)
    if args.out_task:
        if args.out_task.exists():
            block("TASK_OUTPUT_EXISTS")
        args.out_task.parent.mkdir(parents=True, exist_ok=True)
        args.out_task.write_bytes(canonical(enriched))
    print("LF_PINNED_WORKER_CONTEXT_REGISTERED " + args.task_name)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ContextBlocked, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
