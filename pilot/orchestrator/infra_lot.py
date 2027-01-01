#!/usr/bin/env python3
"""T3: deterministic missing-dependency admission, never edits build manifests."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
POLICY = HERE / "dependency_allowlist_v1.json"
SAFE_ID = re.compile(r"[a-z][a-z0-9-]*\Z")


class DependencyBlocked(ValueError):
    pass


def deny(reason):
    raise DependencyBlocked(reason)


# CHG-1141 (E3 B2): the sandbox keeps POLICY; every other project has its own
# list here and never inherits the sandbox's paths or dependencies.
PROJECT_POLICIES = "pilot/orchestrator/dependency_allowlists"
MANAGED = "MANAGED"   # the version comes from the target's imported BOM
NOT_FROM_BOM = "NOT_FROM_BOM"   # declared without version, but the BOM does not decide it


def policy_ref(project=None):
    """Repository path of the project's list (the active project's by default)."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from pilot.config import project_config
    try:
        name = project or project_config.active_project(root=project_config.CONFIG_ROOT)
    except project_config.ProjectConfigError:
        deny("T3_ALLOWLIST_INVALID")
    if name == project_config.LEGACY_COMMANDS_PROJECT:
        return "pilot/orchestrator/" + POLICY.name
    return f"{PROJECT_POLICIES}/{name}.json"


def policy_file(project=None):
    ref = policy_ref(project)
    if not ref.startswith(PROJECT_POLICIES + "/"):
        return POLICY
    path = ROOT / ref
    if path.is_symlink() or not path.is_file():
        deny("T3_ALLOWLIST_PROJECT_MISSING")
    return path


def base_root(root):
    """Where the manifests of the planned code are. The sandbox's are always
    this checkout's (its planning root may be a staging folder with only the
    request); CHG-1148: another project's come with the tree it is planned on,
    never with this repository."""
    return ROOT if policy_file() == POLICY else Path(root)


def allowed_paths(config):
    """The exact files an INFRA lot may write."""
    targets = config["targets"].values()
    return (set(config["database"]["config_files"]) | {t["manifest"] for t in targets}
            | {t["lockfile"] for t in targets if t.get("lockfile")})


def policy(project=None):
    source = policy_file(project)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        deny("T3_ALLOWLIST_INVALID")
    if (data.get("schema_version") != "T3_DEPENDENCY_ALLOWLIST_V1"
            or data.get("infra", {}).get("area") != "INFRA"
            or data["infra"].get("profile_area") != "BACKEND"
            or not isinstance(data.get("targets"), dict)
            or not isinstance(data.get("requirements_by_area"), dict)):
        deny("T3_ALLOWLIST_INVALID")
    seen = set()
    for target, spec in data["targets"].items():
        if target not in ("maven", "npm") or not isinstance(spec.get("dependencies"), list):
            deny("T3_ALLOWLIST_INVALID")
        bom = spec.get("bom")
        if (spec.get("version_strategy") == "BOM") != (bom is not None) or (bom is not None and (
                target != "maven" or not isinstance(bom, dict) or set(bom) != {"group_id", "artifact_id"})):
            deny("T3_ALLOWLIST_INVALID")
        for item in spec["dependencies"]:
            if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                    or not SAFE_ID.fullmatch(item["id"])
                    or not isinstance(item.get("version"), str)
                    or not (item["version"] == MANAGED if bom is not None else
                            re.fullmatch(r"[0-9]+(?:[.][0-9]+)*(?:[.-][a-zA-Z0-9]+)*", item["version"]))
                    or item["id"] in seen):
                deny("T3_ALLOWLIST_INVALID")
            seen.add(item["id"])
    for area, ids in data["requirements_by_area"].items():
        if area not in ("DATA", "BACKEND", "FRONTEND") or not isinstance(ids, list):
            deny("T3_ALLOWLIST_INVALID")
        if any(identifier not in seen for identifier in ids):
            deny("T3_ALLOWLIST_INVALID")
    return data


