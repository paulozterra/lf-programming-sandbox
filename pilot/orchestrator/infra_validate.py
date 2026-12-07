#!/usr/bin/env python3
"""T3 INFRA admission: exact allowlist dependencies and environment-only DB config."""
from __future__ import annotations
import argparse
from pathlib import Path
import sys
import json
import re
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pilot.orchestrator.infra_lot import DependencyBlocked, deny, installed, policy


def check_infra(root, dependency_ids=None, database=True):
    root = Path(root)
    config = policy()
    observed = installed(root, config)
    required = set(config["requirements_by_area"]["DATA"] if dependency_ids is None
                   else dependency_ids)
    all_ids = {item["id"] for spec in config["targets"].values()
               for item in spec["dependencies"]}
    if required - all_ids:
        deny("DEPENDENCIA_NO_PERMITIDA:" + ",".join(sorted(required-all_ids)))
    for target, spec in config["targets"].items():
        for item in spec["dependencies"]:
            if item["id"] not in required:
                continue
            key = ((target, item["group_id"], item["artifact_id"])
                   if target == "maven" else (target, item["name"]))
            if observed.get(key) != item["version"]:
                deny("T3_DEPENDENCY_MISSING_OR_UNPINNED:" + item["id"])
    if not database:
        return True
    db = config["database"]
    if len(db["config_files"]) != 2:
        deny("T3_CONFIG_POLICY_INVALID")
    props_path = root / db["config_files"][1]
    if props_path.is_symlink() or not props_path.is_file():
        deny("T3_CONFIG_MISSING")
    props = props_path.read_text(encoding="utf-8")
    assignments = {}
    for line in props.splitlines():
        value = line.strip()
        if not value or value.startswith(("#","!")):
            continue
        if "=" not in value:
            deny("T3_PROPERTIES_INVALID")
        key, raw = value.split("=",1)
        if key in assignments:
            deny("T3_PROPERTIES_DUPLICATE")
        assignments[key] = raw.strip()
    for key, value in db["properties"].items():
        if assignments.get(key) != value:
            deny("T3_DATABASE_CONFIG_INVALID:" + key)
    if not db["migration_directory"].startswith(_migrations_prefix()):
        deny("T3_MIGRATION_LOCATION_INVALID")
    return True


def _migrations_prefix():
    """T54 3b: configured migrations root of the DATA area's maven component."""
    import sys as _sys
    from pathlib import Path as _P
    _sys.path.insert(0, str(_P(__file__).resolve().parents[2]))
    from pilot.config import project_config as _project
    found = _project.area_component("DATA", "maven")["migrations_root"]
    if not found:
        deny("T3_MIGRATION_LOCATION_INVALID")
    return found + "/"


def check_data(root, paths, *, objects=False, flyway_history=False, lot_migration=None):
    root = Path(root)
    target = policy()["database"]["migration_directory"]
    # The planner places rollback beside migration, outside Flyway's location.
    migration_dir = Path(target.rstrip("/"))
    if migration_dir.name != "migration" or migration_dir.is_absolute():
        deny("T3_MIGRATION_LOCATION_INVALID")
    rollback = migration_dir.with_name("rollback").as_posix() + "/"
    if not paths:
        deny("T3_DATA_MIGRATIONS_MISSING")
    migrations, rollbacks = set(), set()
    for name in paths:
        if not isinstance(name, str):
            deny("T3_DATA_MIGRATION_PATH_INVALID")
        if name.startswith(target):
            match = re.fullmatch(r"V([0-9]+__[a-z][a-z0-9_]*[.]sql)",
                                 name.removeprefix(target))
            identities = migrations
        elif name.startswith(rollback):
            match = re.fullmatch(r"U([0-9]+__[a-z][a-z0-9_]*[.]sql)",
                                 name.removeprefix(rollback))
            identities = rollbacks
        else:
            deny("T3_DATA_MIGRATION_PATH_INVALID")
        if not match:
            deny("T3_DATA_MIGRATION_PATH_INVALID")
        p = root / name
        if (any((root / parent).is_symlink() for parent in Path(name).parents)
                or p.is_symlink() or not p.is_file()):
            deny("T3_DATA_MIGRATION_FILE_MISSING")
        identities.add(match.group(1))
    # CHG-0873: a lot that only rewrites an integrated rollback U<n> names
    # its integrated migration V<n> (--lot-migration, read-only); the rollback
    # pairs with it. Without it a rollback pairs only with the lot's migration.
    integrated = set()
    if lot_migration is not None:
        match = (re.fullmatch(r"V([0-9]+__[a-z][a-z0-9_]*[.]sql)", lot_migration.removeprefix(target))
                 if isinstance(lot_migration, str) and lot_migration.startswith(target) else None)
        p = root / lot_migration if match else None
        if (not match or migrations or rollbacks != {match.group(1)}
                or any((root / parent).is_symlink() for parent in Path(lot_migration).parents)
                or p.is_symlink() or not p.is_file()):
            deny("T3_DATA_ROLLBACK_UNPAIRED")
        integrated = {match.group(1)}
    if not rollbacks <= migrations | integrated:
        deny("T3_DATA_ROLLBACK_UNPAIRED")
    if not migrations and not integrated:
        deny("T3_DATA_MIGRATIONS_MISSING")
    if objects:
        _check_not_recreated(root, target, [n for n in paths if n.startswith(target)])
    if flyway_history:
        _check_flyway_history(root, [n for n in paths if n.startswith(rollback)])
    return True


