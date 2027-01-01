#!/usr/bin/env python3
"""CP3.3: bootstrap only the pinned SQL selector on a *fresh local disposable* PG17.

Never connects to Supabase; rejects nonlocal/nonempty/non-opted-in databases.
The SQL is the byte-pinned LF source, not a rewritten selector.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys

# CHG-1208 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

PINNED = Path(__file__).resolve().parents[1] / "lf_producers_pinned"
SELECTOR = PINNED / "selector_experimental"
sys.path.insert(0, str(SELECTOR / "tests"))
from test_parity import TABLES, FUNCTIONS, run_psql
from test_experimental import guard, reference


def dsn_checked() -> str:
    dsn = os.environ.get("SELECTOR_EXP_TEST_DSN", "")
    if os.environ.get("SELECTOR_EXP_DISPOSABLE_DB") != "YES" or not dsn:
        raise ValueError("SELECTOR_REQUIERE_ENTORNO")
    # The pinned guard checks localhost, the disposable selector_exp_test_ name,
    # real host and zero user relations, BEFORE any SQL is installed.
    return dsn


def bootstrap() -> None:
    dsn = dsn_checked()
    guard(dsn)
    for path in ("original/schema/bootstrap.sql", "original/schema/tables.sql",
                 "original/schema/constraints.sql"):
        run_psql(dsn, file=SELECTOR / path)
    for name in TABLES:
        run_psql(dsn, file=SELECTOR / "original/data" / (name + ".sql"))
    for name in FUNCTIONS:
        run_psql(dsn, file=SELECTOR / "original/functions" / name)
    # Verify the untouched original fixture BEFORE extending it.
    reference(dsn)
    for path in ("experimental/seed_profiles_exp.sql",
                 "experimental/area_policy_exp.sql",
                 "experimental/functions_exp.sql"):
        run_psql(dsn, file=SELECTOR / path)
    print("CP33_PINNED_LOCAL_SELECTOR_BOOTSTRAP_PASS")


def seed_t1_patterns():
    """Opt-in, after historical byte-for-byte regressions, disposable DB only."""
    if os.environ.get("ATOMIZE_T1_SELECTOR") != "YES":
        raise ValueError("ATOM_T1_SELECTOR_OPT_IN_REQUIRED")
    dsn = dsn_checked()
    # T1 routes are versioned project metadata in a local disposable DB only.
    # The original pinned selector SQL and seed remain byte-identical.
    # CHG-1144 (D6): a product seeds its own name and prefixes.
    from pilot.config import project_config
    from pilot.orchestrator.atomize import _rules
    rules = _rules()
    sandbox = project_config.active_project(
        root=project_config.CONFIG_ROOT) == project_config.LEGACY_COMMANDS_PROJECT
    patterns = rules.get("project_patterns", {})
    if rules.get("schema_version") != "T1_ATOMIZE_RULES_V1":
        raise ValueError("ATOM_RULES_INVALID")
    for area, prefix in sorted(patterns.items()):
        if (area not in ("BACKEND", "FRONTEND", "DATA") or not
                isinstance(prefix, str) or not prefix.endswith("/") or
                (sandbox and not prefix.startswith(("apps/", "frontend/", "db/"))) or
                ".." in prefix or "'" in prefix):
            raise ValueError("ATOM_PROJECT_PATTERN_INVALID")
        run_psql(dsn, sql=("INSERT INTO public.lf_project_area_pattern_exp"
            "(project_ref,area,path_prefix) VALUES "
            "('" + project_config.project_ref() + "','" + area + "','" + prefix + "') ON CONFLICT DO NOTHING"))
    print("ATOM_T1_SELECTOR_PATTERNS_READY")




if __name__ == "__main__":
    try:
        if "--t1-patterns" in sys.argv[1:]:
            if sys.argv[1:] != ["--t1-patterns"]:
                raise ValueError("SELECTOR_ARGUMENTS_INVALID")
            seed_t1_patterns()
        elif not sys.argv[1:]:
            bootstrap()
        else:
            raise ValueError("SELECTOR_ARGUMENTS_INVALID")
    except (ValueError, RuntimeError, OSError) as exc:
        print("SELECTOR_REQUIERE_ENTORNO", file=sys.stderr)
        sys.exit(1)