def _manifest(root, name):
    # Only checked-out project manifests. Never read a file supplied by analysis.
    p = Path(root) / name
    if p.is_symlink() or not p.is_file():
        deny("T3_BASE_MANIFEST_MISSING")
    return p.read_text(encoding="utf-8")


def _bom_imported(tree, ns, bom):
    """The manifest imports the BOM at one exact version (literal or property)."""
    found = [e for e in tree.findall("m:dependencyManagement/m:dependencies/m:dependency", ns)
             if (e.findtext("m:groupId", "", ns), e.findtext("m:artifactId", "", ns))
             == (bom["group_id"], bom["artifact_id"])]
    if len(found) != 1 or found[0].findtext("m:scope", "", ns) != "import":
        return False
    version = found[0].findtext("m:version", "", ns).strip()
    prop = re.fullmatch(r"[$][{]([A-Za-z0-9._-]+)[}]", version)
    if prop:
        version = tree.findtext("m:properties/m:" + prop[1], "", ns).strip()
    return re.fullmatch(r"[0-9]+(?:[.][0-9]+)+(?:[.-][a-zA-Z0-9]+)*", version) is not None


def _overridden(tree, ns, bom):
    """The coordinates whose version the manifest takes from somewhere else
    than the BOM, or None when that cannot be told for any of them. In Maven an
    entry of dependencyManagement wins over an imported BOM, and a parent,
    another BOM or a profile may carry one that is not visible here."""
    if tree.find("m:parent", ns) is not None:
        return None
    for profile in tree.findall("m:profiles/m:profile", ns):
        if any(profile.find("m:" + part, ns) is not None
               for part in ("dependencyManagement", "dependencies", "properties")):
            return None
    found = set()
    for entry in tree.findall("m:dependencyManagement/m:dependencies/m:dependency", ns):
        key = tuple(entry.findtext("m:" + part, "", ns).strip() for part in ("groupId", "artifactId"))
        if key == (bom["group_id"], bom["artifact_id"]):
            continue
        if entry.findtext("m:scope", "", ns).strip() == "import" or any("$" in part for part in key):
            return None
        found.add(key)
    return found


def installed(root, config):
    observed = {}
    targets = config["targets"]
    if "maven" in targets:
        xml = _manifest(root, targets["maven"]["manifest"])
        try:
            tree = ET.fromstring(xml)
        except ET.ParseError:
            deny("T3_POM_INVALID")
        ns = {"m": "http://maven.apache.org/POM/4.0.0"}
        bom = targets["maven"].get("bom")
        managed = bom is not None and _bom_imported(tree, ns, bom)
        overridden = _overridden(tree, ns, bom) if managed else set()
        for entry in tree.findall("m:dependencies/m:dependency", ns):
            g = entry.findtext("m:groupId", default="", namespaces=ns)
            a = entry.findtext("m:artifactId", default="", namespaces=ns)
            v = entry.findtext("m:version", default=None, namespaces=ns)
            if v is None and managed:
                v = MANAGED if overridden is not None and (g, a) not in overridden else NOT_FROM_BOM
            observed[("maven", g, a)] = v
    if "npm" in targets:
        pkg = json.loads(_manifest(root, targets["npm"]["manifest"]))
        if not isinstance(pkg, dict):
            deny("T3_NPM_MANIFEST_INVALID")
        for group in ("dependencies", "devDependencies"):
            for name, version in pkg.get(group, {}).items():
                observed[("npm", name)] = version
    return observed