# CHG-0871 (STD-DB-08, only lots planned with data_visible "V3" pass
# --flyway-history; only the lot's own rollbacks are read, never the rest of
# the repository): U<n> must end by removing its own version from Flyway's
# history, guarded for databases without it, so Flyway applies V<n> again on
# the next start. Without it the service starts on a schema without V<n>.
FLYWAY_DELETE = re.compile(
    r"delete\s+from\s+(?:public\s*\.\s*)?flyway_schema_history\s+where\s+version\s*=\s*'([0-9]+)'",
    re.IGNORECASE)
FLYWAY_GUARD = re.compile(r"to_regclass\s*\(\s*'(?:public\.)?flyway_schema_history'\s*\)", re.IGNORECASE)
FLYWAY_OTHER = re.compile(
    r"(?:update|truncate|drop\s+table|alter\s+table|insert\s+into)\s+(?:if\s+exists\s+)?"
    r"(?:only\s+)?(?:public\s*\.\s*)?flyway_schema_history\b", re.IGNORECASE)


def _check_flyway_history(root, rollbacks):
    for name in rollbacks:
        own = re.fullmatch(r"U([0-9]+)__[a-z][a-z0-9_]*[.]sql", Path(name).name).group(1)
        text = re.sub(r"--[^\n]*", "", (root / name).read_text("utf-8"))
        versions = [str(int(v)) for v in FLYWAY_DELETE.findall(text)]
        if not versions or not FLYWAY_GUARD.search(text):
            deny("T3_DATA_ROLLBACK_FLYWAY_HISTORY_MISSING:" + Path(name).name)
        if versions != [str(int(own))] or FLYWAY_OTHER.search(text):
            deny("T3_DATA_ROLLBACK_FLYWAY_HISTORY_INVALID:" + Path(name).name)


def _check_not_recreated(root, target, lot):
    """CHG-0795 (EKB T3_DATA_OBJECT_RECREATED; only lots planned with the
    schema index pass --objects): the lot's migration must not create again
    what an earlier migration of the same directory created (any table; an
    index, sequence, type or view the lot did not drop first). The
    integrated schema is extended, never recreated."""
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from pilot.orchestrator import schema_index
    for name in lot:
        own = int(schema_index.MIGRATION.fullmatch(Path(name).name).group(1))
        prior = [(root / rel).read_text("utf-8")
                 for version, _, rel in schema_index.migration_files(root, target.rstrip("/"))
                 if version < own]
        hits = schema_index.recreated(prior, (root / name).read_text("utf-8"))
        if hits:
            deny("T3_DATA_OBJECT_RECREATED:" + ",".join(hits))


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,default=Path("."))
    p.add_argument("--check-infra",action="store_true")
    p.add_argument("--dependency-id",action="append",default=[])
    p.add_argument("--database",action="store_true")
    p.add_argument("--check-data",nargs="*")
    # CHG-0795: the recreation gate of check_data (DATA "V2" lots only).
    p.add_argument("--objects",action="store_true")
    # CHG-0871: the Flyway history step of the lot's rollbacks ("V3" lots only).
    p.add_argument("--flyway-history",action="store_true")
    # CHG-0873: the integrated migration of a lot that only rewrites its rollback.
    p.add_argument("--lot-migration",default=None)
    args=p.parse_args()
    try:
        if args.check_infra:
            check_infra(args.root, args.dependency_id or None,
                        database=args.database)
        if args.check_data is not None:
            check_data(args.root,args.check_data,objects=args.objects,
                       flyway_history=args.flyway_history,
                       lot_migration=args.lot_migration)
    except (DependencyBlocked, OSError,ValueError) as exc:
        print("BLOCKED:"+str(exc))
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
