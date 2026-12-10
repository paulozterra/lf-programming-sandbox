#!/usr/bin/env python3
"""CHG-0908: the backend's automated tests never write the application's schema.

    backend_test_isolation.py [--root .]

The backend's tests start the real application context against the database
of DB_URL, the same database the application, the visible commands and the
hidden exam use. A test that seeds a row (req1226backend3: the demo account
with a test-only password hash, kept by ON CONFLICT DO NOTHING) changed what
the application saw afterwards, depending on which test class ran first.

The build gives every test context its own schema instead: the project's
maven component (pilot/config) declares, in maven-surefire-plugin's
systemPropertyVariables, spring.flyway.schemas and
spring.datasource.hikari.schema with the same schema, never "public". The
product test TestDatabaseIsolationTest checks it at run time (it runs in the
visible "backend-package", in the Worker, the examiner and the CI); this lint
checks it statically and that no file of the component's test roots moves a
test back to another database or schema.

Prints one JSON line; exit 0 on PASS, 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

NS = "{http://maven.apache.org/POM/4.0.0}"
KEYS = ("spring.flyway.schemas", "spring.datasource.hikari.schema")
SCHEMA = re.compile(r"[a-z][a-z0-9_]{0,62}")
# Configuration that would send a test somewhere else than its own schema.
OVERRIDE = re.compile(
    r"spring\.datasource\.(?:url|hikari\.schema|hikari\.connection-init-sql)"
    r"|spring\.flyway\.(?:schemas|default-schema|url)"
    r"|SPRING_DATASOURCE_(?:URL|HIKARI_SCHEMA)|SPRING_FLYWAY_(?:SCHEMAS|DEFAULT_SCHEMA|URL)"
    r"|currentSchema\s*=", re.IGNORECASE)
TEXT_SUFFIXES = (".java", ".kt", ".properties", ".yml", ".yaml", ".xml", ".json", ".sql")


def component() -> dict:
    from pilot.config import project_config
    return project_config.area_component("BACKEND", "maven")


def surefire_schema(pom: Path) -> tuple[str | None, list[str]]:
    """The schema the build gives the tests, or None with the findings."""
    try:
        tree = ET.parse(pom)
    except (OSError, ET.ParseError):
        return None, ["BACKEND_TEST_DB_POM_UNREADABLE"]
    values: dict[str, list[str]] = {key: [] for key in KEYS}
    for plugin in tree.getroot().iter(NS + "plugin"):
        if (plugin.findtext(NS + "artifactId") or "").strip() != "maven-surefire-plugin":
            continue
        for variables in plugin.iter(NS + "systemPropertyVariables"):
            for key in KEYS:
                for node in variables.findall(NS + key):
                    values[key].append((node.text or "").strip())
    found = {value for key in KEYS for value in values[key]}
    if any(len(values[key]) != 1 for key in KEYS) or len(found) != 1:
        return None, ["BACKEND_TEST_DB_ISOLATION_MISSING"]
    schema = found.pop()
    if not SCHEMA.fullmatch(schema) or schema == "public":
        return None, ["BACKEND_TEST_DB_ISOLATION_INVALID"]
    return schema, []


def overrides(root: Path, test_roots: list[str]) -> list[str]:
    found = []
    for rel in test_roots:
        base = root / rel
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
                continue
            try:
                text = path.read_text("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if OVERRIDE.search(text):
                found.append("BACKEND_TEST_DB_OVERRIDE:" + path.relative_to(root).as_posix())
    return found


def check(root: Path, backend: dict | None = None) -> dict:
    backend = backend or component()
    schema, findings = surefire_schema(root / backend["build_file"])
    findings += overrides(root, list(backend.get("test_roots") or []))
    if findings:
        return {"status": "FAIL", "code": findings[0].split(":", 1)[0], "findings": findings}
    return {"status": "PASS", "schema": schema}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    result = check(args.root.resolve())
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
