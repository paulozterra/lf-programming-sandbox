#!/usr/bin/env python3
"""T7 safe main-request admission, reusing the pinned A1-A9 / T1-T4 stages.

Refuses untyped semantic interpretation, reuse ambiguity and incomplete
catalogue formats. Never fabricates an oracle, selector or code rewrite.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path, storage

import argparse
import json
import os
import subprocess
from pathlib import Path
import re
import sys

from analysis.host.request_catalog import resolve, CatalogueBlocked
from analysis.host.run_a1_a9_fixture import run_f4
from pilot.orchestrator import atomize, plan_lots, generate_chain, intake
from pilot.orchestrator.reuse_assessment import write_assessment, ReuseBlocked
from pilot.orchestrator.analysis_report import write as write_analysis_report, ReportBlocked

SAFE = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


class EntryBlocked(ValueError):
    pass


def process(root: Path, slug: str, base_sha: str) -> dict:
    if not SAFE.fullmatch(slug):
        raise EntryBlocked("PEDIDO_AMBIGUO")
    folder = storage_path("requests_root", root=root) / slug
    request = folder / "request.md"
    if folder.is_symlink() or request.is_symlink() or not request.is_file():
        raise EntryBlocked("PEDIDO_AMBIGUO")
    raw = request.read_bytes()
    code, source = resolve(root, raw)
    if source.resolve() != source.absolute() or source.is_symlink():
        raise EntryBlocked("PANTALLA_NO_EN_CATALOGO")
    pin = json.loads((source / "SOURCE_PIN.json").read_text("utf-8"))
    if pin.get("schema_version") not in ("SBX_FIXTURE_PIN_V1",
                                         "SOURCE_SCREEN_PIN_V1"):
        raise EntryBlocked("ANALISIS_FUENTE_NO_COMPATIBLE")
    try:
        generated = run_f4(root, slug=slug, fixtures=source)
    except ValueError as exc:
        # A1/A2's typed semantic signals are pinned to their original text.
        # A different request cannot silently inherit the old classification.
        if "SBX_SEMANTIC_REQUEST" in str(exc):
            raise EntryBlocked("ANALISIS_SENALES_NO_DERIVABLES") from exc
        raise
    package = generated["package"]
    # Use the SHA-pinned screen inventory, not inferred request prose.
    from analysis.host.fixture_readback_host import FixtureHost
    pinned = FixtureHost(source).read_all(raw.decode("utf-8").strip())
    inventory = pinned.get("inventory.json", {})
    dependencies = inventory.get("dependencies")
    if not isinstance(dependencies, list):
        raise EntryBlocked("DEPENDENCIA_DECLARADA_AUSENTE")
    reuse = write_assessment(root, slug, package,
                             declared_dependencies=dependencies)
    decisions = reuse["obligations"]
    if not decisions or len(decisions) != len(package.get("requirements", [])):
        raise EntryBlocked("REUTILIZACION_INDETERMINADA")
    if all(row["decision"] == "REUSE_AS_IS" for row in decisions):
        write_analysis_report(root, slug, source)
        return {"request": slug, "screen": code, "status": "REUSE_AS_IS",
                "obligations": len(decisions), "lots": 0}
    # Existing planning stages are reused verbatim. No fictional new area,
    # write scope, or implementation route is introduced in this adapter.
    atom = atomize.atomize(package, root, base_sha, run=slug,
                            reuse_assessment=reuse)
    target = folder / "atomized_inputs.json"
    content = intake.canonical(atom)
    if target.is_symlink() or (target.exists() and target.read_bytes() != content):
        raise EntryBlocked("ATOM_OUTPUT_DRIFT")
    if not target.exists():
        target.write_bytes(content)
    # Capture available, already-executed exact-main CI evidence, before
    # the existing plan is serialized. No historical CI dispatch or retry.
    # On replay use the existing sealed bytes, not a fresh API selection.
    baseline_context = None
    if (not (folder/"lots.json").exists() and re.fullmatch(r"req-[1-9][0-9]*",slug)
            and os.environ.get("GITHUB_REPOSITORY")=="paulozterra/lf-programming-sandbox"
            and (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))):
        from pilot.orchestrator.pg06_baseline import plan_capture,actions_archive
        from pilot.orchestrator.request_lifecycle import github_issue_api,RequestStateError
        try:
            baseline_context=plan_capture(root,slug,base_sha,api=github_issue_api,
                archive_reader=actions_archive,run_id=int(os.environ["GITHUB_RUN_ID"]),
                run_attempt=int(os.environ["GITHUB_RUN_ATTEMPT"]))
        except (ValueError,KeyError,TypeError,OSError,RequestStateError,subprocess.SubprocessError):
            # Not a gate. Missing proof remains explicitly not attested.
            baseline_context=None
    planned_before = (folder / "lots.json").exists()
    lots = plan_lots.plan(root, slug, a7_original=generated["source"]["a7"],
                          baseline_context=baseline_context)
    if not planned_before:
        _visible_contract(root, slug, code, package, lots, base_sha)
    chain = generate_chain.generate(root, slug, lots)
    write_analysis_report(root, slug, source)
    return {"request": slug, "screen": code, "status": "LOTS_PLANNED",
            "lots": len(lots["lots"]), "tasks": len(chain["bindings"])}


def _visible_contract(root: Path, slug: str, screen: str, package: dict, lots: dict,
                      base_sha: str) -> None:
    """CHG-0889: a protected visible test that contradicts the new screen
    contract stops T7 before the FRONTEND lot opens (no attempt is spent).
    Unbound cases are a warning only. Nothing is read when the registry has
    no entry for the screen or the plan has no FRONTEND lot."""
    if not any(isinstance(lot, dict) and lot.get("area") == "FRONTEND"
               for lot in lots.get("lots", [])):
        return
    from pilot.orchestrator import visible_contract
    suite = generate_chain._visible_suite_root()
    if suite is None:
        return
    report = visible_contract.check(root, screen, package, suite)
    if not report:
        return
    lines = visible_contract.log_lines(report)
    # Warnings first, so the blocking lines stay at the end of the log.
    ordered = ([x for x in lines if x.startswith("VISIBLE_TEST_SIN_VINCULO:")]
               + [x for x in lines if not x.startswith("VISIBLE_TEST_SIN_VINCULO:")])
    for line in ordered:
        print("T7_VISIBLE_CONTRACT:" + line, file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if ordered and summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write("\n".join("- `" + line + "`" for line in ordered) + "\n")
        except OSError:
            pass
    visible_contract.write_report(slug, report, base_sha)
    code = visible_contract.blocking_code(report)
    if code:
        raise EntryBlocked(code)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--base-head-sha", required=True)
    args = parser.parse_args()
    try:
        value = process(args.root.resolve(), args.request_id, args.base_head_sha)
    except (EntryBlocked, CatalogueBlocked, ReuseBlocked, ReportBlocked, ValueError,
            KeyError, TypeError, OSError) as exc:
        text = str(exc).split(":", 1)[0]
        print("T7_BLOCKED:" + text, file=sys.stderr)
        return 2
    print(json.dumps(value, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