def requirements(atoms, package, config):
    areas = {a["area"] for a in atoms if a.get("area") in ("DATA", "BACKEND", "FRONTEND")}
    required = set()
    for area in areas:
        required.update(config["requirements_by_area"].get(area, []))
    # The only supported explicit request is typed dependency IDs from the
    # source package. Unknown IDs block; never guess a Maven/npm coordinate.
    explicit = package.get("dependency_requirements", [])
    if not isinstance(explicit, list):
        deny("DEPENDENCIA_NO_PERMITIDA")
    known = {item["id"] for spec in config["targets"].values()
             for item in spec["dependencies"]}
    requirements = {r["requirement_id"]:r for r in package.get("requirements", [])}
    for entry in explicit:
        if not isinstance(entry, dict) or entry.get("id") not in known:
            deny("DEPENDENCIA_NO_PERMITIDA")
        rid = entry.get("requirement_id")
        source = entry.get("source_ref")
        if (not isinstance(rid,str) or rid not in requirements
                or not isinstance(source,str)
                or source not in requirements[rid].get("evidence_refs", [])):
            deny("DEPENDENCIA_SIN_FUENTE")
        required.add(entry["id"])
    if required - known:
        deny("DEPENDENCIA_NO_PERMITIDA:" + ",".join(sorted(required-known)))
    return sorted(required)


def unresolved(package, atoms, root=ROOT):
    config = policy()
    ids = requirements(atoms, package, config)
    observed = installed(root, config)
    missing = []
    for target, spec in config["targets"].items():
        for item in spec["dependencies"]:
            if item["id"] not in ids:
                continue
            if target == "maven":
                key = (target, item["group_id"], item["artifact_id"])
            else:
                key = (target, item["name"])
            found = observed.get(key)
            if found is None:
                missing.append({**item, "target": target})
            elif found != item["version"]:
                deny("DEPENDENCIA_VERSION_NO_PERMITIDA:" + item["id"])
    return missing, config


def expected_config_missing(root, config):
    db = config["database"]
    # The Worker rejects .env.* paths. DB credentials are injected by the
    # local/CI runner; T3 only owns the Maven manifest and properties file.
    if len(db["config_files"]) != 2:
        deny("T3_CONFIG_POLICY_INVALID")
    props_path = Path(root) / db["config_files"][1]
    if props_path.is_symlink() or not props_path.is_file():
        return True
    props = props_path.read_text(encoding="utf-8")
    return any((key + "=" + value) not in props.splitlines()
               for key, value in db["properties"].items())


def infra_atom(package, atoms, root=ROOT):
    missing, config = unresolved(package, atoms, root)
    if not missing and not (any(a.get("area") == "DATA" for a in atoms)
                            and expected_config_missing(root, config)):
        return None
    db = config["database"]
    if not any(a.get("area") == db["requires_area"] for a in atoms):
        # Generic dependency-only INFRA may modify manifest, not DB config.
        paths = sorted({
            entry for item in missing
            for entry in (
                [config["targets"][item["target"]]["manifest"]] +
                ([config["targets"]["npm"]["lockfile"]] if item["target"]=="npm" else [])
            )
        })
    else:
        paths = list(db["config_files"])
    if not paths or len(paths) > config["infra"]["max_changed_files"]:
        deny("T3_INFRA_SCOPE_INVALID")
    impacted = [a for a in atoms if a["area"] in ("DATA", "BACKEND", "FRONTEND")]
    identifiers = sorted({rid for a in impacted for rid in a.get("requirement_ids", [])})
    if not identifiers:
        deny("T3_INFRA_REQUIREMENTS_MISSING")
    signature = hashlib.sha256(("\n".join(paths) + "|" + ",".join(x["id"] for x in missing)).encode()).hexdigest()[:12]
    return {
        "atom_id": "ATOM-INFRA-" + signature,
        "scope_id": "INFRA-" + signature, "front_id": "T3-INFRA-" + signature,
        "area": "INFRA", "functional_module": "infra-" + signature,
        "requirement_ids": identifiers, "paths": paths, "depends_on": [],
        "outcome_id": "OUTCOME-INFRA-" + signature,
        "business_outcome": "Preparar únicamente dependencias permitidas y configuración de base trazada",
        "missing_dependencies": missing,
        "policy_ref": policy_ref(),
        "source_refs": sorted({x.get("front_id", "") for x in impacted if x.get("front_id")})
    }
