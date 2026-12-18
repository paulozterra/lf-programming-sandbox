#!/usr/bin/env python3
"""CHG-1100: esquema DEPLOY_HANDOFF_PACKAGE_V2 y su validador.

El paquete de despliegue es el contrato entre la ruta de Programación y
Despliegue (plantilla de Ronald). Este módulo:

- valida un paquete contra ``deploy_handoff_package_v2.schema.json``;
- aplica las reglas que el esquema no puede expresar (unidades del perfil,
  secretos con nombre de secreto, orden de migraciones, huella, nada con forma
  de credencial);
- lista cada hueco (un ``null`` o un marcador ``<...>``) como
  ``PACKAGE_GAP:<campo>``: un hueco es válido en el esquema, pero se reporta.

Sin red y sin dependencias del resto de la ruta: solo ``jsonschema`` (fijado en
``pilot/worker_v08/python_runtime_requirements.txt``).

Uso::

    python3 pilot/deploy/package_v2.py validate deploy/packages/<nombre>.json [--profile P] [--json]
    python3 pilot/deploy/package_v2.py sha256 deploy/packages/<nombre>.json
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = Path(__file__).resolve().parent / "deploy_handoff_package_v2.schema.json"
PROFILES_DIR = "pilot/config/projects"
SCHEMA_VERSION = "DEPLOY_HANDOFF_PACKAGE_V2"
REPORT_VERSION = "DEPLOY_PACKAGE_VALIDATION_V1"
GAP = "PACKAGE_GAP"
PLACEHOLDER = re.compile(r"<[^<>]+>\Z")

# Nada del paquete puede tener forma de credencial: el paquete solo nombra secretos.
CREDENTIAL_SHAPES = (
    re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-(ant-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53}"),
    re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"),
    re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)\s*[=:]\s*\S+"),
)


class PackageError(ValueError):
    """The package cannot be read as JSON."""


def load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def canonical_bytes(package: dict) -> bytes:
    """Canonical form: package_sha256 = null, sorted keys, no spaces, UTF-8."""
    clone = copy.deepcopy(package)
    if isinstance(clone.get("identity"), dict):
        clone["identity"]["package_sha256"] = None
    return json.dumps(clone, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def package_sha256(package: dict) -> str:
    return hashlib.sha256(canonical_bytes(package)).hexdigest()


def seal(package: dict) -> dict:
    """Return a copy with identity.package_sha256 set to its canonical hash."""
    sealed = copy.deepcopy(package)
    sealed["identity"]["package_sha256"] = package_sha256(sealed)
    return sealed


def _is_hole(value: object) -> bool:
    return value is None or (isinstance(value, str) and PLACEHOLDER.fullmatch(value) is not None)


def _gap(field: str, **where: str) -> dict:
    item = {"code": f"{GAP}:{field}", "field": field}
    item.update({k: v for k, v in where.items() if v is not None})
    return item


def gaps(package: dict) -> list[dict]:
    """Every hole in a schema-valid package, with a generic field name.

    The field name has no indexes (``units.build.dockerfile``,
    ``runtime.health_path``) and the unit, migration or lot goes apart, so the
    code matches what the deployment receipt reports.
    """
    found: list[dict] = []
    identity = package.get("identity", {})
    for key in ("commit_sha", "pr", "chg", "merged_at", "package_sha256"):
        if _is_hole(identity.get(key)):
            found.append(_gap(f"identity.{key}"))
    for lot in identity.get("lots", []):
        for key in ("pr", "chg"):
            if _is_hole(lot.get(key)):
                found.append(_gap(f"identity.lots.{key}", lot=lot.get("lot")))
    units = package.get("units", [])
    runtime = package.get("runtime", {})
    for unit in units:
        name = unit.get("name")
        if _is_hole(unit.get("build", {}).get("dockerfile")):
            found.append(_gap("units.build.dockerfile", unit=name))
        if name not in runtime:
            found.append(_gap("runtime", unit=name))
    for name, spec in runtime.items():
        for key in ("port", "health_path"):
            if _is_hole(spec.get(key)):
                found.append(_gap(f"runtime.{key}", unit=name))
    database = package.get("database", {})
    migrations = database.get("migrations", [])
    if migrations and not database.get("path"):
        found.append(_gap("database.path"))
    for item in migrations:
        if _is_hole(item.get("checksum")):
            found.append(_gap("database.migrations.checksum", file=item.get("file")))
    quality = package.get("quality", {})
    for key in ("ci_run", "integration_tests"):
        if _is_hole(quality.get(key)):
            found.append(_gap(f"quality.{key}"))
    return found


def _strings(value: object, path: str = ""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _strings(item, f"{path}[{index}]")
    elif isinstance(value, str):
        yield path, value


def _schema_errors(package: object) -> list[str]:
    import jsonschema  # fijado en python_runtime_requirements.txt

    validator = jsonschema.Draft202012Validator(
        load_schema(), format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)
    errors = []
    for error in sorted(validator.iter_errors(package), key=lambda e: list(e.absolute_path)):
        where = ".".join(str(p) for p in error.absolute_path) or "$"
        errors.append(f"SCHEMA:{where}:{error.validator}")
    return errors


def _rule_errors(package: dict, deploy_profile: dict | None) -> list[str]:
    errors: list[str] = []
    units = package["units"]
    names = [u["name"] for u in units]
    for name in sorted({n for n in names if names.count(n) > 1}):
        errors.append(f"UNIT_DUPLICATE:{name}")
    for name in sorted(set(package["runtime"]) - set(names)):
        errors.append(f"RUNTIME_UNIT_UNKNOWN:{name}")
    for name, spec in package["runtime"].items():
        env_names = [e["name"] for e in spec["env"]]
        for env in sorted({n for n in env_names if env_names.count(n) > 1}):
            errors.append(f"ENV_DUPLICATE:{name}.{env}")
        for env in spec["env"]:
            if env["secret"] and not env.get("secret_ref"):
                errors.append(f"SECRET_REF_MISSING:{name}.{env['name']}")
    migrations = package["database"]["migrations"]
    orders = sorted(m["order"] for m in migrations)
    if orders != list(range(1, len(migrations) + 1)):
        errors.append("MIGRATION_ORDER_INVALID")
    files = [m["file"] for m in migrations]
    for file in sorted({f for f in files if files.count(f) > 1}):
        errors.append(f"MIGRATION_DUPLICATE:{file}")
    for path, text in _strings(package):
        if any(p.search(text) for p in CREDENTIAL_SHAPES):
            errors.append(f"CREDENTIAL_SHAPED:{path}")
    declared = package["identity"].get("package_sha256")
    if isinstance(declared, str) and re.fullmatch(r"[0-9a-f]{64}", declared):
        if declared != package_sha256(package):
            errors.append("PACKAGE_SHA256_MISMATCH")
    if deploy_profile is not None:
        profile_units = {u["name"]: u for u in deploy_profile.get("units", [])}
        for unit in units:
            spec = profile_units.get(unit["name"])
            if spec is None:
                errors.append(f"UNIT_NOT_IN_PROFILE:{unit['name']}")
                continue
            pairs = [("platform", unit["platform"], spec.get("platform")),
                     ("build.context", unit["build"]["context"], (spec.get("build") or {}).get("context")),
                     ("build.dockerfile", unit["build"]["dockerfile"], (spec.get("build") or {}).get("dockerfile"))]
            runtime = package["runtime"].get(unit["name"])
            if runtime is not None:
                pairs += [("port", runtime["port"], spec.get("port")),
                          ("health_path", runtime["health_path"], spec.get("health_path"))]
            for field, have, want in pairs:
                # A hole is a gap, not a mismatch; only two known values can disagree.
                if not _is_hole(have) and want is not None and have != want:
                    errors.append(f"PROFILE_MISMATCH:{unit['name']}.{field}")
        allowed = deploy_profile.get("environments")
        if allowed is not None and "environments" in package:
            for env in package["environments"]:
                if env not in allowed:
                    errors.append(f"ENVIRONMENT_NOT_IN_PROFILE:{env}")
    return errors


def validate(package: object, deploy_profile: dict | None = None) -> dict:
    """Validate one package. ``deploy_profile`` is the profile's ``deploy`` section.

    Returns a report; ``valid`` ignores gaps (they are listed, not rejected).
    """
    errors = _schema_errors(package)
    notes: list[str] = []
    found: list[dict] = []
    if not errors:
        errors = _rule_errors(package, deploy_profile)
        found = gaps(package)
    if deploy_profile is None:
        notes.append("PROFILE_DEPLOY_NOT_CHECKED")
    return {
        "schema_version": REPORT_VERSION,
        "valid": not errors,
        "errors": errors,
        "gaps": found,
        "notes": notes,
    }


def find_deploy_profile(project: str, *, root: Path = ROOT) -> tuple[Path, dict] | None:
    """Find the profile whose project_id or deploy.project_name is ``project``.

    Reads the profiles as plain JSON (no project_config dependency). A profile
    without a ``deploy`` section does not deploy and is never matched.
    """
    directory = Path(root) / PROFILES_DIR
    if not directory.is_dir():
        return None
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        deploy = data.get("deploy") if isinstance(data, dict) else None
        if not isinstance(deploy, dict):
            continue
        if project in (data.get("project_id"), deploy.get("project_name")):
            return path, deploy
    return None


def read_package(path: Path) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise PackageError(f"PACKAGE_UNREADABLE:{path}") from exc


def format_report(name: str, report: dict) -> list[str]:
    lines = [f"{name}: {'VALID' if report['valid'] else 'INVALID'}"]
    lines += [f"  {e}" for e in report["errors"]]
    for gap in report["gaps"]:
        where = " ".join(f"{k}={v}" for k, v in gap.items() if k not in ("code", "field"))
        lines.append(f"  {gap['code']}" + (f" {where}" if where else ""))
    lines += [f"  note: {n}" for n in report["notes"]]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("validate", help="validate one or more packages")
    check.add_argument("packages", nargs="+", type=Path)
    check.add_argument("--profile", type=Path,
                       help="project profile JSON (its deploy section); default: find by project")
    check.add_argument("--no-profile", action="store_true",
                       help="do not check units against a profile")
    check.add_argument("--json", action="store_true")
    digest = sub.add_parser("sha256", help="print the canonical package_sha256")
    digest.add_argument("package", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "sha256":
        print(package_sha256(read_package(args.package)))
        return 0

    explicit = None
    if args.profile is not None:
        explicit = json.loads(args.profile.read_text(encoding="utf-8")).get("deploy")
        if not isinstance(explicit, dict):
            print(f"PROFILE_WITHOUT_DEPLOY:{args.profile}", file=sys.stderr)
            return 2
    results = {}
    for path in args.packages:
        try:
            package = read_package(path)
        except PackageError as exc:
            results[str(path)] = {"schema_version": REPORT_VERSION, "valid": False,
                                  "errors": [str(exc)], "gaps": [], "notes": []}
            continue
        profile = explicit
        if profile is None and not args.no_profile and isinstance(package, dict):
            found = find_deploy_profile(str(package.get("project", "")))
            profile = found[1] if found else None
        results[str(path)] = validate(package, profile)
    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False, sort_keys=True))
    else:
        for name, report in results.items():
            print("\n".join(format_report(name, report)))
    return 0 if all(r["valid"] for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
